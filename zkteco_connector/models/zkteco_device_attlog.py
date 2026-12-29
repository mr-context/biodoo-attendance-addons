# -*- coding: utf-8 -*-
import logging
from datetime import datetime, timedelta

import psycopg2
import pytz

from odoo import models, fields, api
from odoo.exceptions import ConcurrencyError

from odoo.addons.core_nats.services.nats_service import error_text

from .zkteco_device import RATTRAPAGE_JOURS

_logger = logging.getLogger(__name__)

# Fenêtre d'anti-rebond : plusieurs pointages d'un même employé dans cet
# intervalle sont considérés comme UN seul geste (cas "il pointe 4-5 fois à 8:00").
DEBOUNCE_SECONDS = 60

# Deux « Entrée » de suite à moins de cet écart : le même geste refait (portail puis
# atelier). Au-delà, la sortie entre les deux a été oubliée.
DOUBLE_ENTRY_MINUTES = 30

# Codes Status ZKTeco (doc T&A) → sens du pointage quand on respecte la touche.
STATUS_IN  = {0, 3, 4}   # Check In / Break In / Overtime In
STATUS_OUT = {1, 2, 5}   # Check Out / Break Out / Overtime Out


class ZktecoDeviceAttlog(models.Model):
    _name = 'zkteco.device.attlog'
    _description = 'ZKTeco Pointage brut'
    _order = 'timestamp desc'

    # Un geste physique = un pointage par (device, PIN, seconde). Le dispatch NATS
    # concurrent (run_in_executor) pouvait double-insérer le même punch (le dédup
    # par SELECT n'est pas atomique) ; la contrainte le garantit au niveau DB.
    _attlog_uniq_punch = models.Constraint(
        'unique(device_id, pin, timestamp)',
        'Un pointage identique (pointeuse, PIN, horodatage) existe déjà.')
    # Pointage du portail (sans pointeuse) : un par employé et par seconde.
    _attlog_uniq_portal = models.UniqueIndex(
        "(employee_id, timestamp) WHERE source = 'portal'",
        'Ce pointage du portail existe déjà.')

    # Pointeuse d'origine ; vide pour un pointage du portail (visage), qui
    # passe par le même sas et la même résolution que les pointeuses.
    device_id   = fields.Many2one('zkteco.device', string='Pointeuse', ondelete='cascade', index=True)
    company_id = fields.Many2one('res.company', string='Société', compute='_compute_company_id',
                                 store=True, index=True)
    employee_id = fields.Many2one('hr.employee', string='Employé', index=True, ondelete='set null',
                                  help="Employé résolu via le PIN (vide tant que le PIN n'est pas rattaché).")
    pin         = fields.Char(string='PIN', required=True, index=True)
    timestamp   = fields.Datetime(string='Date et heure', required=True)
    status      = fields.Integer(string='Touche (code)', help='0=In 1=Out 2=Break Out 3=Break In 4=OT In 5=OT Out 255=sans touche')
    # Touche envoyée par la pointeuse, JAMAIS modifiée = piste d'audit légale.
    original_status = fields.Integer(string="Touche d'origine (code)", readonly=True)
    # PAS SÛR : status_label n'est affiché nulle part (vérifié le 25/12/2026). Sans effet ; à supprimer ?
    status_label = fields.Char(string='Touche (lib.)', compute='_compute_status_label')
    # Ce dont le chargé de pointage a besoin pour lire un pointage brut (et
    # repérer une carte prêtée : une CARTE quelques secondes après une empreinte,
    # sur la même pointeuse) : le mode en clair et qui est ce badge sur l'appareil,
    # même tant qu'il n'est pas rattaché à un salarié.
    verify_label = fields.Char(string='Mode', compute='_compute_verify_label')
    device_user_name = fields.Char(string='Nom sur la pointeuse', compute='_compute_device_user_name',
                                   compute_sudo=True)
    original_status_label = fields.Char(string="Touche d'origine",
                                        compute='_compute_status_label')
    # Sélecteur éditable par le RH (même jeu de touches que la pointeuse).
    touche = fields.Selection(
        selection='_selection_touche', string='Touche',
        compute='_compute_touche', inverse='_inverse_touche',
        help="Sens du pointage. Corrigible par le RH (ex. « Sortie » saisie au "
             "lieu d'« Entrée »). La touche d'origine reste tracée pour l'audit.")
    verify_mode = fields.Char(string='Mode de vérification')

    source = fields.Selection(
        [('device', 'Pointeuse'), ('manual', 'Manuel'), ('portal', 'Portail (visage)')],
        default='device', readonly=True, index=True, string='Source')
    is_corrected = fields.Boolean(string='Corrigé', compute='_compute_is_corrected',
                                  store=True)
    corrected_by = fields.Many2one('res.users', string='Corrigé par', readonly=True)
    correction_reason = fields.Char(string='Raison de la correction')

    state = fields.Selection([
        ('pending',   'En attente'),    # PIN non mappé, en quarantaine
        ('imported',  'Importé'),       # intégré dans un hr.attendance
        ('ignored',   'Ignoré'),        # écarté (anti-rebond / décision admin)
        ('duplicate', 'Doublon'),       # déjà reçu
        ('anomaly',   'Rejeté'),        # pointage non appariable (oubli, orphelin)
    ], string='État', default='pending', index=True)

    attendance_id = fields.Many2one('hr.attendance', string='Pointage créé', readonly=True)

    # Pointage du portail : position et scores, reportés sur la présence
    # (entrée et sortie séparément : la sortie n'écrase plus l'entrée).
    latitude = fields.Float(string='Latitude', digits=(10, 7), readonly=True)
    longitude = fields.Float(string='Longitude', digits=(10, 7), readonly=True)
    face_confidence = fields.Float(string='Confiance faciale', digits=(5, 4), readonly=True)
    liveness_score = fields.Float(string='Score de vivacité', digits=(5, 4), readonly=True)

    _STATUS_LABELS = {
        0: 'Entrée', 1: 'Sortie', 2: 'Pause (sortie)', 3: 'Pause (retour)',
        4: 'Heures sup (entrée)', 5: 'Heures sup (sortie)', 255: 'Sans touche',
    }

    @api.depends('device_id.company_id', 'employee_id.company_id')
    def _compute_company_id(self):
        for log in self:
            log.company_id = log.device_id.company_id or log.employee_id.company_id

    @api.model
    def _selection_touche(self):
        return [(str(k), v) for k, v in self._STATUS_LABELS.items()]

    @api.depends('status', 'original_status')
    def _compute_status_label(self):
        for log in self:
            log.status_label = self._STATUS_LABELS.get(log.status, f'Code {log.status}')
            log.original_status_label = self._STATUS_LABELS.get(
                log.original_status, f'Code {log.original_status}')

    @api.depends('verify_mode')
    def _compute_verify_label(self):
        from .hr_attendance import _verify_label
        for log in self:
            log.verify_label = _verify_label(log.verify_mode)

    @api.depends('pin', 'device_id')
    def _compute_device_user_name(self):
        users = self.env['zkteco.device.user'].search([
            ('device_id', 'in', self.device_id.ids), ('pin', 'in', list(set(self.mapped('pin'))))])
        names = {(u.device_id.id, u.pin): u.name_on_device or '' for u in users}
        for log in self:
            log.device_user_name = names.get((log.device_id.id, log.pin), '')

    @api.depends('status')
    def _compute_touche(self):
        valid = set(self._STATUS_LABELS)
        for log in self:
            log.touche = str(log.status) if log.status in valid else False

    def _inverse_touche(self):
        """Le RH change la touche → on garde l'originale, on trace le correcteur,
        et on re-résout la journée (le pointage faux/orphelin se réapparie)."""
        corrected = self.browse()
        for log in self:
            if not log.touche:
                continue
            new_status = int(log.touche)
            if new_status == log.status:
                continue
            log.status = new_status
            log.corrected_by = self.env.user.id
            corrected |= log
        corrected.filtered('timestamp')._resolve_days_for_logs()

    @api.depends('status', 'original_status')
    def _compute_is_corrected(self):
        for log in self:
            log.is_corrected = log.status != log.original_status

    def init(self):
        """Backfill : la touche d'origine des pointages déjà reçus = leur touche
        actuelle (avant toute correction RH)."""
        self.env.cr.execute(
            "UPDATE zkteco_device_attlog SET original_status = status "
            "WHERE original_status IS NULL")

    # ══════════════════════════════════════════════════════════════════
    #  AJOUT MANUEL — pointage oublié (badge oublié)
    # ══════════════════════════════════════════════════════════════════

    @api.model_create_multi
    def create(self, vals_list):
        """Un pointage saisi à la main (source='manual') est tracé et déclenche
        la re-résolution de la journée — exactement comme un punch device."""
        for vals in vals_list:
            if vals.get('source') != 'manual':
                continue
            vals.setdefault('corrected_by', self.env.uid)
            vals.setdefault('state', 'pending')
            if not vals.get('pin') and vals.get('employee_id'):
                emp = self.env['hr.employee'].browse(vals['employee_id'])
                vals['pin'] = emp.zkteco_pin or '0'
        records = super().create(vals_list)
        manual = records.filtered(lambda r: r.source == 'manual')
        for r in manual:
            # punch manuel = pas une correction de touche → origine == touche.
            if r.original_status != r.status:
                r.original_status = r.status
        to_resolve = manual.filtered('employee_id')
        if to_resolve:
            to_resolve._resolve_days_for_logs()
        return records

    def action_add_missing_punch(self):
        """Ouvre un formulaire de saisie d'un pointage manquant, pré-rempli depuis
        l'anomalie courante (même employé, même pointeuse, même jour)."""
        self.ensure_one()
        # Une entrée qui a sa présence, sans heure de sortie : c'est la sortie qui manque.
        exit_missing = bool(self.attendance_id and not self.attendance_id.check_out)
        ctx = {
            'default_employee_id':      self.employee_id.id,
            'default_device_id':        self.device_id.id,
            'default_pin':              self.pin,
            'default_source':           'manual',
            'default_status':           1 if exit_missing else 0,
            'default_correction_reason': 'Pointage oublié',
        }
        if self.timestamp:
            suggested = (self._suggest_exit_dt(self.attendance_id) if exit_missing
                         else self._suggest_entry_dt(self.employee_id, self.timestamp))
            if suggested:
                ctx['default_timestamp'] = fields.Datetime.to_string(suggested)
        return {
            'type':      'ir.actions.act_window',
            'name':      'Ajouter le pointage manquant',
            'res_model': 'zkteco.device.attlog',
            'view_mode': 'form',
            'views': [(self.env.ref(
                'zkteco_connector.view_zkteco_attlog_manual_form').id, 'form')],
            'target':  'new',
            'context': ctx,
        }

    @api.model
    def _suggest_entry_dt(self, employee, ref_ts):
        """Heure d'entrée suggérée = la prise de poste prévue avant ce pointage : ce
        jour-là, ou la veille au soir pour une nuit. À défaut 08:00 local."""
        tz = self._employee_tz(employee) if employee else pytz.utc
        local = pytz.utc.localize(ref_ts).astimezone(tz).replace(tzinfo=None)
        day = local.date()
        slots = self._day_slots(employee, day) if employee else []
        start = slots[0][0] if slots else datetime.combine(day, datetime.min.time()) + timedelta(hours=8)
        if employee and start > local:
            night = self._night_bounds(employee, day - timedelta(days=1))
            if night and local < night[-1]:
                start = night[0]
        return tz.localize(start).astimezone(pytz.utc).replace(tzinfo=None)

    @api.model
    def _suggest_exit_dt(self, attendance):
        """Heure de sortie suggérée = la fin prévue au planning, avant le pointage
        suivant de la journée. Rien si le planning ne le dit pas : aux RH de saisir."""
        employee = attendance.employee_id
        tz = self._employee_tz(employee)
        arrival = pytz.utc.localize(attendance.check_in).astimezone(tz).replace(tzinfo=None)
        slots = self._day_slots(employee, self._work_day_of(employee, attendance.check_in))
        following = self.env['hr.attendance'].sudo().search(
            [('employee_id', '=', employee.id), ('check_in', '>', attendance.check_in)], order='check_in', limit=1)
        limit = (pytz.utc.localize(following.check_in).astimezone(tz).replace(tzinfo=None)
                 if following else datetime.max)
        ends = [end for _start, end in slots if arrival < end < limit]
        return tz.localize(max(ends)).astimezone(pytz.utc).replace(tzinfo=None) if ends else None

    # ══════════════════════════════════════════════════════════════════
    #  INGESTION — appelée depuis le handler NATS
    # ══════════════════════════════════════════════════════════════════

    @api.model
    def _store_or_process(self, serial_number: str, pin: str, timestamp,
                          status: int, verify_mode: str):
        """Stocke TOUJOURS le pointage brut, puis :
          - personne rattachée → résout la journée concernée (brut → hr.attendance)
          - sinon              → il attend que le RH dise qui c'est (« À rattacher »)
        Si la journée ne peut pas être calculée, le pointage brut reste « En attente », la
        tâche des 15 min la refait, et l'erreur est rendue (rien sinon).
        """
        device = self.env['zkteco.device'].sudo().search(
            [('serial_number', '=', serial_number)], limit=1)
        if not device:
            return

        employee = self.env['zkteco.device.user']._zkteco_person(device, pin, timestamp)

        log = self._stage(device, pin, timestamp, status, verify_mode,
                          employee=employee)

        if not employee:
            # Pas encore rattachée : elle doit au moins être dans la liste « À rattacher ».
            self.env['zkteco.device.user'].sudo()._upsert(serial_number, pin, on_device=False)
            return

        if log and not log._deja_traite_recemment():
            return log._resolve_days_guarded()

    def _deja_traite_recemment(self):
        """Pointage renvoyé par la pointeuse, déjà traité, dans la fenêtre que la
        tâche _cron_resolve_recent recalcule toutes les 15 min : inutile de refaire
        sa journée ici. Sans cela, un rattrapage (des milliers de doublons)
        retarderait les pointages en direct. Un pointage nouveau est « pending »."""
        self.ensure_one()
        return self.state != 'pending' and self.timestamp >= (
            fields.Datetime.now() - timedelta(days=RATTRAPAGE_JOURS))

    def _stage(self, device, pin, timestamp, status, verify_mode, employee=None):
        """Crée le pointage brut (avec dédup). Retourne le record (ou existant)."""
        # Dédup contre la touche D'ORIGINE : si le RH a re-tagué un punch et que
        # la pointeuse re-pousse le même geste, on le reconnaît quand même.
        existing = self.sudo().search([
            ('device_id', '=', device.id),
            ('pin',       '=', pin),
            ('timestamp', '=', timestamp),
            '|', ('status', '=', status), ('original_status', '=', status),
        ], limit=1)
        if existing:
            if employee and not existing.employee_id:
                existing.employee_id = employee.id
            return existing
        try:
            with self.env.cr.savepoint():
                return self.sudo().create({
                    'device_id':       device.id,
                    'employee_id':     employee.id if employee else False,
                    'pin':             pin,
                    'timestamp':       timestamp,
                    'status':          status,
                    'original_status': status,
                    'source':          'device',
                    'verify_mode':     verify_mode or '',
                    'state':           'pending',
                })
        except psycopg2.IntegrityError:
            # Course avec un autre dispatch concurrent sur le même punch : la
            # contrainte unique a tranché. On récupère la ligne gagnante.
            existing = self.sudo().search([
                ('device_id', '=', device.id),
                ('pin',       '=', pin),
                ('timestamp', '=', timestamp),
            ], limit=1)
            if existing and employee and not existing.employee_id:
                existing.employee_id = employee.id
            return existing

    @api.model
    def _stage_portal(self, employee, timestamp, latitude=0.0, longitude=0.0,
                      face_confidence=0.0, liveness_score=0.0):
        """Pointage du portail (visage) : il entre dans le MÊME sas que ceux des
        pointeuses puis la journée est résolue par la même règle (anti-rafale,
        appariement, anomalies, respect des corrections RH). Sens déduit par
        alternance (pas de touche). Retourne le pointage brut."""
        log = self.sudo().create({
            'employee_id': employee.id,
            'pin': employee.zkteco_pin or 'portail',
            'timestamp': timestamp,
            'status': 255,
            'original_status': 255,
            'source': 'portal',
            'verify_mode': 'face',
            'state': 'pending',
            'latitude': latitude or 0.0,
            'longitude': longitude or 0.0,
            'face_confidence': face_confidence or 0.0,
            'liveness_score': liveness_score or 0.0,
        })
        log._resolve_days_for_logs()
        return log

    def _import_to_attendance(self, employee):
        """Appelé au mapping d'un PIN : rattache les bruts en quarantaine à
        l'employé puis résout les journées concernées."""
        pending = self.filtered(lambda l: not l.employee_id or l.employee_id == employee)
        pending.write({'employee_id': employee.id})
        pending._resolve_days_for_logs()

    # ══════════════════════════════════════════════════════════════════
    #  RÉSOLUTION — brut → hr.attendance
    # ══════════════════════════════════════════════════════════════════

    def _days_to_resolve(self):
        """{(employé, jour local)} des journées que ces pointages touchent."""
        to_resolve = set()
        for log in self:
            if not log.employee_id:
                continue
            day = self._work_day_of(log.employee_id, log.timestamp)
            # Un pointage du soir peut déplacer la frontière du lendemain (nuit
            # réellement faite) : la journée suivante est résolue aussi.
            to_resolve.update({(log.employee_id.id, day), (log.employee_id.id, day + timedelta(days=1))})
        return sorted(to_resolve)

    def _resolve_days_for_logs(self):
        """Résout chaque journée que ces pointages touchent. Une erreur arrête tout : à un
        écran, le RH la voit."""
        Employee = self.env['hr.employee'].sudo()
        for emp_id, day in self._days_to_resolve():
            self._resolve_one_day(Employee.browse(emp_id), day)

    def _resolve_days_guarded(self):
        """La même chose sans personne devant l'écran : une journée en erreur est annulée tout
        entière, ses pointages restent « En attente » et les autres journées se font. Rend le
        texte de la première erreur."""
        Employee, error = self.env['hr.employee'].sudo(), None
        for emp_id, day in self._days_to_resolve():
            try:
                with self.env.cr.savepoint():
                    self._resolve_one_day(Employee.browse(emp_id), day)
            except (psycopg2.OperationalError, ConcurrencyError):
                raise       # passager : toute la transaction est refaite
            except Exception as exc:  # biodoo: except-ok rendue à l'appelant, affichée dans « Messages en échec »
                _logger.exception("[zkteco] journée du %s non calculée (employé %s)", day, emp_id)
                error = error or error_text(exc)
        return error

    @api.model
    def _calendar_on(self, employee, day):
        """Horaire du contrat en vigueur ce jour-là (rotation d'équipes par
        versions datées), à défaut celui de la fiche."""
        version = employee._get_version(day)
        return (version and version.resource_calendar_id) or employee.resource_calendar_id

    @api.model
    def _dz_engine(self):
        """Le moteur de prestations, s'il est installé (couplage souple) : lui seul connaît
        les horaires remplacés à certaines dates (Ramadan)."""
        return self.env['hr.dz.work.entry.engine'].sudo() if 'hr.dz.work.entry.engine' in self.env else None

    @api.model
    def _calendar_lines(self, calendar, day, lunch=False):
        """Lignes de travail du planning pour ce jour (semaine paire/impaire comprise,
        pause déjeuner exclue sauf demande, sans les titres des deux semaines)."""
        lines = calendar.attendance_ids.filtered(
            lambda a: a.dayofweek == str(day.weekday()) and not a.display_type
            and (lunch or a.day_period != 'lunch'))
        if calendar.two_weeks_calendar:
            week_type = str(self.env['resource.calendar.attendance'].get_week_type(day))
            lines = lines.filtered(lambda a: a.week_type == week_type)
        return lines

    @api.model
    def _night_tail(self, calendar, day):
        """Sans le moteur : lignes de ce jour, pauses comprises, qui finissent la nuit de la
        veille. Odoo impose de saisir une nuit en deux (22-24, puis 0-6 le lendemain) ; biodoo
        la saisit aussi en une ligne (22-30), coupée seulement par une pause."""
        tail = self.env['resource.calendar.attendance']
        eve = self._calendar_lines(calendar, day - timedelta(days=1), lunch=True).sorted('hour_to')[-1:]
        if eve and eve.hour_to >= 24:
            reach, paused = eve.hour_to - 24, eve.hour_to == 24 or eve.day_period == 'lunch'
            for line in self._calendar_lines(calendar, day, lunch=True).sorted('hour_from'):
                is_pause = line.day_period == 'lunch'
                if line.hour_from != reach or not (paused or is_pause):
                    break
                tail, reach, paused = tail | line, line.hour_to, is_pause
        return tail

    @api.model
    def _day_slots(self, employee, day):
        """Créneaux prévus [(début, fin)] de ce jour, en heure locale. Une nuit appartient
        au jour où elle commence, et se lit dans l'horaire de CE jour-là : le lendemain,
        l'employé a pu changer d'horaire."""
        engine, calendar = self._dz_engine(), self._calendar_on(employee, day)
        if not calendar:
            return []
        if engine is not None:
            return engine._planned_intervals(employee.sudo(), calendar, day)
        midnight = datetime.combine(day, datetime.min.time())
        following = day + timedelta(days=1)

        def hours(line, offset=0):
            stop = line.hour_to if line.hour_to > line.hour_from else line.hour_to + 24
            return midnight + timedelta(hours=offset + line.hour_from), midnight + timedelta(hours=offset + stop)

        return sorted(
            [hours(line) for line in self._calendar_lines(calendar, day) - self._night_tail(calendar, day)]
            + [hours(line, 24) for line in self._night_tail(calendar, following) if line.day_period != 'lunch'])

    @api.model
    def _night_bounds(self, employee, day):
        """(début, depuis, milieu, retour, limite) de la nuit qui commence ce jour-là, en heure
        locale, ou None : voir le moteur de prestations. Sans lui, seules les nuits prévues
        au planning sont connues."""
        engine = self._dz_engine()
        if engine is not None:
            return engine._night_bounds(employee.sudo(), day)
        midnight = datetime.combine(day + timedelta(days=1), datetime.min.time())
        slots = self._day_slots(employee, day)
        stop = max((stop for _start, stop in slots), default=None)
        if stop is None or stop + timedelta(hours=3) <= midnight:   # on peut encore en sortir après minuit
            return None
        start = max(start for start, _stop in slots if start < midnight)
        for before, until in reversed(slots):
            if before < start and start - until <= timedelta(hours=3):
                start = before
        limit = stop + timedelta(hours=3)
        following = self._day_slots(employee, day + timedelta(days=1))
        if following:
            limit = min(limit, following[0][0] - timedelta(hours=1))
        limit = max(limit, midnight)
        return (start, start - timedelta(hours=4), start + (stop - start) / 2,
                min(max(stop + timedelta(hours=1), midnight), limit), limit)

    @api.model
    def _early_bounds(self, employee, day):
        """(depuis, début) d'un poste qui commence vers minuit, ou None : voir le moteur."""
        engine = self._dz_engine()
        return engine._early_bounds(employee.sudo(), day) if engine is not None else None

    @api.model
    def _day_start(self, employee, day):
        """Début de la journée de travail `day`, en heure locale : minuit d'ordinaire.

        - Après une nuit : la limite de cette nuit. La sortie de 06:00 et la reprise de
          03:00 restent avec l'entrée de 22:00 de la veille. Si la nuit prévue n'a pas eu
          lieu (rotation non saisie, remplacement), c'est minuit : une équipe sur
          l'horaire de nuit qui travaille le matin n'est pas coupée en deux. Revenu
          travailler avant cette limite : son arrivée ouvre la journée.
        - Pour un poste de 0 h : la veille au soir, l'arrivée de 23:48 ouvre la journée.

        Les journées se suivent sans se chevaucher : l'une finit où commence l'autre."""
        night = self._night_bounds(employee, day - timedelta(days=1))
        if night and self._punches_between(employee, night[1], night[2]):
            return self._back_after_night(employee, day - timedelta(days=1), night) or night[-1]
        early = self._early_bounds(employee, day)
        if early and not self._punches_between(employee, *early):
            return early[1]
        return datetime.combine(day, datetime.min.time())

    @api.model
    def _punches_between(self, employee, start, stop):
        """Pointages de l'employé dans [début, fin[, en heure locale."""
        tz = self._employee_tz(employee)
        return self.sudo().search([
            ('employee_id', '=', employee.id),
            ('timestamp', '>=', tz.localize(start).astimezone(pytz.utc).replace(tzinfo=None)),
            ('timestamp', '<', tz.localize(stop).astimezone(pytz.utc).replace(tzinfo=None))], order='timestamp')

    @api.model
    def _back_after_night(self, employee, day, night):
        """Heure locale à laquelle l'employé, sorti de la nuit du jour `day`, est revenu
        travailler avant sa limite ; None s'il n'est pas revenu."""
        _start, since, _middle, back, limit = night
        tz = self._employee_tz(employee)
        logs = self._without_bursts(self._punches_between(employee, since, limit))
        for direction, log in self._directions(logs, self._use_punch_state(employee, day)):
            local = pytz.utc.localize(log.timestamp).astimezone(tz).replace(tzinfo=None)
            if direction == 'in' and local >= back:
                return local
        return None

    @api.model
    def _work_day_of(self, employee, timestamp):
        """Journée de travail d'un horodatage UTC (voir _day_start)."""
        tz = self._employee_tz(employee)
        local = pytz.utc.localize(timestamp).astimezone(tz).replace(tzinfo=None)
        day = local.date()
        if local < self._day_start(employee, day):
            return day - timedelta(days=1)
        if local >= self._day_start(employee, day + timedelta(days=1)):
            return day + timedelta(days=1)
        return day

    @api.model
    def _lock_day(self, employee_id, day):
        """Verrou transactionnel par (employé, journée) : la résolution des
        pointages (consommateur NATS, cron, portail) et le recalcul des
        prestations ne travaillent jamais à deux sur le même jour."""
        self.env.cr.execute('SELECT pg_advisory_xact_lock(%s, %s)', (int(employee_id), day.toordinal()))

    @api.model
    def _resolve_one_day(self, employee, day):
        """Reconstruit les hr.attendance d'un employé pour une journée de travail."""
        self._lock_day(employee.id, day)
        tz = self._employee_tz(employee)
        nxt = day + timedelta(days=1)
        start_local = tz.localize(self._day_start(employee, day))
        end_local = tz.localize(self._day_start(employee, nxt))
        start_utc = start_local.astimezone(pytz.utc).replace(tzinfo=None)
        end_utc = end_local.astimezone(pytz.utc).replace(tzinfo=None)

        raws = self.sudo().search([
            ('employee_id', '=', employee.id),
            ('timestamp', '>=', start_utc),
            ('timestamp', '<',  end_utc),
        ], order='timestamp asc')

        kept = self._debounce(raws)
        use_punch = self._use_punch_state(employee, day)
        dirs = self._directions(kept, use_punch)
        segments, anomalies, forgotten, trailing = self._pair(dirs)

        has_later = self.sudo().search_count([
            ('employee_id', '=', employee.id),
            ('timestamp', '>=', end_utc),
        ]) > 0

        self._rebuild_attendance(employee, start_utc, end_utc,
                                 segments, anomalies, forgotten, trailing, has_later)

        if raws:
            self._flag_older_open(employee, start_utc)

        # Pauses : seulement en mode punch ON (les touches Pause sortie/retour
        # bornent le trou). En mode déduction OFF, un trou n'est pas typé.
        if use_punch:
            self._rebuild_breaks(employee, day, start_utc, end_utc,
                                 segments, trailing)

    def _flag_older_open(self, employee, start_utc):
        """L'employé a repointé : la sortie des journées précédentes ne viendra plus.
        Leur pointage brut passe en anomalie, leur présence reste."""
        opened = self.env['hr.attendance'].sudo().search([
            ('employee_id', '=', employee.id), ('check_out', '=', False),
            ('check_in', '<', start_utc), ('zkteco_transaction_id', '!=', False)])
        if opened:
            self.sudo().search([('attendance_id', 'in', opened.ids), ('state', '=', 'imported')]).write(
                {'state': 'anomaly'})

    @staticmethod
    def _without_bursts(raws):
        """Le premier pointage de chaque rafale (DEBOUNCE_SECONDS), dans l'ordre."""
        kept = []
        for log in raws:
            if not kept or (log.timestamp - kept[-1].timestamp).total_seconds() >= DEBOUNCE_SECONDS:
                kept.append(log)
        return kept

    def _debounce(self, raws):
        """Réduit les rafales : le reste passe en « ignored »."""
        kept = self._without_bursts(raws)
        for log in raws:
            if log not in kept and log.state != 'ignored':
                log.write({'state': 'ignored', 'attendance_id': False})
        return kept

    def _directions(self, logs, use_punch):
        """Affecte 'in'/'out' à chaque pointage.
          - use_punch=True  : on respecte la touche ; 255/inconnu → alternance
          - use_punch=False : déduction pure par alternance (1er=in, puis bascule)
        """
        result = []
        expected = 'in'
        for log in logs:
            direction = None
            if use_punch:
                if log.status in STATUS_IN:
                    direction = 'in'
                elif log.status in STATUS_OUT:
                    direction = 'out'
            if direction is None:
                direction = expected
            result.append((direction, log))
            expected = 'out' if direction == 'in' else 'in'
        return result

    @staticmethod
    def _pair(dirs):
        """Apparie in→out en segments. Retourne (segments, anomalies, forgotten, trailing).
          - segments : liste de (in_log, out_log)
          - anomalies: pointages non appariables (entrée refaite, sortie orpheline)
          - forgotten: liste de (in_log, entrée suivante) — sortie oubliée entre les deux
          - trailing : dernière entrée sans sortie (oubli potentiel) ou None
        """
        segments, anomalies, forgotten = [], [], []
        open_log = None
        for direction, log in dirs:
            if direction == 'in':
                if open_log is not None:         # 2 entrées de suite
                    if log.timestamp - open_log.timestamp < timedelta(minutes=DOUBLE_ENTRY_MINUTES):
                        anomalies.append(open_log)
                    else:
                        forgotten.append((open_log, log))
                open_log = log
            else:  # out
                if open_log is not None:
                    segments.append((open_log, log))
                    open_log = None
                else:
                    anomalies.append(log)        # sortie orpheline
        return segments, anomalies, forgotten, open_log

    def _rebuild_attendance(self, employee, start_utc, end_utc,
                            segments, anomalies, forgotten, trailing, has_later):
        """Idempotent par DIFF : on rapproche les segments calculés des
        hr.attendance existants via leur `zkteco_transaction_id` (déterministe).
          - présence gérée sans segment    → unlink (obsolète), en premier : elle
            ne doit pas chevaucher celles qui la remplacent
          - segment identique déjà présent → on n'y touche pas (l'ID reste stable)
          - check_out qui a bougé          → simple write
          - segment nouveau                → create
        Une entrée sans sortie garde sa présence, sans heure de sortie : un oubli
        de sortie n'est jamais une absence (D18). Les RH la trouvent dans
        « À corriger ». Les présences corrigées à la main (zkteco_manual_edit) ne
        sont jamais touchées."""
        # zkteco_skip_manual_flag : les écritures du moteur ne doivent PAS être
        # prises pour des corrections manuelles par le write() de hr.attendance.
        Att = self.env['hr.attendance'].sudo().with_context(zkteco_skip_manual_flag=True)

        zkteco_day = Att.search([
            ('employee_id', '=', employee.id),
            ('zkteco_transaction_id', '!=', False),
            ('check_in', '>=', start_utc),
            ('check_in', '<',  end_utc),
        ])
        manual  = zkteco_day.filtered('zkteco_manual_edit')
        managed = zkteco_day - manual
        by_txn  = {a.zkteco_transaction_id: a for a in managed}

        def _clash(c_in, c_out):
            """Présence manuelle chevauchant l'intervalle (c_out=None → ouvert)."""
            for m in manual:
                m_out = m.check_out or end_utc
                s_out = c_out or end_utc
                if c_in < m_out and m.check_in < s_out:
                    return m
            return False

        def _upsert(vals):
            """Crée ou met à jour la présence du segment, sans churn d'ID."""
            att = by_txn.get(vals['zkteco_transaction_id'])
            if att:
                # Réconcilie tous les champs (auto-réparation des anciens records
                # quand on ajoute une colonne), sans toucher check_in (clé du txn).
                scalar = ('check_out', 'in_mode', 'out_mode',
                          'zkteco_verify_mode', 'zkteco_out_verify_mode',
                          'zkteco_in_operation', 'zkteco_out_operation',
                          'zkteco_device_sn', 'in_latitude', 'in_longitude',
                          'out_latitude', 'out_longitude')
                changed = {k: vals.get(k, False)
                           for k in scalar if att[k] != vals.get(k, False)}
                for k in ('zkteco_device_id', 'zkteco_out_device_id'):
                    if att[k].id != vals.get(k, False):
                        changed[k] = vals.get(k, False)
                if changed:
                    att.write(changed)
            else:
                att = Att.create(vals)
            return att

        # (entrée, sortie, fin au plus tard, état du pointage brut). La sortie d'une
        # entrée suivie d'un autre pointage ne viendra plus : le brut reste signalé,
        # avec son bouton « Ajouter le pointage manquant ».
        lines = [(i, o, o.timestamp, 'imported') for i, o in segments]
        lines += [(i, None, following.timestamp, 'anomaly') for i, following in forgotten]
        if trailing:
            lines.append((trailing, None, None, 'anomaly' if has_later else 'imported'))
        wanted = []
        for in_log, out_log, limit, state in sorted(lines, key=lambda line: line[0].timestamp):
            logs = in_log + out_log if out_log else in_log
            clash = _clash(in_log.timestamp, limit)
            if clash:
                # déjà couvert par une correction RH : on rattache sans recréer
                logs.write({'state': 'imported', 'attendance_id': clash.id})
            else:
                wanted.append((logs, state, self._att_vals(in_log, out_log)))

        for log in anomalies:
            log.write({'state': 'anomaly', 'attendance_id': False})

        keep = {vals['zkteco_transaction_id'] for _logs, _state, vals in wanted}
        obsolete = managed.filtered(lambda a: a.zkteco_transaction_id not in keep)
        if obsolete:
            self.sudo().search([('attendance_id', 'in', obsolete.ids)]).write({'attendance_id': False})
            obsolete.unlink()

        for logs, state, vals in wanted:
            logs.write({'state': state, 'attendance_id': _upsert(vals).id})

    # ── pauses réelles (Vision B — contrôle RH) ──────────────────────

    def _rebuild_breaks(self, employee, day, start_utc, end_utc, segments, trailing):
        """Idempotent : reconstruit les pauses réelles du jour à partir des
        segments. Une pause = trou ouvert par « Pause sortie » (status 2) ;
        sa fin = le pointage qui rouvre un segment ensuite (vide = en cours)."""
        Break = self.env['zkteco.attendance.break'].sudo()
        # On ne reconstruit QUE les pauses pointées (source device). Les pauses
        # saisies manuellement par le RH sont protégées (jamais écrasées/supprimées).
        existing = Break.search([
            ('employee_id', '=', employee.id),
            ('break_start', '>=', start_utc),
            ('break_start', '<',  end_utc),
            ('source', '=', 'device'),
        ])
        by_start = {b.break_start: b for b in existing}
        allowed = self._allowed_break_hours(employee, day)
        cal = self._calendar_on(employee, day)
        tolerance = (cal.zkteco_break_tolerance or 0) / 60.0 if cal else 0.0
        keep = set()

        n = len(segments)
        for idx, (in_log, out_log) in enumerate(segments):
            if out_log.status != 2:        # uniquement les pauses explicites
                continue
            # pointage qui clôt la pause = entrée du segment suivant (ou trailing)
            if idx + 1 < n:
                next_in = segments[idx + 1][0]
            else:
                next_in = trailing or None

            vals = {
                'employee_id':      employee.id,
                'device_id':        out_log.device_id.id,
                'break_start':      out_log.timestamp,
                'break_end':        next_in.timestamp if next_in else False,
                'duration_allowed': allowed,
                'tolerance':        tolerance,
            }
            b = by_start.get(out_log.timestamp)
            if b:
                b.write(vals)
            else:
                b = Break.create(vals)
            keep.add(b.id)

        obsolete = existing.filtered(lambda x: x.id not in keep)
        if obsolete:
            obsolete.unlink()

    @api.model
    def _allowed_break_hours(self, employee, day):
        """Durée de pause prévue par l'horaire de l'employé pour ce jour (heures), celle
        d'après minuit comprise si c'est une nuit. Aucune un jour où le planning est remplacé par un créneau continu (Ramadan)."""
        engine, cal = self._dz_engine(), self._calendar_on(employee, day)
        if not cal:
            return 0.0
        if engine is not None:
            return engine._planned_pause(employee.sudo(), cal, day)
        lines = self._calendar_lines(cal, day, lunch=True) - self._night_tail(cal, day) \
            | self._night_tail(cal, day + timedelta(days=1))
        return sum(line.hour_to - line.hour_from for line in lines if line.day_period == 'lunch')

    # ── helpers ───────────────────────────────────────────────────────

    def _mode_of(self, log):
        """Mode de pointage Odoo du pointage brut."""
        if log.source == 'portal':
            modes = dict(self.env['hr.attendance']._fields['in_mode'].selection)
            return 'face' if 'face' in modes else 'manual'
        return 'zkteco'

    def _att_vals(self, in_log, out_log=None):
        sn = in_log.device_id.serial_number or 'PORTAIL'
        vals = {
            'employee_id': in_log.employee_id.id,
            'check_in': in_log.timestamp,
            'zkteco_device_id': in_log.device_id.id or False,
            'zkteco_device_sn': in_log.device_id.serial_number or False,
            'zkteco_transaction_id': f"{sn}_{in_log.timestamp.isoformat()}_{in_log.pin}",
            'zkteco_verify_mode': in_log.verify_mode or False,
            'zkteco_in_operation': self._STATUS_LABELS.get(in_log.status, f'Code {in_log.status}'),
            'in_mode': self._mode_of(in_log),
        }
        if in_log.source == 'portal':
            vals.update(in_latitude=in_log.latitude, in_longitude=in_log.longitude)
        if out_log:
            vals['check_out'] = out_log.timestamp
            vals['out_mode'] = self._mode_of(out_log)
            vals['zkteco_out_device_id'] = out_log.device_id.id or False
            vals['zkteco_out_verify_mode'] = out_log.verify_mode or False
            vals['zkteco_out_operation'] = self._STATUS_LABELS.get(
                out_log.status, f'Code {out_log.status}')
            if out_log.source == 'portal':
                vals.update(out_latitude=out_log.latitude, out_longitude=out_log.longitude)
        return vals

    @staticmethod
    def _employee_tz(employee):
        tzname = (employee.tz
                  or (employee.resource_calendar_id and employee.resource_calendar_id.tz)
                  or 'UTC')
        try:
            return pytz.timezone(tzname)
        except pytz.UnknownTimeZoneError:
            return pytz.utc

    def _use_punch_state(self, employee, day):
        cal = self._calendar_on(employee, day)
        return cal.zkteco_use_punch_state if cal else True

    # ── cron : filet de sécurité (rejeu des journées récentes) ────────

    @api.model
    def _cron_resolve_recent(self, days_back=RATTRAPAGE_JOURS):
        """Re-résout les N derniers jours pour les employés ayant des bruts
        récents : rattrape les pointages tardifs et les changements de toggle."""
        since = datetime.utcnow() - timedelta(days=days_back)
        recent = self.sudo().search([
            ('employee_id', '!=', False),
            ('timestamp', '>=', since),
        ])
        recent._resolve_days_guarded()
        self.env['zkteco.device.user'].sudo()._zkteco_follow_all_numbers()
        self.env['zkteco.device']._zkteco_ask_missing_lists()
        try:
            with self.env.cr.savepoint():
                self._rebuild_lost_exits()
        except Exception:   # biodoo: except-ok les pointages du jour priment ; journalisé, retenté dans 15 min
            _logger.exception("[zkteco] oublis de sortie d'avant la mise à jour non repris")

    @api.model
    def _rebuild_lost_exits(self):
        """Oublis de sortie dont l'ancienne version avait effacé la présence (D18). Noté par la
        mise à jour 19.0.3.4.0, fait à sa fin, ou ici si elle a été coupée avant (D84)."""
        params = self.env['ir.config_parameter'].sudo()
        start = params.get_param('zkteco_connector.lost_exits_from')
        if not start:
            return
        self.sudo().search([
            ('state', '=', 'anomaly'), ('attendance_id', '=', False),
            ('employee_id', '!=', False), ('timestamp', '>=', start)])._resolve_days_for_logs()
        params.set_param('zkteco_connector.lost_exits_from', False)
