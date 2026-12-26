# -*- coding: utf-8 -*-
import base64
import binascii
import logging
from datetime import timedelta

import pytz

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# Une pointeuse qui accepte une empreinte la renvoie aussitôt (QUERY_BIODATA). Passé ce
# délai, elle ne l'a pas gardée : il faut y poser le doigt.
COPY_CONFIRM_DELAY = timedelta(minutes=10)


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    _zkteco_pin_unique = models.Constraint(
        'UNIQUE(zkteco_pin)',
        'Le PIN ZKTeco doit être unique (un seul employé par numéro d\'utilisateur de pointeuse).',
    )

    zkteco_pin = fields.Char(
        string='ZKTeco PIN',
        index=True,
        copy=False,
        help="Numéro de l'employé sur les pointeuses (UserID ADMS). Doit être unique.",
    )
    zkteco_privilege = fields.Selection(
        [
            ('0', 'Utilisateur'),
            ('2', 'Enrôleur'),
            ('6', 'Administrateur'),
            ('14', 'Super Admin'),
        ],
        string='Niveau de droit ZKTeco',
        default='0',
        required=True,
        copy=False,
        help="Privilège appliqué sur TOUTES les pointeuses autorisées (champ Privilege ADMS) :\n"
             "• Utilisateur : pointe uniquement\n"
             "• Enrôleur : peut enregistrer de nouveaux utilisateurs sur la pointeuse\n"
             "• Administrateur : accès au menu de la pointeuse\n"
             "• Super Admin : contrôle total de la pointeuse",
        groups='hr.group_hr_user,base.group_system',
    )
    zkteco_last_seen = fields.Datetime(
        string='Dernier pointage ZKTeco',
        readonly=True,
        copy=False,
        groups='hr.group_hr_user,base.group_system',
    )
    zkteco_linked = fields.Boolean(
        compute='_compute_zkteco_linked',
        store=True,
        string='Lié ZKTeco',
    )
    zkteco_authorized_device_ids = fields.Many2many(
        'zkteco.device',
        'hr_employee_zkteco_device_rel',
        'employee_id', 'device_id',
        string='Pointeuses autorisées',
        domain=[('device_kind', '=', 'ta')],
        help='L\'employé est enrôlé uniquement sur ces pointeuses. Ajouter une pointeuse déclenche la synchronisation biométrique automatiquement.',
    )
    zkteco_available_device_ids = fields.Many2many(
        'zkteco.device',
        'hr_employee_zkteco_avail_rel',   # différent de hr_employee_zkteco_device_rel
        'employee_id', 'device_id',
        compute='_compute_available_devices',
        string='Pointeuses disponibles',
    )
    # Réservés au groupe Pointeuses (qui seul lit zkteco.device.user) : sans ces
    # groups, la fiche employé entière plantait (« Erreur d'accès ») pour un RH
    # sans droit Pointeuses (Employés / Gestionnaire, stagiaire…). Odoo retire
    # désormais ces champs de l'écran pour les autres profils.
    zkteco_device_user_ids = fields.One2many(
        'zkteco.device.user', 'employee_id',
        string="Enrôlements par pointeuse",
        groups='zkteco_connector.group_zkteco_user',
        readonly=True,
        help="État d'enrôlement biométrique de l'employé sur chaque pointeuse "
             "(empreintes / paume / visage). La biométrie est propre à chaque pointeuse.",
    )

    biometric_matrix_html = fields.Html(
        compute='_compute_biometric_matrix',
        # Les gabarits sont réservés à l'administrateur système ; ce tableau n'en
        # montre que la présence (quels doigts, quel visage) : calcul en droits
        # système, sinon la fiche employé plante dès qu'un badge a des empreintes
        # (T49, régression de 8c771c3).
        compute_sudo=True,
        groups='zkteco_connector.group_zkteco_user',
        string='Biométrie réelle par pointeuse',
        sanitize=False,
        help="Vérité terrain : ce qui est RÉELLEMENT enrôlé sur chaque pointeuse "
             "(la biométrie est propre à chaque pointeuse). Les pointeuses sans "
             "biométrie sont masquées.",
    )

    zkteco_enrollment = fields.Selection(
        [
            ('none', 'Sur aucune pointeuse'),
            ('registered', 'Enregistré, sans biométrie'),
            ('partial', 'Enrôlé, pas partout'),
            ('enrolled', 'Enrôlé'),
        ],
        string='Enrôlement',
        compute='_compute_zkteco_enrollment',
        compute_sudo=True,
        groups='hr.group_hr_user,base.group_system',
        help="Ce que les pointeuses ont vraiment. « Enrôlé » : chaque pointeuse autorisée a "
             "confirmé une empreinte, un visage ou une paume valide.",
    )
    zkteco_finger_devices = fields.Char(
        string='Doigt à reposer sur',
        compute='_compute_zkteco_enrollment',
        compute_sudo=True,
        groups='hr.group_hr_user,base.group_system',
        help="Pointeuses autorisées sur lesquelles l'empreinte n'a pas pu être copiée.",
    )
    zkteco_unlisted_devices = fields.Char(
        string='Aussi enregistré sur',
        compute='_compute_zkteco_enrollment',
        compute_sudo=True,
        groups='hr.group_hr_user,base.group_system',
        help="Pointeuses qui connaissent déjà l'employé sans figurer dans les pointeuses autorisées.",
    )

    def _compute_hours_today(self):
        """Odoo ajoute à aujourd'hui toute présence sans sortie. Une présence suivie
        d'une autre est un oubli de sortie, pas du temps de travail d'aujourd'hui."""
        super()._compute_hours_today()
        now = fields.Datetime.now()
        for emp in self:
            tz = pytz.timezone(emp.tz or 'UTC')
            midnight = pytz.utc.localize(now).astimezone(tz).replace(hour=0, minute=0, second=0, microsecond=0)
            midnight = midnight.astimezone(pytz.utc).replace(tzinfo=None)
            forgotten = self.env['hr.attendance'].search([
                ('employee_id', '=', emp.id), ('check_out', '=', False), ('check_in', '<=', now),
                ('id', '!=', emp.last_attendance_id.id)])
            extra = sum((now - max(att.check_in, midnight)).total_seconds() for att in forgotten) / 3600.0
            if extra:
                emp.hours_previously_today = max(emp.hours_previously_today - extra, 0.0)
                emp.hours_today = max(emp.hours_today - extra, 0.0)

    @api.depends('zkteco_pin')
    def _compute_zkteco_linked(self):
        for emp in self:
            emp.zkteco_linked = bool(emp.zkteco_pin)

    def _zkteco_present_users(self):
        """Les fiches de l'employé encore présentes sur une pointeuse."""
        return self.sudo().zkteco_device_user_ids.filtered(
            lambda user: user.state != 'deleted' and user.device_id.device_kind == 'ta')

    @api.depends('zkteco_authorized_device_ids', 'zkteco_device_user_ids.state',
                 'zkteco_device_user_ids.biodata_ids.valid')
    def _compute_zkteco_enrollment(self):
        for emp in self:
            users = emp._zkteco_present_users()
            authorized = emp.zkteco_authorized_device_ids
            status = emp._zkteco_enrollment_by_device(authorized | users.device_id)
            if 'enrolled' in status.values():
                complete = all(status[device] == 'enrolled' for device in authorized)
                emp.zkteco_enrollment = 'enrolled' if complete else 'partial'
            else:
                emp.zkteco_enrollment = 'registered' if users else 'none'
            emp.zkteco_finger_devices = ', '.join(
                device.display_name for device in authorized if status[device] == 'finger')
            emp.zkteco_unlisted_devices = ', '.join(
                (users.device_id - authorized).mapped('display_name'))

    def web_read(self, specification):
        """La liste des pointeuses autorisées dit où en est CET employé : il faut lui
        transmettre l'employé, que le navigateur ne connaît pas au premier chargement."""
        devices = specification.get('zkteco_authorized_device_ids')
        if devices and len(self) == 1:
            context = dict(devices.get('context') or {}, employee_id=self.id)
            specification = dict(specification, zkteco_authorized_device_ids=dict(devices, context=context))
        return super().web_read(specification)

    def _zkteco_card(self, device):
        """Le badge de l'employé : celui que cette pointeuse connaît, à défaut celui d'une autre."""
        users = self.sudo().zkteco_device_user_ids.filtered(lambda u: u.card and u.state != 'deleted')
        return (users.filtered(lambda u: u.device_id == device)[:1] or users[:1]).card or ''

    def _zkteco_valid_biodata(self):
        """Les gabarits valides que les pointeuses ont renvoyés pour l'employé."""
        return self._zkteco_present_users().biodata_ids.filtered('valid')

    def _zkteco_enrollment_by_device(self, devices):
        """Où en est l'employé sur chaque pointeuse : {pointeuse: état}.

        enrolled  elle a confirmé une empreinte, un visage ou une paume valide
        pending   une empreinte lui a été copiée, elle ne l'a pas encore confirmée
        copy      une empreinte prise ailleurs lui conviendrait, elle n'a pas été copiée
        finger    il faut y poser le doigt : autre lecteur, copie refusée ou pas gardée
        none      aucune empreinte prise, nulle part"""
        self.ensure_one()
        valid = self._zkteco_valid_biodata()
        fingers = valid.filtered(lambda b: b.bio_type == '1')
        status = {}
        for device in devices:
            if device in valid.device_user_id.device_id:
                status[device] = 'enrolled'
            elif not fingers:
                status[device] = 'none'
            elif not any(b._zkteco_copy_command(self.zkteco_pin, device) for b in fingers):
                status[device] = 'finger'
            else:
                status[device] = self._zkteco_copy_status(device)
        return status

    def _zkteco_copy_status(self, device):
        """État de la dernière empreinte copiée vers la pointeuse, d'après son journal."""
        log = self.env['zkteco.device.cmd.log'].sudo().search([
            ('device_id', '=', device.id),
            ('cmd', '=like', f'SYNC_BIODATA PIN={self.zkteco_pin} TYPE=1 %')], limit=1)
        if not log or log.state == 'expired':
            return 'copy'
        kept_nothing = (log.state == 'ok' and log.result_at
                        and log.result_at < fields.Datetime.now() - COPY_CONFIRM_DELAY)
        return 'finger' if log.state == 'error' or kept_nothing else 'pending'

    def _zkteco_copy_targets(self, source):
        """Les autres pointeuses autorisées, une fois le doigt posé sur `source` :
        (celles qui acceptent la copie, celles où il faudra le reposer)."""
        self.ensure_one()
        others = (self.sudo().zkteco_authorized_device_ids - source).filtered(
            lambda device: device.device_kind == 'ta' and device.state in ('approved', 'offline'))
        algo = source._get_bio_algo_version(1)
        copied = others.filtered(lambda device: algo and device._get_bio_algo_version(1) == algo)
        return copied, others - copied

    def _zkteco_copy_finger(self, biodata):
        """Copie vers les autres pointeuses autorisées l'empreinte qu'un enrôlement vient
        de donner. Chacune la renvoie ensuite : c'est elle qui confirme."""
        self.ensure_one()
        copied, refinger = self.env['zkteco.device'], self.env['zkteco.device']
        others = sum(self._zkteco_copy_targets(biodata.device_user_id.device_id), self.env['zkteco.device'])
        for device in others:
            command = biodata._zkteco_copy_command(self.zkteco_pin, device)
            if not command:
                refinger |= device
                continue
            device._send_command(device._build_enroll_user_cmd(self), soft=True)
            device._send_command(command, soft=True)
            device._send_command(f'QUERY_BIODATA PIN={self.zkteco_pin}', soft=True)
            copied |= device
        return copied, refinger

    # ── Matrice biométrique (pointeuse × biométrie) ───────────────

    _MATRIX_FINGERS = [
        (0, 'AuG'), (1, 'AnG'), (2, 'MaG'), (3, 'InG'), (4, 'PoG'),
        (5, 'PoD'), (6, 'InD'), (7, 'MaD'), (8, 'AnD'), (9, 'AuD'),
    ]

    @api.depends(
        'zkteco_pin',
        'zkteco_device_user_ids.state',
        'zkteco_device_user_ids.biodata_ids.bio_type',
        'zkteco_device_user_ids.biodata_ids.finger_id',
        'zkteco_device_user_ids.biodata_ids.valid',
        'zkteco_authorized_device_ids',
    )
    def _compute_biometric_matrix(self):
        DOT = ('<span style="display:inline-block;width:12px;height:12px;'
               'border-radius:50%;vertical-align:middle;{bg}"></span>')
        styles = {
            'ok':   'background:#22c55e;',
            'bad':  'background:#f59e0b;',
            None:   'background:transparent;border:1px solid #cbd5e1;',
        }

        def dot(state):
            return DOT.format(bg=styles[state])

        for emp in self:
            if not emp.zkteco_pin:
                emp.biometric_matrix_html = False
                continue

            device_users = emp._zkteco_present_users()
            rows_du = device_users.filtered(lambda du: du.biodata_ids)
            empty_du = device_users - rows_du
            authorized_wo_du = (
                emp.zkteco_authorized_device_ids - device_users.mapped('device_id'))
            empty_count = len(empty_du) + len(authorized_wo_du)
            denom = len(rows_du) + empty_count

            if not rows_du:
                emp.biometric_matrix_html = (
                    '<div style="color:#64748b;font-style:italic">'
                    'Aucune biométrie reçue des pointeuses. Lancez un enrôlement.</div>'
                )
                continue

            cols = [lbl for _fid, lbl in emp._MATRIX_FINGERS] + ['PaG', 'PaD', 'Vis']
            totals = [0] * len(cols)

            ths = ''.join(
                f'<th style="padding:4px 5px;font-size:10px;color:#64748b;'
                f'font-weight:600;text-align:center">{c}</th>' for c in cols
            )
            header = (
                '<tr>'
                '<th style="padding:4px 8px;text-align:left;font-size:11px;'
                'color:#64748b">Pointeuse</th>'
                + ths +
                '<th style="padding:4px 8px;font-size:10px;color:#64748b">Tot.</th>'
                '</tr>'
            )

            body = ''
            for du in rows_du.sorted(lambda d: d.device_id.display_name or ''):
                bio = du.biodata_ids
                fp_valid = {b.finger_id for b in bio if b.bio_type == '1' and b.valid}
                fp_all   = {b.finger_id for b in bio if b.bio_type == '1'}
                palm_valid = {b.finger_id for b in bio if b.bio_type == '8' and b.valid}
                palm_all   = {b.finger_id for b in bio if b.bio_type == '8'}
                face_valid = any(b.bio_type in ('2', '9') and b.valid for b in bio)
                face_all   = any(b.bio_type in ('2', '9') for b in bio)

                cells = ''
                ci = 0

                def cell(valid_set, all_set, key, _ci):
                    if key in valid_set:
                        totals[_ci] += 1
                        return 'ok'
                    if key in all_set:
                        totals[_ci] += 1
                        return 'bad'
                    return None

                for fid, _lbl in emp._MATRIX_FINGERS:
                    st = cell(fp_valid, fp_all, fid, ci)
                    cells += f'<td style="text-align:center;padding:3px">{dot(st)}</td>'
                    ci += 1
                for pid in (0, 1):
                    st = cell(palm_valid, palm_all, pid, ci)
                    cells += f'<td style="text-align:center;padding:3px">{dot(st)}</td>'
                    ci += 1
                # visage
                if face_valid:
                    st = 'ok'; totals[ci] += 1
                elif face_all:
                    st = 'bad'; totals[ci] += 1
                else:
                    st = None
                cells += f'<td style="text-align:center;padding:3px">{dot(st)}</td>'

                body += (
                    '<tr style="border-top:1px solid #f1f5f9">'
                    '<td style="padding:4px 8px;font-size:12px;white-space:nowrap">'
                    '<i class="fa fa-clock-o" style="color:#94a3b8;margin-right:4px"></i>'
                    f'{du.device_id.display_name or ""}</td>'
                    + cells +
                    '<td style="text-align:center;font-size:11px;font-weight:600;'
                    f'color:#15803d">{du.biodata_count}</td>'
                    '</tr>'
                )

            tcells = ''.join(
                '<td style="text-align:center;font-size:10px;color:#475569;'
                f'font-weight:600">{t}/{denom}</td>' for t in totals
            )
            footer = (
                '<tr style="border-top:2px solid #e2e8f0">'
                '<td style="padding:4px 8px;font-size:10px;color:#64748b;'
                'font-weight:600">Présent sur</td>'
                + tcells + '<td></td></tr>'
            )

            legend = (
                '<div style="margin-bottom:6px;font-size:11px;color:#64748b">'
                f'{dot("ok")} valide &#160;&#160; {dot("bad")} présent (invalide) '
                f'&#160;&#160; {dot(None)} absent</div>'
            )
            note = ''
            if empty_count:
                note = (
                    '<div style="margin-top:6px;font-size:11px;color:#94a3b8">'
                    f'+ {empty_count} autre(s) pointeuse(s) sans biométrie '
                    '(masquées).</div>'
                )

            emp.biometric_matrix_html = (
                legend +
                '<div style="overflow-x:auto"><table style="border-collapse:collapse;'
                'width:100%;font-family:ui-sans-serif,system-ui,sans-serif">'
                '<thead>' + header + '</thead>'
                '<tbody>' + body + footer + '</tbody>'
                '</table></div>'
                + note
            )

    @api.model
    def _zkteco_approved_devices(self):
        """Les pointeuses approuvées des sociétés cochées en haut de l'écran : jamais
        celles d'une autre société, que l'utilisateur n'a pas le droit de lire."""
        return self.env['zkteco.device'].search([
            ('state', 'in', ('approved', 'offline')),
            ('device_kind', '=', 'ta'),
            ('company_id', 'in', self.env.companies.ids),
        ])

    @api.depends('zkteco_authorized_device_ids')
    @api.depends_context('uid', 'allowed_company_ids')
    def _compute_available_devices(self):
        all_approved = self._zkteco_approved_devices()
        for emp in self:
            emp.zkteco_available_device_ids = all_approved - emp.zkteco_authorized_device_ids

    # ── attribution du PIN canonique (modèle BioTime : Odoo = maître) ──

    @api.model
    def _zkteco_pins_in_use(self):
        """PIN déjà pris : employés ∪ sas (zkteco.device.user). Crochet : un
        module privé (contrôle d'accès) y ajoute les PIN de ses contacts."""
        used = {0}
        self.env.cr.execute(
            "SELECT zkteco_pin FROM hr_employee WHERE zkteco_pin ~ '^[0-9]+$'")
        used |= {int(r[0]) for r in self.env.cr.fetchall()}
        for p in self.env['zkteco.device.user'].sudo().search([]).mapped('pin'):
            if p and str(p).isdigit():
                used.add(int(p))
        return used

    @api.model
    def _zkteco_pin_upper_bound(self):
        """Plafond exclusif des PIN attribués (None = aucun). Crochet : le
        contrôle d'accès réserve au-dessus une plage de PIN jetables (tickets)."""
        return None

    @api.model
    def _next_zkteco_pin(self):
        """Retourne le prochain PIN libre = max(PIN utilisés sous le plafond) + 1.

        On considère À LA FOIS les zkteco_pin déjà attribués aux employés ET tous
        les zkteco.device.user.pin remontés des pointeuses (le sas contient déjà
        tous les PIN existant physiquement sur les devices). Garantit un empcode
        libre PARTOUT sans interroger les pointeuses en direct.
        """
        plafond = self._zkteco_pin_upper_bound()
        used = self._zkteco_pins_in_use()
        if plafond is not None:
            used = {p for p in used if p < plafond}
        suivant = max(used, default=0) + 1
        if plafond is not None and suivant >= plafond:
            raise UserError(_("Plus aucun PIN libre sous %s.", plafond))
        return str(suivant)

    @api.model_create_multi
    def create(self, vals_list):
        reserved = None
        # À l'IMPORT d'un fichier client, les salariés existent déjà sur les
        # pointeuses avec leurs vrais badges : leur réserver un PIN arbitraire
        # (2, 3, 4…) cassait tout rattachement, et pouvait même tomber sur le
        # badge d'un collègue. Le PIN reste vide : il se renseigne dans le fichier,
        # ou par « À rattacher à un employé » quand la pointeuse envoie ses badges.
        if self.env.context.get('import_file'):
            return super().create(vals_list)
        plafond = self._zkteco_pin_upper_bound()  # calculé une seule fois
        for vals in vals_list:
            if not vals.get('zkteco_pin'):
                # incrémente dans le lot pour éviter les collisions multi-create
                reserved = (int(self._next_zkteco_pin()) if reserved is None
                            else reserved + 1)
                if plafond is not None and reserved >= plafond:
                    raise UserError(_("Plus aucun PIN libre sous %s.", plafond))
                vals['zkteco_pin'] = str(reserved)
        return super().create(vals_list)

    # ── write override — détecte les changements d'autorisation ──

    def _zkteco_set_authorized(self, devices, authorized=True):
        """Aligne les pointeuses autorisées sur un ordre que l'appelant a déjà envoyé
        (enrôlement, suppression), sans le renvoyer. Droits système : l'administrateur
        qui enrôle n'a pas forcément les droits RH."""
        command = 4 if authorized else 3
        self.sudo().with_context(zkteco_commands_sent=True).write({
            'zkteco_authorized_device_ids': [(command, device.id) for device in devices]})

    def write(self, vals):
        old_device_sets = {}
        sync_devices = ('zkteco_authorized_device_ids' in vals
                        and not self.env.context.get('zkteco_commands_sent'))
        if sync_devices:
            for emp in self:
                old_device_sets[emp.id] = set(emp.zkteco_authorized_device_ids.ids)

        result = super().write(vals)

        if sync_devices:
            for emp in self:
                old_ids = old_device_sets.get(emp.id, set())
                new_ids = set(emp.zkteco_authorized_device_ids.ids)
                added   = new_ids - old_ids
                removed = old_ids - new_ids

                for device_id in added:
                    device = self.env['zkteco.device'].browse(device_id)
                    emp._sync_to_device(device, soft=True)

                for device_id in removed:
                    device = self.env['zkteco.device'].browse(device_id)
                    if emp.zkteco_pin:
                        device._send_command(f'DELETE_USER PIN={emp.zkteco_pin}', soft=True)
                        _logger.info(f'[zkteco] auto-DELETE_USER PIN={emp.zkteco_pin} sur {device.serial_number}')

        # Changement de niveau de droit → re-pousse la fiche user (Privilege)
        # sur toutes les pointeuses autorisées. Inutile de re-sync la biométrie.
        if 'zkteco_privilege' in vals:
            for emp in self:
                if not emp.zkteco_pin:
                    continue
                for device in emp.zkteco_authorized_device_ids:
                    device._send_command(device._build_enroll_user_cmd(emp), soft=True)
                    _logger.info(
                        f'[zkteco] auto-ENROLL_USER (privilège={emp.zkteco_privilege}) '
                        f'PIN={emp.zkteco_pin} sur {device.serial_number}'
                    )

        return result

    # ── synchronisation biométrique vers un device ────────────────

    def _sync_to_device(self, device, soft=False):
        """Enrôle l'employé sur le device et pousse les données biométriques disponibles.

        Stratégie (§3.1 spec ZKTeco PUSH) :
        - Toujours : ENROLL_USER (crée/met à jour la fiche utilisateur)
        - Empreintes (type 1) : SYNC_BIODATA si version algo compatible
        - Visage (type 2/9)   : SYNC_BIODATA si version algo compatible,
                                sinon SYNC_BIOPHOTO+PostBackTmpFlag=1 si biophoto disponible

        soft=True (auto-sync déclenché par une écriture RH) : une panne NATS ne
        lève pas — les commandes partent en outbox (voir _send_command)."""
        self.ensure_one()
        if not self.zkteco_pin:
            return

        # 1. Enrôler la fiche utilisateur + créer le mirror sas lié à l'employé
        #    IMMÉDIATEMENT (top-down : ça vient d'Odoo, on connaît déjà l'employé).
        device._send_command(device._build_enroll_user_cmd(self), soft=soft)
        self.env['zkteco.device.user'].sudo()._upsert(
            device.serial_number, self.zkteco_pin, self.name,
            int(self.zkteco_privilege or 0), employee=self)
        _logger.info(f'[zkteco] auto-ENROLL_USER PIN={self.zkteco_pin} sur {device.serial_number}')

        # 2. Les données biométriques de l'employé que ce device n'a pas déjà : le
        #    gabarit pris sur lui vaut mieux que celui d'une autre pointeuse.
        all_biodata = self.env['zkteco.device.biodata'].sudo().search([
            ('employee_id', '=', self.id),
        ])
        own = all_biodata.filtered(lambda b: b.valid and b.device_user_id.device_id == device
                                   and b.device_user_id.state != 'deleted')
        held = {(b.bio_type, b.finger_id) for b in own}
        all_biodata = all_biodata.filtered(lambda b: (b.bio_type, b.finger_id) not in held)
        biophoto = self.env['zkteco.device.biophoto'].sudo().search([
            ('employee_id', '=', self.id),
        ], limit=1)

        for bd in all_biodata:
            bio_type = int(bd.bio_type)
            copy_command = bd._zkteco_copy_command(self.zkteco_pin, device)
            if copy_command:
                device._send_command(copy_command, soft=soft)
                _logger.info(
                    f'[zkteco] SYNC_BIODATA PIN={self.zkteco_pin} type={bio_type} '
                    f'no={bd.finger_id} sur {device.serial_number}'
                )

            elif bio_type in (2, 9) and biophoto and biophoto.photo:
                # Visage : utilise la biophoto pour une re-génération côté device
                photo = biophoto.photo
                photo_b64 = photo.decode() if isinstance(photo, bytes) else (photo or '')
                if not photo_b64:
                    continue
                try:
                    photo_size = len(base64.b64decode(photo_b64, validate=True))
                except (binascii.Error, ValueError):
                    _logger.warning("Photo biométrique illisible pour %s : non envoyée", self.name)
                    continue
                cmd = (
                    f'SYNC_BIOPHOTO PIN={self.zkteco_pin} TYPE={bio_type} '
                    f'NO=0 INDEX=0 SIZE={photo_size} '
                    f'CONTENT={photo_b64} POSTBACK=1'
                )
                device._send_command(cmd, soft=soft)
                _logger.info(
                    f'[zkteco] SYNC_BIOPHOTO PIN={self.zkteco_pin} type={bio_type} '
                    f'size={photo_size} sur {device.serial_number}'
                )
            else:
                _logger.info(
                    f'[zkteco] sync skip PIN={self.zkteco_pin} type={bio_type} '
                    f'no={bd.finger_id} sur {device.serial_number} '
                    f'(algo incompatible, pas de biophoto)'
                )

        # 3. Demander au device de renvoyer ce qu'il a RÉELLEMENT gardé.
        # Le miroir local (panneau "Biométrie enrôlée") reflète ainsi la vérité
        # du device, pas ce qu'on a poussé : le device POST sa BIODATA en retour
        # → _process_biodata → upsert. La commande est mise en file APRÈS les
        # SYNC_* donc le device les traite avant de répondre.
        device._send_command(f'QUERY_BIODATA PIN={self.zkteco_pin}', soft=soft)
        _logger.info(f'[zkteco] QUERY_BIODATA PIN={self.zkteco_pin} sur {device.serial_number}')

    # ── enrollment actions ────────────────────────────────────────

    def action_zkteco_enroll_face(self):
        """Ouvre le wizard d'enrôlement visage (webcam → SYNC_BIOPHOTO)."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': 'Enrôlement visage',
            'res_model': 'zkteco.enroll.face.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_employee_id': self.id},
        }

    def action_zkteco_enroll(self):
        """Ouvre le wizard d'enrôlement (fp / face / card au choix)."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': 'Enrôlement ZKTeco',
            'res_model': 'zkteco.enroll.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_employee_id': self.id,
                'default_enroll_type': 'fp',
            },
        }

    def action_zkteco_sync(self):
        """Sync données — renvoie la fiche aux pointeuses autorisées, avec les empreintes
        et le visage qui leur manquent. Sans pointeuse autorisée : la fiche seule."""
        self.ensure_one()
        if not self.zkteco_pin:
            return
        devices = self.zkteco_authorized_device_ids
        for device in devices:
            self._sync_to_device(device)
        if not devices:
            devices = self._zkteco_approved_devices()
            for device in devices:
                device._send_command(device._build_enroll_user_cmd(self))
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': 'Sync envoyé',
                'message': f'{self.name} → {len(devices)} pointeuse(s).',
                'type': 'success',
                'sticky': False,
            },
        }

    def action_zkteco_remove(self):
        """Efface l'employé de toutes les pointeuses où il est : les autorisées, et
        celles qui le connaissent autrement (enrôlé sur l'appareil, rattaché…)."""
        self.ensure_one()
        if not self.zkteco_pin:
            return
        authorized = self.sudo().zkteco_authorized_device_ids.filtered(
            lambda device: device.device_kind == 'ta')
        users = self._zkteco_present_users().filtered(
            lambda user: user.device_id.state in ('approved', 'offline'))
        targets = {(device.id, self.zkteco_pin) for device in authorized}
        # Le numéro de la pointeuse : elle peut encore connaître l'employé sous un ancien.
        targets |= {(user.device_id.id, user.pin) for user in users}
        devices = authorized | users.device_id
        if not devices:
            devices = self._zkteco_approved_devices()
            targets = {(device.id, self.zkteco_pin) for device in devices}
        for device in devices:
            for pin in sorted(pin for device_id, pin in targets if device_id == device.id):
                device._send_command(f'DELETE_USER PIN={pin}')
        self._zkteco_set_authorized(self.sudo().zkteco_authorized_device_ids, authorized=False)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': 'Suppression envoyée',
                'message': f'{self.name} supprimé de {len(devices)} pointeuse(s).',
                'type': 'warning',
                'sticky': False,
            },
        }


class HrEmployeePublic(models.Model):
    _inherit = 'hr.employee.public'

    zkteco_pin    = fields.Char(readonly=True)
    zkteco_linked = fields.Boolean(readonly=True)
