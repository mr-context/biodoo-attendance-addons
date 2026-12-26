# -*- coding: utf-8 -*-
import base64
import binascii
import logging

from psycopg2 import IntegrityError

from odoo import models, fields, api

_logger = logging.getLogger(__name__)

_FINGER_NAMES = {
    # Left hand (FID 0-4): 0=auriculaire → 4=pouce (spec officielle ZKTeco v5.4)
    0: 'Auriculaire G', 1: 'Annulaire G', 2: 'Majeur G',
    3: 'Index G',       4: 'Pouce G',
    # Right hand (FID 5-9): 5=pouce → 9=auriculaire
    5: 'Pouce D',       6: 'Index D',    7: 'Majeur D',
    8: 'Annulaire D',   9: 'Auriculaire D',
}


class ZktecoDeviceBiodata(models.Model):
    _name = 'zkteco.device.biodata'
    _description = 'ZKTeco Template biométrique'
    _order = 'bio_type, finger_id'

    company_id = fields.Many2one(related='device_user_id.company_id', store=True, index=True, string='Société')
    device_user_id = fields.Many2one('zkteco.device.user', string='Utilisateur de la pointeuse', required=True,
                                     ondelete='cascade', index=True)
    employee_id    = fields.Many2one('hr.employee',
                                     related='device_user_id.employee_id', store=True)

    bio_type     = fields.Selection([
        ('1', 'Empreinte'), ('2', 'Visage NIR'), ('8', 'Paume'), ('9', 'Visage VL'),
    ], string='Type')
    finger_id    = fields.Integer(string='Index doigt', default=0)
    finger_label = fields.Char(compute='_compute_finger_label', store=True, string='Doigt')
    valid        = fields.Boolean()
    format_code  = fields.Integer(string='Format')
    major_ver    = fields.Integer(string='Version algo majeure', default=0)
    minor_ver    = fields.Integer(string='Version algo mineure', default=0)
    template     = fields.Binary(string='Template ZK', attachment=True)

    _unique_user_type_finger = models.Constraint(
        'UNIQUE(device_user_id, bio_type, finger_id)',
        'Template unique par user / type / doigt')

    @api.depends('bio_type', 'finger_id')
    def _compute_finger_label(self):
        for r in self:
            if r.bio_type == '1':
                r.finger_label = _FINGER_NAMES.get(r.finger_id, f'Doigt {r.finger_id}')
            elif r.bio_type == '8':
                r.finger_label = {0: 'Paume gauche', 1: 'Paume droite'}.get(
                    r.finger_id, 'Paume')
            else:
                r.finger_label = 'Visage'

    def _zkteco_copy_command(self, pin, device):
        """La commande qui copie ce gabarit sur `device`, ou None si son lecteur ne le
        comprendrait pas (autre version d'algorithme, ou version inconnue)."""
        self.ensure_one()
        bio_type = int(self.bio_type)
        # Certains devices uploadent le template sans MajorVer (=0). On retombe alors sur
        # l'algo déclaré par le device SOURCE pour ce type biométrique (ex. empreinte
        # FaceDepot = 10.0 même si le BIODATA remontait MajorVer=0).
        algo = self.major_ver or self.device_user_id.device_id._get_bio_algo_version(bio_type)
        if algo <= 0 or algo != device._get_bio_algo_version(bio_type):
            return None
        template = self.template
        template = template.decode() if isinstance(template, bytes) else (template or '')
        if not template:
            return None
        return (f'SYNC_BIODATA PIN={pin} TYPE={bio_type} NO={self.finger_id} INDEX=0 VALID=1 '
                f'MAJOR={algo} MINOR={self.minor_ver} FMT={self.format_code} TMP={template}')

    def action_delete_from_device(self):
        """Supprime le template du device (via commande sémantique bridge) puis le record Odoo."""
        for r in self:
            device = r.device_user_id.device_id
            pin    = r.device_user_id.pin
            if r.bio_type == '1':
                device._send_command(f'DELETE_FP PIN={pin} FID={r.finger_id}')
            else:
                # Visage stocké en BIODATA (Type=2 NIR, Type=9 visible) sur firmware moderne
                device._send_command(f'DELETE_BIODATA PIN={pin} TYPE={r.bio_type} NO={r.finger_id}')
            _logger.info(
                f"[zkteco] delete biodata: PIN={pin} type={r.bio_type} "
                f"finger={r.finger_id} sur {device.serial_number}"
            )
        self.unlink()

    @api.model
    def _upsert(self, serial_number: str, pin: str, bio_type: int,
                finger_id: int, template_b64, valid: bool, fmt: int,
                major_ver: int = 0, minor_ver: int = 0):
        DeviceUser = self.env['zkteco.device.user'].sudo()
        device_user = DeviceUser.search([
            ('device_id.serial_number', '=', serial_number),
            ('pin', '=', pin),
        ], limit=1)
        if not device_user:
            DeviceUser._upsert(serial_number, pin, '', 0, '')
            device_user = DeviceUser.search([
                ('device_id.serial_number', '=', serial_number),
                ('pin', '=', pin),
            ], limit=1)
        if not device_user:
            return

        # Normalise le template en bytes puis re-encode en base64 pour Binary
        raw = b''
        if template_b64:
            if isinstance(template_b64, (bytes, bytearray)):
                raw = bytes(template_b64)
            else:
                try:
                    raw = base64.b64decode(template_b64)
                except (binascii.Error, ValueError):
                    # Certains firmwares envoient le gabarit en clair.
                    raw = str(template_b64).encode()

        vals = {
            'valid':       valid,
            'format_code': fmt,
            'major_ver':   major_ver,
            'minor_ver':   minor_ver,
            'template':    base64.b64encode(raw).decode() if raw else False,
        }

        domain = [
            ('device_user_id', '=', device_user.id),
            ('bio_type',       '=', str(bio_type)),
            ('finger_id',      '=', finger_id),
        ]
        existing = self.sudo().search(domain, limit=1)

        if existing:
            existing.write(vals)
            return

        # Idempotence sous concurrence : le même template peut arriver deux fois
        # quasi simultanément (upload spontané + réponse à QUERY_BIODATA, ou
        # resync). Le search-then-create se courait alors une UniqueViolation
        # (contrainte device_user/bio_type/finger_id) qui remontait → NAK →
        # redelivery bruyante. On isole le create dans un savepoint : en cas de
        # collision, on retombe proprement sur un write (l'autre livraison a
        # committé la ligne entre-temps).
        try:
            with self.env.cr.savepoint():
                self.sudo().create({
                    'device_user_id': device_user.id,
                    'bio_type':       str(bio_type),
                    'finger_id':      finger_id,
                    **vals,
                })
            _logger.info(
                f"[zkteco] biodata stocké: PIN={pin} type={bio_type} "
                f"finger={finger_id} sur {serial_number}"
            )
        except IntegrityError:
            other = self.sudo().search(domain, limit=1)
            if other:
                other.write(vals)
                _logger.info(
                    "[zkteco] biodata: course résolue en write (PIN=%s type=%s finger=%s sur %s)",
                    pin, bio_type, finger_id, serial_number)
            else:
                raise


class ZktecoDeviceBiophoto(models.Model):
    _name = 'zkteco.device.biophoto'
    _description = 'ZKTeco Photo visage (enrôlement)'

    company_id = fields.Many2one(related='device_user_id.company_id', store=True, index=True, string='Société')
    device_user_id = fields.Many2one('zkteco.device.user', string='Utilisateur de la pointeuse', required=True,
                                     ondelete='cascade', index=True)
    employee_id    = fields.Many2one('hr.employee',
                                     related='device_user_id.employee_id', store=True)
    photo       = fields.Binary(string='Photo JPEG', attachment=True)
    filename    = fields.Char()
    captured_at = fields.Datetime(default=fields.Datetime.now)

    @api.model
    def _upsert(self, serial_number: str, pin: str, filename: str, content_b64: str):
        DeviceUser = self.env['zkteco.device.user'].sudo()
        device_user = DeviceUser.search([
            ('device_id.serial_number', '=', serial_number),
            ('pin', '=', pin),
        ], limit=1)
        if not device_user:
            DeviceUser._upsert(serial_number, pin, '', 0, '')
            device_user = DeviceUser.search([
                ('device_id.serial_number', '=', serial_number),
                ('pin', '=', pin),
            ], limit=1)
        if not device_user:
            return

        try:
            photo_bytes = base64.b64decode(content_b64) if content_b64 else b''
        except (binascii.Error, ValueError):
            _logger.warning("Photo biométrique illisible (PIN %s, %s) : ignorée", pin, serial_number)
            photo_bytes = b''

        if not photo_bytes:
            return

        photo_b64 = base64.b64encode(photo_bytes).decode()

        existing = self.sudo().search([
            ('device_user_id', '=', device_user.id),
            ('filename',       '=', filename),
        ], limit=1)

        if existing:
            existing.write({'photo': photo_b64})
        else:
            self.sudo().create({
                'device_user_id': device_user.id,
                'filename':       filename,
                'photo':          photo_b64,
            })
            _logger.info(f"[zkteco] biophoto stockée: PIN={pin} {filename} sur {serial_number}")