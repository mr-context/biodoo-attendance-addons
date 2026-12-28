# -*- coding: utf-8 -*-
import json
import logging
import os
from datetime import datetime, timedelta

import pytz

from markupsafe import Markup
from psycopg2 import IntegrityError

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# Illustrations par modèle : dossier + URL statique + registre JSON.
_DEVICE_IMG_DIR = os.path.join(os.path.dirname(__file__), '..', 'static', 'src', 'img', 'devices')
_DEVICE_IMG_URL = '/zkteco_connector/static/src/img/devices/'
_DEVICE_IMG_DEFAULT = 'default.png'


def _tz_get(self):
    """Liste des fuseaux IANA (pattern standard Odoo, cf. res.partner.tz)."""
    return [(tz, tz) for tz in sorted(pytz.all_timezones)]


def _device_image_map():
    """Charge le registre modèle→image (models.json). Clés normalisées en
    minuscules ; les clés `_…` (readme) sont ignorées. Relu à chaque affichage
    (petit fichier, une lecture par chargement de vue)."""
    try:
        with open(os.path.join(_DEVICE_IMG_DIR, 'models.json'), encoding='utf-8') as f:
            raw = json.load(f)
        return {k.strip().lower(): v for k, v in raw.items() if not k.startswith('_')}
    except (OSError, ValueError):  # fichier absent ou JSON invalide → pas d'illustration
        return {}

OFFLINE_THRESHOLD_MINUTES = 2
# Au-delà, une alerte persistante (activité) est créée pour les gestionnaires.
OFFLINE_ALERT_MINUTES = 30

# A device polls every few seconds; a bare heartbeat that only bumps last_seen
# is debounced to at most one write per this window. This kills the FK-lock
# contention (SerializationFailure) caused by concurrent heartbeats racing on
# the same row under REPEATABLE READ.
LAST_SEEN_DEBOUNCE_SECONDS = 30

# Fenêtre des pointages redemandés aux pointeuses après un redémarrage du bridge.
# C'est aussi celle du filet _cron_resolve_recent, qui recalcule ces journées
# toutes les 15 min : les deux doivent rester égales.
RATTRAPAGE_JOURS = 3
# Dernier démarrage du bridge pour lequel le rattrapage a été demandé.
_ICP_DEMARRAGE_BRIDGE = 'zkteco_connector.bridge_started_at'
# Alertes du bridge déjà signalées : {« code|n° de série »: id de l'activité}.
_ICP_ALERTES_BRIDGE = 'zkteco_connector.alertes_bridge'
# Elles signalent un événement passé : le bridge cesse d'en parler au bout d'un
# temps, sans que rien n'ait été réparé.
_ALERTES_EVENEMENT = ('pointage_illisible', 'adresse_double')

# Réponse reçue, mais liste plus courte qu'annoncé : au-delà, le nombre annoncé est tenu pour faux.
USERS_LATE_AFTER = timedelta(minutes=5)

DEBUT_POINTEUSES = datetime(2000, 1, 1)   # leur horloge ne connaît rien avant

# Integer-typed device fields (parsed from the ADMS info map).
_INT_FIELDS = frozenset({
    'user_count', 'fp_count', 'face_count', 'admin_count',
    'attlog_count', 'transaction_count', 'lock_count',
    'max_user_count', 'max_fp_count', 'max_face_count', 'max_attlog_count',
})
ONLINE_THRESHOLD_MINUTES  = 2   # last_seen < 2 min → considered online (device poll ~10-30s + debounce 30s → sûr, pas de clignotement)

# ADMS field names → Odoo field names
_INFO_MAP = {
    # Identity
    'DeviceName':       'device_name',
    'OEMVendor':        'oem_vendor',
    'ProductTime':      'product_time',
    'DeviceID':         'device_id_raw',
    'Language':         'language_code',
    # Hardware
    'Platform':         'platform',
    'FirmwareVer':      'firmware_version',
    'FWVersion':        'firmware_version',
    # Network
    'IPAddress':        'ip_address',
    'MACAddress':       'mac_address',
    'MAC':              'mac_address',
    'PushVer':          'push_version',
    'PushVersion':      'push_version',
    # Capacity — current
    'UserCount':        'user_count',
    'FPCount':          'fp_count',
    'FaceCount':        'face_count',
    'AttLogCount':      'attlog_count',
    'TransactionCount': 'transaction_count',
    'LockCount':        'lock_count',
    'AdminCount':       'admin_count',
    # Capacity — maximum
    'MaxUserCount':     'max_user_count',
    'MaxFingerCount':   'max_fp_count',
    'MaxFaceCount':     'max_face_count',
    'MaxAttLogCount':   'max_attlog_count',
    # Biometric algo versions (colon-separated, index = bio_type)
    'MultiBioVersion':  'multi_bio_version',
}


class ZktecoDevice(models.Model):
    _name = 'zkteco.device'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Pointeuse'
    _rec_name = 'display_name'
    _order = 'last_seen desc'

    # ── Identity ──────────────────────────────────────────────────
    serial_number = fields.Char(string='N° Série', required=True, index=True, copy=False)
    # Pointeuse (protocole ADMS) ou terminal de contrôle d'accès (Security PUSH,
    # DeviceType=acc). Fixé par le bridge selon ce que l'appareil déclare à
    # chaque connexion — jamais saisi. Un terminal A&C ne reçoit AUCUNE commande
    # de pointeuse (voir _send_command) et n'apparaît pas parmi les pointeuses.
    device_kind = fields.Selection(
        [('ta', 'Pointeuse'), ('ac', "Contrôle d'accès")],
        string="Type d'appareil", required=True, default='ta', index=True,
        readonly=True, copy=False)
    custom_name   = fields.Char(
        string='Nom personnalisé', copy=False,
        help="Nom donné par l'utilisateur (ex: « Pointeuse salle de réunion »). "
             "S'il est renseigné, il remplace le modèle + n° série partout dans l'app.",
    )
    device_name   = fields.Char(string='Modèle',           readonly=True)
    oem_vendor    = fields.Char(string='Fabricant',        readonly=True)
    product_time  = fields.Char(string='Date fabrication', readonly=True)
    device_id_raw = fields.Char(string='Identifiant de la pointeuse',        readonly=True)
    language_code = fields.Char(string='Code langue',      readonly=True)

    # Société propriétaire de la pointeuse : tout ce qui en vient (pointages
    # bruts, utilisateurs, photos…) en hérite, pour les règles multi-société.
    company_id = fields.Many2one('res.company', string='Société', required=True, index=True,
                                 default=lambda self: self.env.company)
    display_name = fields.Char(compute='_compute_display_name', store=True, string='Nom')
    # Illustration du modèle : mappée via models.json, sinon mockup par défaut.
    device_image_url = fields.Char(compute='_compute_device_image_url', string='Illustration')

    # ── Hardware ──────────────────────────────────────────────────
    platform         = fields.Char(string='Plateforme', readonly=True)
    firmware_version = fields.Char(string='Firmware',   readonly=True)

    # ── Network ───────────────────────────────────────────────────
    ip_address   = fields.Char(string='Adresse IP',  readonly=True)
    mac_address  = fields.Char(string='Adresse MAC', readonly=True)
    push_version = fields.Char(string='Push Proto',  readonly=True)

    # ── Fuseau horaire (F-8) ──────────────────────────────────────
    # Fuseau propre à CETTE pointeuse (multi-sites : une pointeuse à Sydney et une
    # à Alger n'ont pas le même). Poussé au bridge (SET_TZ) → le bloc d'init annonce
    # le bon TimeZone (horloge/affichage device) et les ATTLOG sont interprétés dans
    # ce fuseau. Défaut = fuseau de la société / de l'utilisateur.
    device_timezone = fields.Selection(
        _tz_get, string='Fuseau horaire',
        default=lambda self: (self.env.company.partner_id.tz
                              or self.env.user.tz or 'UTC'),
        help="Fuseau horaire de la pointeuse. Détermine l'heure affichée sur "
             "l'appareil et l'interprétation des pointages. À régler par site.")
    device_time_preview = fields.Char(
        string='Heure appliquée', compute='_compute_device_time_preview',
        help="Heure qui sera affichée sur la pointeuse avec ce fuseau "
             "(heure serveur convertie). Aperçu au moment de l'affichage.")

    # ── Localisation (vue carte) ──────────────────────────────────
    latitude  = fields.Float(string='Latitude',  digits=(10, 7))
    longitude = fields.Float(string='Longitude', digits=(10, 7))
    location_address = fields.Char(string='Adresse / site')
    # Partenaire technique porteur des coordonnées GPS : la vue carte (web_map)
    # trace un res.partner via partner_latitude/longitude. On le synchronise
    # depuis les coords saisies ici (pas de géocodage : on écrit les coords brutes).
    partner_id = fields.Many2one('res.partner', string='Point carte',
                                 ondelete='set null', copy=False)

    # ── Capacity: current ─────────────────────────────────────────
    user_count        = fields.Integer(string='Utilisateurs',  readonly=True)
    fp_count          = fields.Integer(string='Empreintes',    readonly=True)
    face_count        = fields.Integer(string='Visages',       readonly=True)
    admin_count       = fields.Integer(string='Admins',        readonly=True)
    attlog_count      = fields.Integer(string='Logs présence', readonly=True)
    transaction_count = fields.Integer(string='Transactions',  readonly=True)
    lock_count        = fields.Integer(string='Serrures',      readonly=True)

    # ── Capacity: maximum ─────────────────────────────────────────
    max_user_count   = fields.Integer(string='Max utilisateurs',  readonly=True)
    max_fp_count     = fields.Integer(string='Max empreintes',    readonly=True)
    max_face_count   = fields.Integer(string='Max visages',       readonly=True)
    max_attlog_count = fields.Integer(string='Max logs présence', readonly=True)

    # Sur la fiche employé (contexte employee_id) : où en est CET employé ici.
    employee_enrollment = fields.Selection([
        ('enrolled', 'Enrôlé'),
        ('pending', 'Copie envoyée'),
        ('copy', 'À copier'),
        ('finger', 'Doigt à reposer'),
        ('none', 'Aucune empreinte'),
    ], string='Enrôlement', compute='_compute_employee_enrollment',
        help="« À copier » : « Sync données » y copie l'empreinte prise ailleurs. "
             "« Doigt à reposer » : l'empreinte prise ailleurs n'y est pas lisible.")

    # ── Biometric algo versions ────────────────────────────────────
    multi_bio_version = fields.Char(
        string='Version algo bio', readonly=True,
        help='MultiBioVersion reçu à l\'enregistrement — index = bio_type, valeur = version algo. Ex: 0:10:0:7:0:0:0:0:0:0',
    )

    # ── Lifecycle ─────────────────────────────────────────────────
    state = fields.Selection([
        ('pending',  'En attente'),
        ('approved', 'Approuvé'),
        ('offline',  'Hors ligne'),
        ('rejected', 'Rejeté'),
    ], default='pending', readonly=True, index=True)

    # Une pointeuse qui arrive peut déjà contenir des personnes. Tant qu'elle n'a pas donné leur
    # liste, un numéro libre dans Odoo peut être celui de quelqu'un : rien n'est écrit dessus.
    users_awaited = fields.Boolean(string='Liste des personnes attendue', readonly=True, copy=False)
    users_answered_at = fields.Datetime(string='Liste confirmée le', readonly=True, copy=False)

    is_online = fields.Boolean(
        string='En ligne',
        compute='_compute_is_online',
        help='Vrai si la pointeuse a été vue il y a moins de 5 minutes.',
    )

    first_seen    = fields.Datetime(string='Première connexion', readonly=True)
    last_seen     = fields.Datetime(string='Dernière activité',  readonly=True)
    approved_by   = fields.Many2one('res.users', string='Approuvé par',   readonly=True, copy=False)
    approved_date = fields.Datetime(string='Date approbation',            readonly=True, copy=False)

    attendance_count     = fields.Integer(compute='_compute_counts', string='Pointages')
    device_user_count    = fields.Integer(compute='_compute_counts', string='Utilisateurs des pointeuses')
    pending_user_count   = fields.Integer(compute='_compute_counts', string='En attente')
    pending_attlog_count = fields.Integer(compute='_compute_counts', string='Quarantaine')
    raw_attlog_count     = fields.Integer(compute='_compute_counts', string='Pointages bruts')
    anomaly_attlog_count = fields.Integer(compute='_compute_counts', string='Anomalies')
    cmd_error_count      = fields.Integer(compute='_compute_counts', string='Erreurs cmds')

    _serial_unique = models.Constraint(
        'UNIQUE(serial_number)',
        'Le numéro de série doit être unique.',
    )

    # ── computed ──────────────────────────────────────────────────

    @api.depends('custom_name', 'device_name', 'serial_number')
    def _compute_display_name(self):
        for d in self:
            if d.custom_name:
                d.display_name = d.custom_name
            elif d.device_name:
                d.display_name = f"{d.device_name} ({d.serial_number})"
            else:
                d.display_name = d.serial_number

    @api.depends('device_name', 'platform')
    def _compute_device_image_url(self):
        mapping = _device_image_map()
        for d in self:
            fname = None
            for key in (d.device_name, d.platform):
                if key and key.strip().lower() in mapping:
                    fname = mapping[key.strip().lower()]
                    break
            # image mappée ET présente sur le disque, sinon mockup par défaut
            if fname and os.path.exists(os.path.join(_DEVICE_IMG_DIR, fname)):
                d.device_image_url = _DEVICE_IMG_URL + fname
            else:
                d.device_image_url = _DEVICE_IMG_URL + _DEVICE_IMG_DEFAULT

    def _compute_is_online(self):
        threshold = fields.Datetime.now() - timedelta(minutes=ONLINE_THRESHOLD_MINUTES)
        for d in self:
            d.is_online = bool(
                d.state == 'approved'
                and d.last_seen
                and d.last_seen >= threshold
            )

    @api.depends('serial_number')
    def _compute_counts(self):
        Att    = self.env['hr.attendance'].sudo()
        DU     = self.env['zkteco.device.user'].sudo()
        Attlog = self.env['zkteco.device.attlog'].sudo()
        CmdLog = self.env['zkteco.device.cmd.log'].sudo()
        for d in self:
            d.attendance_count     = Att.search_count([('zkteco_device_sn', '=', d.serial_number)])
            d.device_user_count    = DU.search_count([('device_id', '=', d.id)])
            d.pending_user_count   = DU.search_count([('device_id', '=', d.id), ('state', '=', 'new')])
            d.pending_attlog_count = Attlog.search_count([('device_id', '=', d.id), ('state', '=', 'pending')])
            d.raw_attlog_count     = Attlog.search_count([('device_id', '=', d.id)])
            d.anomaly_attlog_count = Attlog.search_count([('device_id', '=', d.id), ('state', '=', 'anomaly')])
            d.cmd_error_count      = CmdLog.search_count([('device_id', '=', d.id), ('is_error', '=', True)])

    # ── smart buttons ─────────────────────────────────────────────

    def action_view_attendances(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': f'Pointages — {self.display_name}',
            'res_model': 'hr.attendance',
            'view_mode': 'list,form',
            'domain': [('zkteco_device_sn', '=', self.serial_number)],
        }

    def action_view_device_users(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': f'Utilisateurs — {self.display_name}',
            'res_model': 'zkteco.device.user',
            'view_mode': 'list,form',
            'domain': [('device_id', '=', self.id)],
            'context': {'default_device_id': self.id},
        }

    def action_view_pending_users(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': f'À rattacher — {self.display_name}',
            'res_model': 'zkteco.device.user',
            'view_mode': 'list,form',
            'domain': [('device_id', '=', self.id), ('state', '=', 'new')],
            'context': {'default_device_id': self.id},
        }

    def action_view_cmd_logs(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': f'Journal commandes — {self.display_name}',
            'res_model': 'zkteco.device.cmd.log',
            'view_mode': 'list',
            'domain': [('device_id', '=', self.id)],
            'context': {'default_device_id': self.id},
        }

    def action_view_attlog_quarantine(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': f'Quarantaine — {self.display_name}',
            'res_model': 'zkteco.device.attlog',
            'view_mode': 'list,form',
            'domain': [('device_id', '=', self.id), ('state', '=', 'pending')],
        }

    def action_view_raw_attlog(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': f'Pointages bruts — {self.display_name}',
            'res_model': 'zkteco.device.attlog',
            'view_mode': 'list,form',
            'domain': [('device_id', '=', self.id)],
            'context': {'search_default_group_state': 1},
        }

    def action_view_attlog_anomalies(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': f'Anomalies — {self.display_name}',
            'res_model': 'zkteco.device.attlog',
            'view_mode': 'list,form',
            'domain': [('device_id', '=', self.id), ('state', '=', 'anomaly')],
        }

    # ── approval ──────────────────────────────────────────────────

    def action_open_approve_wizard(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': 'Approuver le terminal' if self.device_kind == 'ac' else 'Approuver la pointeuse',
            'res_model': 'zkteco.approve.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_device_id': self.id},
        }

    def action_reject(self):
        self.ensure_one()
        self.write({'state': 'rejected'})
        if self.device_kind == 'ac':
            return self._notif('Terminal rejeté', f'{self.display_name} est ignoré.', 'warning')
        return self._notif('Pointeuse rejetée', f'{self.display_name} est ignorée.', 'warning')

    def action_reset_to_pending(self):
        self.ensure_one()
        self.write({'state': 'pending'})

    # ── remote commands (per ADMS protocol) ───────────────────────

    def action_reboot(self):
        """REBOOT — redémarre le device (§12.7.1)."""
        self.ensure_one()
        self._send_command('REBOOT')
        return self._notif('Redémarrage', f'{self.display_name} va redémarrer.', 'warning')

    def action_refresh_info(self):
        """INFO — demande au device d'envoyer sa configuration (§12.4.3)."""
        self.ensure_one()
        self._send_command('INFO')
        return self._notif('Infos demandées', 'La pointeuse va envoyer ses informations.')

    def action_purge_commands(self):
        """PURGE — vide la file de commandes du device côté bridge (équivalent
        BioTime TerminalClearCommand). Remède à une file bloquée : le bridge
        supprime les commandes en attente/non confirmées et remonte un résultat
        'expired' pour chacune (les lignes du journal se ferment)."""
        self.ensure_one()
        self._send_command('PURGE')
        return self._notif('File purgée',
                           f'Les commandes en attente de {self.display_name} ont été purgées.',
                           'warning')

    def action_query_employees(self):
        """QUERY_USERS — récupère les utilisateurs enrôlés."""
        self.ensure_one()
        self._send_command('QUERY_USERS')
        return self._notif('Synchro lancée', f'{self.display_name} va envoyer ses utilisateurs.')

    # ── les personnes déjà sur la pointeuse ───────────────────────

    def _zkteco_users_known(self):
        """La pointeuse a-t-elle donné la liste de ses personnes ? Elle peut répondre « OK » avant
        d'avoir tout envoyé : on compare avec le nombre qu'elle annonce, sans attendre toujours."""
        self.ensure_one()
        device = self.sudo()
        if not device.users_awaited or device.device_kind == 'ac':
            return True
        if not device.users_answered_at:
            return False
        received = self.env['zkteco.device.user'].sudo().search_count([
            ('device_id', '=', device.id), ('state', '!=', 'deleted')])
        if received < device.user_count and fields.Datetime.now() < device.users_answered_at + USERS_LATE_AFTER:
            return False
        device.users_awaited = False
        return True

    def _zkteco_users_answered(self):
        """Elle vient de répondre à une demande de liste. Une erreur compte : une pointeuse vide."""
        for device in self.sudo().filtered('users_awaited'):
            device.users_answered_at = device.users_answered_at or fields.Datetime.now()
            device._zkteco_users_known()

    @api.model
    def _zkteco_ask_missing_lists(self):
        """Filet : le bridge demande la liste à l'approbation, mais la demande ou la réponse a pu se perdre."""
        for device in self.sudo().search([
                ('users_awaited', '=', True), ('state', '=', 'approved'), ('device_kind', '=', 'ta'),
                ('approved_date', '<', fields.Datetime.now() - USERS_LATE_AFTER)]):
            asked = self.env['zkteco.device.cmd.log'].sudo().search_count([
                ('device_id', '=', device.id), ('cmd', '=', 'QUERY_USERS'),
                ('state', 'in', ('requested', 'pending_publish', 'published'))], limit=1)
            if not device._zkteco_users_known() and not device.users_answered_at and not asked:
                device._send_command('QUERY_USERS', soft=True)

    def action_enroll_all_employees(self):
        """Écrit sur la pointeuse tous les employés de SA société. Celui dont le numéro y est
        déjà pris par une autre personne est laissé de côté : il la remplacerait."""
        self.ensure_one()
        if not self._zkteco_users_known():
            return self._notif('Pas encore', _(
                "%s n'a pas encore donné la liste de ses personnes. Rien n'est envoyé : un employé pourrait "
                "prendre la place de quelqu'un. Réessayez dans quelques minutes.", self.display_name), 'warning')
        employees = self.env['hr.employee'].sudo().search([
            ('zkteco_pin', '!=', False), ('company_id', '=', self.company_id.id)])
        skipped = employees.filtered(lambda employee: employee._zkteco_number_taken(self))
        employees -= skipped
        Users = self.env['zkteco.device.user'].sudo()
        for emp in employees:
            self._send_command(self._build_enroll_user_cmd(emp))
            Users._upsert(self.serial_number, emp.zkteco_pin, emp.name, int(emp.zkteco_privilege or 0), employee=emp)
        employees._zkteco_set_authorized(self)
        message = f'{len(employees)} employé(s) → {self.display_name}'
        if skipped:
            message += ('. Pas envoyés, leur numéro y est déjà pris : %s. Voir « À rattacher à un employé ».'
                        % ', '.join(skipped.mapped('name')))
        return self._notif('Enrôlement', message, 'warning' if skipped else 'success')

    def action_remove_all_employees(self):
        """Ouvre le wizard de confirmation avant de vider le device."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': 'Vider la pointeuse',
            'res_model': 'zkteco.wipe.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_device_id': self.id},
        }

    def action_full_sync(self):
        """FULL_SYNC — force le device à tout re-envoyer (users, empreintes, pointages).
        Côté bridge : stamps remis à 0 + REBOOT → le device re-pousse tout, qui
        retransite normalement par les handlers NATS.
        (I-11) L'ancien `svc.replay_subject('zkteco.ta.operlog.>')` était un no-op :
        sur un consumer durable, JetStream reprend au dernier ack, donc rien n'était
        rejoué. Le FULL_SYNC device suffit ; l'appel trompeur est retiré."""
        self.ensure_one()
        self._send_command('FULL_SYNC')
        return self._notif(
            'Sync complet lancé',
            f'{self.display_name} : redémarrage de la pointeuse et renvoi complet en cours.',
        )

    def action_query_attlog(self):
        """QUERY_ATTLOG — demande au device de renvoyer ses pointages sur les 30 derniers jours."""
        self.ensure_one()
        self._send_command(self._cmd_query_attlog(30))
        return self._notif('Pointages demandés', f'{self.display_name} va renvoyer ses pointages des 30 derniers jours.')

    def _cmd_query_attlog(self, jours=None):
        """Commande « renvoie tes pointages des N derniers jours » ; sans `jours`,
        tous ceux qui peuvent être relus (_debut_historique)."""
        self.ensure_one()
        now = self._heure_locale(fields.Datetime.now())
        start = now - timedelta(days=jours) if jours else self._debut_historique()
        return f"QUERY_ATTLOG START={start:%Y-%m-%dT%H:%M:%S} END={now:%Y-%m-%dT%H:%M:%S}"

    def _heure_locale(self, quand):
        """La pointeuse raisonne en heure locale : une plage est exprimée dans son
        fuseau, pas dans celui du serveur."""
        tz = pytz.timezone(self.device_timezone or 'UTC')
        return pytz.utc.localize(quand).astimezone(tz).replace(tzinfo=None)

    def _debut_historique(self):
        """À partir de quand les pointages peuvent être relus, à l'heure de la
        pointeuse. Ceux reçus avant un changement de fuseau ont été lus dans l'ancien :
        relus, ils seraient décalés, donc en double. Un jour de marge, comme
        _rattrapage_possible."""
        self.ensure_one()
        changement = self.env['zkteco.device.cmd.log'].sudo().search(
            [('device_id', '=', self.id), ('cmd', '=like', 'SET_TZ %')], order='create_date desc', limit=1)
        if changement and self.env['zkteco.device.attlog'].sudo().search_count([
                ('device_id', '=', self.id), ('source', '=', 'device'),
                ('create_date', '<', changement.create_date)], limit=1):
            return self._heure_locale(changement.create_date) + timedelta(days=1)
        return DEBUT_POINTEUSES

    def action_clear_logs(self):
        """Ouvre l'assistant d'effacement des pointages : il exige une relecture
        récente et le numéro de série (zkteco.wipe.wizard)."""
        self.ensure_one()
        vue = self.env.ref('zkteco_connector.view_zkteco_clear_logs_wizard_form', raise_if_not_found=False)
        if not vue:
            # Fichiers à jour, module pas encore : l'assistant s'ouvrirait sur
            # « Vider le device », qui supprime les utilisateurs.
            raise UserError(_("Mettez à jour le module ZKTeco avant d'effacer les pointages."))
        return {
            'type': 'ir.actions.act_window',
            'name': _('Effacer les pointages de la pointeuse'),
            'res_model': 'zkteco.wipe.wizard',
            'view_mode': 'form',
            'views': [(vue.id, 'form')],
            'target': 'new',
            'context': {'default_device_id': self.id},
        }

    # ── fuseau horaire (F-8) ──────────────────────────────────────

    @api.depends('device_timezone')
    def _compute_device_time_preview(self):
        # fields.Datetime.now() = maintenant en UTC (naïf) → on localise puis convertit.
        utc_now = pytz.utc.localize(fields.Datetime.now())
        for d in self:
            if d.device_timezone:
                try:
                    local = utc_now.astimezone(pytz.timezone(d.device_timezone))
                    d.device_time_preview = local.strftime('%H:%M — %d/%m/%Y (%Z, UTC%z)')
                except pytz.UnknownTimeZoneError:
                    d.device_time_preview = _('Fuseau inconnu : %s', d.device_timezone)
            else:
                d.device_time_preview = ''

    def write(self, vals):
        fuseau_change = (self.filtered(lambda d: d.device_timezone != vals['device_timezone'])
                         if 'device_timezone' in vals else self.browse())
        res = super().write(vals)
        if 'device_timezone' in vals:
            self._push_device_timezone()
            fuseau_change._noter_changement_fuseau()
        if {'latitude', 'longitude', 'location_address', 'custom_name'} & set(vals):
            self._sync_map_partner()
        return res

    def _sync_map_partner(self):
        """Synchronise le partenaire technique (point carte) avec les coordonnées
        GPS saisies. La vue carte web_map place le marqueur directement sur
        partner_latitude/longitude (pas de géocodage). Créé à la demande."""
        Partner = self.env['res.partner'].sudo()
        for d in self:
            if not (d.latitude or d.longitude):
                continue
            vals = {
                'name': d.display_name or d.serial_number or 'Pointeuse',
                'partner_latitude': d.latitude,
                'partner_longitude': d.longitude,
            }
            if d.location_address:
                vals['street'] = d.location_address
            if d.partner_id:
                d.partner_id.write(vals)
            else:
                d.partner_id = Partner.create(vals)

    def action_apply_timezone(self):
        """F-8 — applique le fuseau sur la pointeuse en 2 temps :
        1) `settz` SYNCHRONE : le bridge enregistre le fuseau ET confirme la valeur
           appliquée → on vérifie qu'elle égale bien ce qu'Odoo annonce (pas de
           reboot dans le vide si le device est hors ligne ou le fuseau invalide) ;
        2) REBOOT : le device relit le TimeZone à sa ré-inscription."""
        self.ensure_one()
        from odoo.exceptions import UserError
        from odoo.addons.core_nats.services.nats_service import get_service
        if self.device_kind != 'ta':
            raise UserError(_("Le fuseau d'un terminal de contrôle d'accès ne se "
                              "règle pas encore depuis Odoo."))
        if not self.device_timezone:
            raise UserError("Choisissez d'abord un fuseau horaire.")
        svc = get_service()
        if not svc or not svc.is_running:
            raise UserError("Le service NATS n'est pas démarré.")
        resp = svc.request_sync(
            'zkteco.ta.bridge.settz',
            {'sn': self.serial_number, 'tz': self.device_timezone}, timeout=3)
        if not resp:
            raise UserError("Le bridge n'a pas répondu (hors ligne ?). Réessayez.")
        if not resp.get('ok') or resp.get('timezone') != self.device_timezone:
            reason = resp.get('error') or resp.get('timezone') or '—'
            raise UserError(
                "Le bridge n'a pas pu appliquer le fuseau (%s). La pointeuse est "
                "peut-être encore hors ligne — réessayez quand elle est connectée." % reason)
        # Vérifié côté bridge → redémarrage pour appliquer sur l'appareil.
        self._send_command('REBOOT')
        return self._notif(
            'Fuseau appliqué',
            "%s : fuseau %s vérifié côté bridge (%s) — redémarrage envoyé." % (
                self.display_name, self.device_timezone, self.device_time_preview))

    def _noter_changement_fuseau(self):
        """Trace le changement de fuseau dans le journal des commandes : les
        pointages déjà reçus ont été lus dans l'ancien fuseau (voir
        _rattrapage_possible). Ligne close d'office : la pointeuse ne répond rien."""
        now = fields.Datetime.now()
        self.env['zkteco.device.cmd.log'].sudo().create([{
            'device_id':    d.id,
            'cmd':          f"SET_TZ TZ={d.device_timezone or ''}",
            'state':        'ok',
            'requested_by': self.env.uid,
            'requested_at': now,
            'result_at':    now,
        } for d in self if d.device_kind == 'ta'])

    def _push_device_timezone(self):
        """F-8 — pousse le fuseau de chaque device au bridge (SET_TZ).
        Publication DIRECTE (pas via _send_command) : SET_TZ est une config interne
        au bridge, acquittée sans retour device — la tracer dans cmd.log créerait
        des lignes 'requested' orphelines à chaque réconciliation. Si NATS est
        arrêté, on ignore : la réconciliation (bridge.online / cron) re-poussera.
        Le device applique le nouvel offset à sa prochaine ré-inscription
        (ou via FULL_SYNC pour forcer)."""
        from odoo.addons.core_nats.services.nats_service import get_service
        svc = get_service()
        if not svc or not svc.is_running:
            return
        for d in self:
            # SET_TZ est un réglage de pointeuse (bloc d'initialisation ADMS).
            if d.device_kind != 'ta':
                continue
            if d.serial_number and d.device_timezone:
                svc.publish_js_sync(f'zkteco.ta.cmd.{d.serial_number}',
                                    {'cmd': f'SET_TZ TZ={d.device_timezone}'})

    # ── helpers ───────────────────────────────────────────────────

    def _send_command(self, cmd_str: str, soft: bool = False):
        """Publie une commande sémantique vers le bridge via NATS JetStream.

        soft=False (défaut, actions interactives) : lève UserError si NATS est
        indisponible — feedback direct à l'opérateur.
        soft=True (auto-sync déclenché par une écriture RH) : n'échoue JAMAIS.
        La commande est journalisée en 'pending_publish' (outbox) et republiée
        automatiquement au prochain `bridge.online`. Ainsi une panne NATS ne
        bloque plus l'édition d'un employé."""
        import uuid as _uuid
        from odoo.addons.core_nats.services.nats_service import get_service
        from odoo.exceptions import UserError

        # Garde-fou central : les commandes de pointeuse (utilisateurs,
        # empreintes, pointages…) sont au format ADMS ; un terminal de contrôle
        # d'accès ne les comprend pas, ou les interpréterait mal.
        if self.device_kind == 'ac':
            if soft:
                _logger.info("[zkteco] commande de pointeuse ignorée pour le terminal "
                             "de contrôle d'accès %s : %s", self.serial_number, cmd_str[:80])
                return
            raise UserError(_(
                "%s est un terminal de contrôle d'accès : il ne reçoit pas les "
                "commandes des pointeuses.", self.display_name))

        svc = get_service()

        client_uuid = str(_uuid.uuid4())
        now = fields.Datetime.now()

        log = self.env['zkteco.device.cmd.log'].sudo().create({
            'device_id':    self.id,
            'cmd':          cmd_str[:512],
            'state':        'requested',
            'cmd_uuid':     client_uuid,
            'requested_by': self.env.uid,
            'requested_at': now,
        })

        def _defer(reason):
            # Entière : elle sera renvoyée telle quelle (une empreinte dépasse 512 caractères).
            log.sudo().write({'state': 'pending_publish', 'cmd': cmd_str})
            _logger.warning("[zkteco] commande différée (outbox) — %s: %s sur %s",
                            reason, cmd_str[:80], self.serial_number)

        if not svc or not svc.is_running:
            if soft:
                _defer('NATS arrêté')
                return
            raise UserError(
                "Le service NATS n'est pas démarré. "
                "Démarrez-le depuis le menu ZKTeco avant d'envoyer des commandes."
            )

        ok = svc.publish_js_sync(
            f'zkteco.ta.cmd.{self.serial_number}',
            {'cmd': cmd_str, 'client_cmd_uuid': client_uuid},
        )
        if not ok:
            if soft:
                _defer('publication NATS échouée')
                return
            log.sudo().write({'state': 'expired'})
            raise UserError(
                f"La commande n'a pas pu être publiée sur NATS JetStream "
                f"(pointeuse {self.serial_number}). Vérifiez la connexion NATS."
            )

        log.sudo().write({'state': 'published', 'published_at': fields.Datetime.now()})
        _logger.info(f"[zkteco] → {self.serial_number}: {cmd_str[:80]} (uuid={client_uuid})")

    @api.model
    def _republish_pending_commands(self):
        """Republie les commandes restées en 'pending_publish' (outbox) quand
        NATS était indisponible. Appelé sur l'évènement `bridge.online` — pas de
        cron. La commande d'origine est ré-émise avec le même UUID de corrélation."""
        from odoo.addons.core_nats.services.nats_service import get_service
        svc = get_service()
        if not svc or not svc.is_running:
            return
        pending = self.env['zkteco.device.cmd.log'].sudo().search([
            ('state', '=', 'pending_publish'),
            ('device_id', '!=', False),
        ], order='create_date asc', limit=500)
        sent = 0
        for log in pending:
            device = log.device_id
            if not device.serial_number:
                continue
            ok = svc.publish_js_sync(
                f'zkteco.ta.cmd.{device.serial_number}',
                {'cmd': log.cmd, 'client_cmd_uuid': log.cmd_uuid},
            )
            if ok:
                log.write({'state': 'published', 'published_at': fields.Datetime.now(), 'cmd': log.cmd[:512]})
                sent += 1
            else:
                break  # NATS retombé — on réessaiera au prochain bridge.online
        if sent:
            _logger.info("[zkteco] outbox: %d commande(s) en attente republiée(s)", sent)

    def _build_enroll_user_cmd(self, employee, card: str = '') -> str:
        """Construit la commande sémantique ENROLL_USER pour le bridge Go.
        NAME doit être en dernier (peut contenir des espaces). Sans nouveau `card`, on
        renvoie le badge connu : une carte vide l'effacerait de la pointeuse."""
        card = card or employee._zkteco_card(self)
        pin  = str(employee.zkteco_pin).strip()
        name = (employee.name or '')[:24].replace('\t', ' ')
        pri  = employee.zkteco_privilege or '0'   # 0=user 2=enrôleur 6=admin 14=super admin
        return f'ENROLL_USER PIN={pin} PRI={pri} CARD={card} NAME={name}'

    @staticmethod
    def _notif(title: str, message: str, ntype: str = 'success') -> dict:
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {'title': title, 'message': message, 'type': ntype, 'sticky': False},
        }

    def action_add_to_authorized(self):
        """Ajoute ce device aux pointeuses autorisées de l'employé (context employee_id).
        Déclenche ENROLL_USER + sync biométrique via le write override sur hr.employee.
        Sans action en retour, la fiche se recharge sur place et garde son onglet."""
        self.ensure_one()
        employee_id = self.env.context.get('employee_id')
        if not employee_id:
            return False
        employee = self.env['hr.employee'].sudo().browse(employee_id)
        if not employee.exists():
            return False
        employee.write({'zkteco_authorized_device_ids': [(4, self.id)]})
        return False

    def action_remove_from_authorized(self):
        """Retire ce device des pointeuses autorisées de l'employé (context employee_id).
        Déclenche DELETE_USER via le write override sur hr.employee.
        Sans action en retour, comme action_add_to_authorized."""
        self.ensure_one()
        employee_id = self.env.context.get('employee_id')
        if not employee_id:
            return False
        employee = self.env['hr.employee'].sudo().browse(employee_id)
        if not employee.exists():
            return False
        employee.write({'zkteco_authorized_device_ids': [(3, self.id)]})
        return False

    @api.depends_context('employee_id')
    def _compute_employee_enrollment(self):
        employee = self.env['hr.employee'].sudo().browse(self.env.context.get('employee_id') or 0).exists()
        status = employee._zkteco_enrollment_by_device(self.sudo()) if employee else {}
        for device in self:
            device.employee_enrollment = status.get(device.sudo(), False)

    def _get_bio_algo_version(self, bio_type: int) -> int:
        """Retourne la version d'algo pour un bio_type donné en lisant MultiBioVersion.
        bio_type est utilisé comme index dans le tableau colon-séparé.
        Retourne 0 si inconnu (pas de contrainte de compatibilité)."""
        if not self.multi_bio_version:
            return 0
        parts = self.multi_bio_version.split(':')
        if bio_type >= len(parts):
            return 0
        try:
            # Le device renvoie la version comme "12.0" / "39.3" ; la version
            # majeure (avant le point) est l'identité d'algo qui doit matcher.
            return int(parts[bio_type].split('.')[0])
        except (ValueError, IndexError):
            return 0

    # ── upsert (called from NATS handler) ─────────────────────────

    @api.model
    def _upsert_device(self, serial_number: str, info: dict = None,
                       kind: str = None) -> 'ZktecoDevice':
        """Crée ou rafraîchit la fiche d'un appareil vu par le bridge.

        kind : 'ta' (événement de pointeuse) ou 'ac' (terminal de contrôle
        d'accès) quand l'événement le dit ; None = inchangé (ex. un pointage).
        Un appareil repassé d'un firmware à l'autre change de type ici."""
        Device = self.sudo()
        now = fields.Datetime.now()

        # Parse the substantive field values from the ADMS info map (everything
        # except last_seen, which is handled separately for the debounce).
        field_vals = {}
        if info:
            for adms_key, odoo_field in _INFO_MAP.items():
                raw = str(info.get(adms_key, '')).strip()
                if not raw:
                    continue
                if odoo_field in _INT_FIELDS:
                    try:
                        field_vals[odoo_field] = int(raw)
                    except ValueError:
                        pass
                else:
                    field_vals[odoo_field] = raw
        if kind:
            field_vals['device_kind'] = kind

        # Non-locking lookup first — the common case (a bare heartbeat on an
        # already-online device) must never take a row lock.
        self.env.cr.execute(
            'SELECT id, last_seen, state FROM zkteco_device WHERE serial_number = %s',
            (serial_number,)
        )
        row = self.env.cr.fetchone()

        if row:
            dev_id, cur_last_seen, cur_state = row
            device = Device.browse(dev_id)
            substantive = (
                cur_state == 'offline'
                or any(device[f] != v for f, v in field_vals.items())
            )
            if not substantive:
                # Pure heartbeat → debounce. A cheap, unlocked UPDATE (no ORM
                # write, no FOR UPDATE, no write_date churn) eliminates the
                # lock contention entirely; skip it outright if very recent.
                if cur_last_seen and (now - cur_last_seen).total_seconds() < LAST_SEEN_DEBOUNCE_SECONDS:
                    return device
                self.env.cr.execute(
                    'UPDATE zkteco_device SET last_seen = %s WHERE id = %s',
                    (now, dev_id),
                )
                device.invalidate_recordset(['last_seen'])
                # A — le device réapparaît après avoir été affiché hors ligne
                # (last_seen plus vieux que le seuil « en ligne ») → push live.
                if (not cur_last_seen
                        or (now - cur_last_seen).total_seconds() >= ONLINE_THRESHOLD_MINUTES * 60):
                    device._notify_status_change()
                return device

            # Substantive change (new info fields or offline→online): take the
            # row lock and write through the ORM as before.
            self.env.cr.execute(
                'SELECT id FROM zkteco_device WHERE serial_number = %s FOR UPDATE',
                (serial_number,)
            )
            vals = dict(field_vals, last_seen=now)
            back_online = cur_state == 'offline'
            if back_online:
                vals['state'] = 'approved'
            device.write(vals)
            if back_online:
                device._notify_status_change()  # A — offline→online : push live
                device._close_offline_alert()
            return device

        # New device — create under a savepoint, re-locking on a concurrent insert.
        vals = dict(field_vals, last_seen=now, first_seen=now)
        try:
            with self.env.cr.savepoint():
                device = Device.create({
                    'serial_number': serial_number,
                    'state': 'pending',
                    'users_awaited': True,
                    **vals,
                })
            _logger.info(f"[zkteco] new device: {serial_number} — awaiting approval")
        except IntegrityError:
            # Insertion concurrente du même numéro de série (deux workers) :
            # on reprend la fiche créée par l'autre, sous verrou.
            self.env.cr.execute(
                'SELECT id FROM zkteco_device WHERE serial_number = %s FOR UPDATE',
                (serial_number,)
            )
            row = self.env.cr.fetchone()
            if not row:
                raise
            device = Device.browse(row[0])
            device.write(vals)

        return device

    # ── présence annoncée par le bridge ───────────────────────────

    @api.model
    def _apply_presence(self, serial_number, online, at=None):
        """Présence décidée par le bridge (sujet zkteco.<ta|ac>.presence.<sn>) :
        il voit chaque contact à la seconde et annonce « hors ligne » après un
        silence (20 s pour l'accès, 60 s pour une pointeuse), « en ligne » dès le
        retour. L'état bascule ici aussitôt ; le cron hors ligne reste le filet
        de sécurité quand le bridge lui-même est arrêté.

        at : instant du contact annoncé (RFC 3339, UTC). Une annonce « hors
        ligne » plus ancienne qu'un contact déjà enregistré est ignorée."""
        device = self.sudo().search([('serial_number', '=', serial_number)], limit=1)
        if not device or device.state not in ('approved', 'offline'):
            return device  # inconnu, en attente ou rejeté : rien à basculer
        quand = fields.Datetime.now()
        if at:
            try:
                from datetime import datetime, timezone
                dt = datetime.fromisoformat(str(at).replace('Z', '+00:00'))
                quand = dt.astimezone(timezone.utc).replace(tzinfo=None) if dt.tzinfo else dt
            except (TypeError, ValueError):
                pass
        if online:
            vals = {}
            if device.state == 'offline':
                vals['state'] = 'approved'
            if not device.last_seen or quand > device.last_seen:
                vals['last_seen'] = quand
            if vals:
                device.write(vals)
            if vals.get('state'):
                device._notify_status_change()
                device._close_offline_alert()
        elif device.state == 'approved':
            # last_seen est noté au traitement (avec un anti-rebond) : on tolère
            # cet écart avant de conclure qu'un contact plus récent est arrivé.
            marge = timedelta(seconds=LAST_SEEN_DEBOUNCE_SECONDS + 15)
            if not device.last_seen or device.last_seen <= quand + marge:
                device.write({'state': 'offline'})
                _logger.info(f"[zkteco] offline (bridge): {serial_number}")
                device._notify_status_change()
        return device

    # ── offline cron ──────────────────────────────────────────────

    @api.model
    def _cron_cache_bridge_license(self):
        """Rafraîchit le cache de l'expiration de la licence biodoo (ICP
        'biodoo.license_expiration') depuis le bridge, pour que « Paramètres →
        À propos » affiche la vraie date sans dépendre de l'ouverture du dashboard.
        Le même statut dit si le bridge a redémarré (_rattraper_apres_redemarrage).
        Silencieux si NATS/bridge indisponible (garde la dernière valeur connue)."""
        from odoo.addons.core_nats.services.nats_service import get_service
        svc = get_service()
        if not svc or not svc.is_running:
            return
        status = svc.request_sync('zkteco.ta.bridge.status', b'', timeout=3.0)
        if isinstance(status, dict):
            self._traiter_alertes_bridge(status.get('alertes'))
            self._transmettre_annonce_ramadan(status.get('ramadan'))
        if not (isinstance(status, dict) and status.get('active') and status.get('expires_at')):
            return
        from datetime import datetime
        try:
            dt = datetime.fromisoformat(str(status['expires_at']).replace('Z', '+00:00'))
            self.env['ir.config_parameter'].sudo().set_param(
                'biodoo.license_expiration', dt.strftime('%Y-%m-%d %H:%M:%S'))
        except (ValueError, TypeError):
            pass
        self._rattraper_apres_redemarrage(status.get('started_at'))

    @api.model
    def _transmettre_annonce_ramadan(self, annonce):
        """Dates officielles du Ramadan, reçues du serveur de licences par le bridge. Le module
        des horaires de Ramadan, s'il est installé, les contrôle et met ses périodes à jour."""
        if not annonce or 'hr.dz.ramadan.announcement' not in self.env:
            return
        try:
            with self.env.cr.savepoint():
                self.env['hr.dz.ramadan.announcement'].sudo()._receive(annonce)
        except Exception:   # biodoo: except-ok la licence et le rattrapage priment ; journalisé, retenté dans 15 min
            _logger.exception("[zkteco] annonce du Ramadan non transmise")

    # ── alertes du bridge ─────────────────────────────────────────

    @api.model
    def _traiter_alertes_bridge(self, alertes):
        """Une activité par problème signalé par le bridge (disque plein, numéro
        de série utilisé à deux adresses…), close quand il ne le signale plus.

        Bridge antérieur (pas de liste) : rien, et rien n'est clos."""
        if not isinstance(alertes, list):
            return
        try:
            with self.env.cr.savepoint():
                self.sudo()._synchroniser_alertes_bridge(alertes)
        except Exception:   # biodoo: except-ok la licence et le rattrapage priment ; journalisé, retenté dans 15 min
            _logger.exception("[zkteco] alertes du bridge non traitées")

    @api.model
    def _synchroniser_alertes_bridge(self, alertes):
        ICP = self.env['ir.config_parameter']
        # Noter ce qui est déjà signalé : une activité marquée comme faite ne doit
        # pas revenir tant que le bridge répète le même problème.
        # Le bridge date chaque alerte : une date plus récente est un nouveau problème.
        connues = {cle: vu if isinstance(vu, dict) else {'id': vu}   # version précédente : le numéro seul
                   for cle, vu in json.loads(ICP.get_param(_ICP_ALERTES_BRIDGE) or '{}').items()}
        avant = {cle: dict(vu) for cle, vu in connues.items()}
        Activite = self.env['mail.activity']
        actuelles = {'%s|%s' % (a['code'], a.get('sn') or ''): a
                     for a in alertes if isinstance(a, dict) and a.get('code')}
        for cle, alerte in actuelles.items():
            vu, depuis, message = connues.get(cle), alerte.get('depuis') or '', alerte.get('message') or ''
            ouverte = Activite.browse(vu['id']).exists().filtered('active') if vu else Activite
            if ouverte:
                if message != vu.get('message'):
                    ouverte.note = self._note_alerte(alerte)
            elif not vu or depuis > vu.get('depuis', depuis):
                ouverte = self._signaler_alerte_bridge(alerte)
                if not ouverte:
                    continue
            connues[cle] = {'id': ouverte.id or vu['id'], 'depuis': depuis, 'message': message}
        for cle in set(connues) - set(actuelles):
            if cle.split('|')[0] in _ALERTES_EVENEMENT:
                continue
            Activite.browse(connues.pop(cle)['id']).exists().filtered('active').action_feedback(
                feedback=_("Le problème a cessé."))
        if connues != avant:
            ICP.set_param(_ICP_ALERTES_BRIDGE, json.dumps(connues))

    @api.model
    def _signaler_alerte_bridge(self, alerte):
        """Sur la pointeuse concernée ; à défaut (problème du serveur), sur la
        première pointeuse en service : il faut une fiche pour porter l'activité."""
        titres = {
            'disque_plein': _('Serveur de pointage : disque plein'),
            'disque_bas': _('Serveur de pointage : disque presque plein'),
            'bus_bloque': _('Serveur de pointage : transmission bloquée'),
            'mis_de_cote': _('Serveur de pointage : pointages à rejouer'),
            'lecture_arretee': _('Odoo ne lit plus les pointages'),
            'pointage_illisible': _('Pointages illisibles reçus de la pointeuse'),
            'adresse_double': _('Numéro de série utilisé à deux adresses'),
        }
        if alerte.get('sn'):
            device = self.search([('serial_number', '=', alerte['sn'])], limit=1)
        else:
            device = self.search([('state', 'in', ('approved', 'offline'))], order='id', limit=1)
        if not device:
            return self.env['mail.activity']
        _logger.warning("[zkteco] alerte du bridge %s (%s) : %s",
                        alerte['code'], alerte.get('sn') or 'serveur', alerte.get('message'))
        return device.activity_schedule(
            'mail.mail_activity_data_todo',
            summary=titres.get(alerte['code'], _('Alerte du serveur de pointage')),
            user_id=device._destinataire_alerte().id,
            note=self._note_alerte(alerte))

    @api.model
    def _note_alerte(self, alerte):
        return Markup('<p>%s</p>') % (alerte.get('message') or '')

    def _destinataire_alerte(self):
        """Un gestionnaire des pointeuses de la société, sinon l'administrateur."""
        self.ensure_one()
        groupe = self.env.ref('zkteco_connector.group_zkteco_manager', raise_if_not_found=False)
        users = groupe.all_user_ids.filtered(
            lambda u: not u.share and u.active and not u._is_superuser()
            and self.company_id in u.company_ids) if groupe else self.env['res.users']
        return users[:1] or self.env.ref('base.user_admin')

    # ── rattrapage après un redémarrage du bridge ─────────────────

    @api.model
    def _rattraper_apres_redemarrage(self, started_at):
        """Le bridge a redémarré depuis la dernière fois : redemander aux
        pointeuses leurs pointages récents.

        Un arrêt brutal (coupure de courant) peut lui faire perdre des pointages
        qu'il venait d'acquitter ; la pointeuse les a encore. L'heure de démarrage
        est lue dans son statut, toutes les 15 min : l'annonce bridge.online n'est
        pas conservée, Odoo la manque s'il démarre après le bridge.

        Une demande par démarrage. Au premier contact, on note seulement. Bridge
        antérieur (pas de started_at) : rien."""
        if not started_at:
            return
        ICP = self.env['ir.config_parameter'].sudo()
        connu = ICP.get_param(_ICP_DEMARRAGE_BRIDGE)
        if connu == started_at:
            return
        try:
            with self.env.cr.savepoint():
                # Noté AVANT l'envoi : si la tâche et l'annonce arrivent en même
                # temps, la seconde échoue ici et ne redemande rien.
                ICP.set_param(_ICP_DEMARRAGE_BRIDGE, started_at)
                ICP.flush_model()
                if connu:
                    self.sudo().search([
                        ('device_kind', '=', 'ta'), ('state', 'in', ('approved', 'offline')),
                    ])._redemander_pointages_recents()
        except Exception:   # biodoo: except-ok la réconciliation des créneaux prime ; journalisé, retenté dans 15 min
            _logger.exception("[zkteco] rattrapage après redémarrage du bridge impossible")

    def _redemander_pointages_recents(self):
        demandees = self.filtered(lambda d: d._rattrapage_possible())
        for d in demandees:
            d._send_command(d._cmd_query_attlog(RATTRAPAGE_JOURS), soft=True)
        _logger.info("[zkteco] bridge redémarré : %d jours de pointages redemandés à %d pointeuse(s)",
                     RATTRAPAGE_JOURS, len(demandees))
        if self - demandees:
            _logger.warning("[zkteco] rattrapage automatique écarté (fuseau absent ou modifié récemment) : %s",
                            ', '.join((self - demandees).mapped('serial_number')))

    def _rattrapage_possible(self):
        """Faux si le fuseau est absent ou vient de changer : les pointages relus
        seraient convertis autrement que la première fois, donc décalés, donc en
        double. Un jour de marge : le bridge peut apprendre le fuseau plus tard."""
        self.ensure_one()
        if not self.device_timezone:
            return False
        limite = fields.Datetime.now() - timedelta(days=RATTRAPAGE_JOURS + 1)
        return not self.env['zkteco.device.cmd.log'].sudo().search_count([
            ('device_id', '=', self.id), ('cmd', '=like', 'SET_TZ %'), ('create_date', '>=', limite)], limit=1)

    def _cron_mark_offline(self):
        threshold = fields.Datetime.now() - timedelta(minutes=OFFLINE_THRESHOLD_MINUTES)
        stale = self.sudo().search([
            ('state', '=', 'approved'),
            ('last_seen', '<', threshold),
        ])
        if stale:
            stale.write({'state': 'offline'})
            _logger.info(f"[zkteco] offline: {', '.join(stale.mapped('serial_number'))}")
            # A — push live : ces devices viennent de passer hors ligne → notifier
            # les vues ouvertes pour qu'elles rechargent (l'indicateur bascule sans
            # rechargement manuel).
            stale._notify_status_change()
        self._alert_long_offline()

    def _alert_long_offline(self):
        """Alerte PERSISTANTE (activité) quand une pointeuse est hors ligne depuis
        plus de OFFLINE_ALERT_MINUTES : un coup d'œil au tableau de bord ne
        suffit pas, quelqu'un doit la remettre en route. Une seule alerte par
        panne ; elle est close automatiquement au retour en ligne."""
        limit = fields.Datetime.now() - timedelta(minutes=OFFLINE_ALERT_MINUTES)
        summary = _('Pointeuse hors ligne')
        for device in self.sudo().search([('state', '=', 'offline'), ('last_seen', '<', limit)]):
            if device.activity_ids.filtered(lambda a: a.summary == summary):
                continue
            device.activity_schedule(
                'mail.mail_activity_data_todo', summary=summary, user_id=device._destinataire_alerte().id,
                note=_('%(name)s ne communique plus depuis le %(when)s. Les pointages '
                       'restent dans la pointeuse et arriveront à son retour ; vérifiez '
                       'l\'alimentation, le câble réseau et l\'adresse du serveur.',
                       name=device.display_name, when=fields.Datetime.to_string(device.last_seen)))

    def _close_offline_alert(self):
        summary = _('Pointeuse hors ligne')
        for device in self.sudo():
            device.activity_ids.filtered(lambda a: a.summary == summary).action_feedback(
                feedback=_('De nouveau en ligne.'))

    # ── indicateur en ligne / hors ligne — push live (A) ──────────

    def _notify_status_change(self):
        """Pousse une notif bus quand le statut en ligne/hors ligne d'un device
        change, pour que les vues kanban/liste ouvertes se rechargent en direct.
        Émis UNIQUEMENT sur transition (pas à chaque heartbeat) → trafic minimal."""
        if not self:
            return
        self.env['bus.bus']._sendone('zkteco_device_status', 'zkteco_device_status',
                                     {'ids': self.ids})
