# -*- coding: utf-8 -*-
import logging
from odoo import models, fields, api
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# NB : l'enrôlement visage ne passe PLUS par ce wizard. Il se fait via le
# bouton caméra (zkteco.enroll.face.wizard) qui capture une photo et l'upload.
ENROLL_TYPES = [
    ('sync',   'Sync données (nom, PIN, carte)'),
    ('fp',     'Empreinte digitale'),
    ('card',   'Carte / Badge'),
    ('remove', 'Supprimer de la pointeuse'),
]

FINGER_LABELS = [
    # Left hand (FID 0-4): 0=auriculaire → 4=pouce (spec officielle ZKTeco v5.4)
    (0,  'Auriculaire gauche'),
    (1,  'Annulaire gauche'),
    (2,  'Majeur gauche'),
    (3,  'Index gauche'),
    (4,  'Pouce gauche'),
    # Right hand (FID 5-9): 5=pouce → 9=auriculaire
    (5,  'Pouce droit'),
    (6,  'Index droit'),
    (7,  'Majeur droit'),
    (8,  'Annulaire droit'),
    (9,  'Auriculaire droit'),
]
DEFAULT_FINGER = '6'    # index droit


class ZktecoEnrollWizard(models.TransientModel):
    _name = 'zkteco.enroll.wizard'
    _description = 'Enrôlement sur une pointeuse'

    employee_id = fields.Many2one(
        'hr.employee', string='Employé', required=True, readonly=True,
    )
    enroll_type = fields.Selection(
        ENROLL_TYPES,
        string='Type d\'enrôlement',
        required=True,
        default='sync',
    )
    finger_index = fields.Selection(
        [(str(i), lbl) for i, lbl in FINGER_LABELS],
        string='Doigt',
        default=DEFAULT_FINGER,
    )
    card_number = fields.Char(string='N° de carte / Badge')
    overwrite = fields.Boolean(
        string='Écraser si existant',
        default=True,
    )

    # Empreinte : une seule pointeuse, celle où l'employé pose le doigt. Odoo copie
    # ensuite l'empreinte vers les autres pointeuses autorisées (D11).
    device_id = fields.Many2one(
        'zkteco.device', string='Pointeuse', compute='_compute_device_id', store=True, readonly=False,
        domain=[('state', 'in', ('approved', 'offline')), ('device_kind', '=', 'ta')],
        help="Celle devant laquelle se trouve l'employé.")
    copy_names = fields.Char(compute='_compute_copy_names')
    finger_names = fields.Char(compute='_compute_copy_names')

    all_devices = fields.Boolean(string='Toutes les pointeuses approuvées', default=True)
    device_ids = fields.Many2many(
        'zkteco.device',
        string='Pointeuses',
        domain=[('state', 'in', ('approved', 'offline')), ('device_kind', '=', 'ta')],
    )

    # Display
    employee_name = fields.Char(related='employee_id.name', readonly=True)
    employee_pin  = fields.Char(related='employee_id.zkteco_pin', readonly=True)

    @api.depends('employee_id')
    def _compute_device_id(self):
        """Remplie d'avance s'il n'y a pas de choix : une seule autorisée, ou une seule approuvée."""
        for wizard in self:
            devices = self.env['zkteco.device'].search(wizard._fields['device_id'].domain)
            authorized = devices & wizard.employee_id.zkteco_authorized_device_ids
            wizard.device_id = next((d for d in (authorized, devices) if len(d) == 1), False)

    @api.depends('employee_id', 'device_id')
    def _compute_copy_names(self):
        for wizard in self:
            copied = refinger = self.env['zkteco.device']
            if wizard.device_id and wizard.employee_id:
                copied, refinger = wizard.employee_id._zkteco_copy_targets(wizard.device_id._origin)
            wizard.copy_names = ', '.join(copied.mapped('display_name'))
            wizard.finger_names = ', '.join(refinger.mapped('display_name'))

    @api.onchange('all_devices')
    def _onchange_all_devices(self):
        if self.all_devices:
            self.device_ids = self.env['zkteco.device'].search(
                [('state', 'in', ('approved', 'offline')), ('device_kind', '=', 'ta')]
            )

    def action_confirm(self):
        self.ensure_one()

        if not self.employee_id.zkteco_pin:
            raise UserError(
                f"L'employé {self.employee_id.name} n'a pas de ZKTeco PIN.\n"
                "Renseignez-le dans l'onglet ZKTeco de la fiche employé avant l'enrôlement."
            )

        if self.enroll_type == 'fp':
            devices = self.device_id
            if not devices:
                raise UserError("Choisissez la pointeuse sur laquelle l'employé va poser le doigt.")
        elif self.all_devices:
            devices = self.env['zkteco.device'].search(
                [('state', 'in', ('approved', 'offline')), ('device_kind', '=', 'ta')])
        else:
            devices = self.device_ids
        if not devices:
            raise UserError(
                "Aucune pointeuse approuvée sélectionnée.\n"
                "Approuvez d'abord une pointeuse dans le menu Pointeuses > Pointeuses à approuver."
            )

        from odoo.addons.core_nats.services.nats_service import get_service
        svc = get_service()
        if not svc:
            raise UserError(
                "Le service NATS n'est pas démarré. "
                "Démarrez-le d'abord depuis le menu ZKTeco."
            )

        if self.enroll_type == 'remove':
            # « Toutes les pointeuses » : là où ce numéro est celui d'un autre, il n'y a rien à effacer.
            devices = devices.filtered(self.employee_id._zkteco_number_mine) or devices[:1]
        for device in devices:
            self.employee_id._zkteco_check_number(device)

        pin  = str(self.employee_id.zkteco_pin).strip()
        count = 0
        for device in devices:
            for cmd in self._build_commands(pin, device):
                device._send_command(cmd)
                _logger.info(f"[zkteco] enroll {self.enroll_type} {self.employee_id.name} → {device.serial_number}: {cmd[:60]}")
            # Top-down : on connaît l'employé → mirror sas lié immédiatement
            # (sauf suppression, où on retire l'user du device).
            if self.enroll_type != 'remove':
                self.env['zkteco.device.user'].sudo()._upsert(
                    device.serial_number, pin, self.employee_id.name,
                    int(self.employee_id.zkteco_privilege or 0),
                    (self.card_number or '').strip() or None, employee=self.employee_id)
            count += 1
        # Enrôler sur une pointeuse, c'est l'autoriser ; l'en supprimer, la retirer.
        self.employee_id._zkteco_set_authorized(devices, authorized=self.enroll_type != 'remove')

        # Empreinte : on ouvre le moniteur live qui scanne et attend le retour
        # du template (poussé par zkteco.ta.handler sur le bus).
        if self.enroll_type == 'fp':
            fid = int(self.finger_index or DEFAULT_FINGER)
            self.env['zkteco.device.user'].sudo().search([
                ('device_id', '=', devices.id), ('pin', '=', pin)]).finger_requested = fid
            return {
                'type': 'ir.actions.client',
                'tag': 'zkteco_enroll_monitor',
                'params': {
                    'pin':          pin,
                    'fid':          fid,
                    'bioType':      1,
                    'fingerLabel':  dict(FINGER_LABELS).get(fid, ''),
                    'employeeName': self.employee_id.name,
                    'serialNumber': devices.serial_number,
                    'deviceNames':  devices.mapped('display_name'),
                },
            }

        label = dict(ENROLL_TYPES).get(self.enroll_type, self.enroll_type)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': f'{label} lancé',
                'message': f'{self.employee_id.name} → {count} pointeuse(s)',
                'type': 'success' if self.enroll_type != 'remove' else 'warning',
                'sticky': False,
            },
        }

    def _build_commands(self, pin: str, device) -> list[str]:
        emp  = self.employee_id
        t    = self.enroll_type
        over = '1' if self.overwrite else '0'

        if t == 'sync':
            return [device._build_enroll_user_cmd(emp)]

        if t == 'fp':
            idx = self.finger_index or DEFAULT_FINGER
            return [
                device._build_enroll_user_cmd(emp),
                f'ENROLL_FP PIN={pin} FID={idx} RETRY=3 OVERWRITE={over}',
            ]

        if t == 'card':
            card = (self.card_number or '').strip()
            if not card:
                return [
                    device._build_enroll_user_cmd(emp),
                    f'ENROLL_MF PIN={pin} RETRY=3',
                ]
            return [device._build_enroll_user_cmd(emp, card=card)]

        if t == 'remove':
            return [f'DELETE_USER PIN={known}' for known in emp._zkteco_pins_on(device)]

        return []
