# -*- coding: utf-8 -*-
import logging
import re
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# Effacer les pointages exige de les avoir relus dans Odoo : depuis moins d'une
# heure, et sur 30 jours (le rattrapage automatique de 3 jours ne suffit pas).
RELECTURE_VALABLE = timedelta(hours=1)
RELECTURE_JOURS = 30


class ZktecoWipeWizard(models.TransientModel):
    _name = 'zkteco.wipe.wizard'
    _description = 'Vider le device ZKTeco'

    device_id     = fields.Many2one('zkteco.device', required=True, readonly=True)
    device_serial = fields.Char(related='device_id.serial_number', readonly=True)
    device_name   = fields.Char(related='device_id.device_name',   readonly=True)
    device_ip     = fields.Char(related='device_id.ip_address',    readonly=True)

    confirmation  = fields.Char(string='Tapez le N° Série pour confirmer')

    is_confirmed  = fields.Boolean(compute='_compute_confirmed')

    @api.depends('confirmation', 'device_serial')
    def _compute_confirmed(self):
        for w in self:
            w.is_confirmed = bool(
                w.confirmation and w.confirmation.strip() == w.device_serial
            )

    # ── effacement des pointages (vue view_zkteco_clear_logs_wizard_form) ──

    pointages_device = fields.Integer(related='device_id.attlog_count', readonly=True)
    pointages_odoo = fields.Integer(compute='_compute_pointages')
    relecture_le = fields.Datetime(compute='_compute_pointages')

    @api.depends('device_id')
    def _compute_pointages(self):
        for w in self:
            w.pointages_odoo = w.device_id.raw_attlog_count
            w.relecture_le = w._derniere_relecture()

    def _derniere_relecture(self):
        """Heure de la dernière relecture complète réussie, si elle est encore
        valable. Un code de retour positif est un succès : certains firmwares
        rendent le nombre d'enregistrements."""
        self.ensure_one()
        now = fields.Datetime.now()
        relectures = self.env['zkteco.device.cmd.log'].sudo().search([
            ('device_id', '=', self.device_id.id), ('cmd', '=like', 'QUERY_ATTLOG START=%'),
            ('state', 'in', ('ok', 'error')), ('return_code', '>=', 0),
            ('result_at', '>=', now - RELECTURE_VALABLE)], order='result_at desc')
        # Un jour de marge : la plage est exprimée à l'heure de la pointeuse.
        debut_max = (now - timedelta(days=RELECTURE_JOURS - 1)).strftime('%Y-%m-%d')
        for r in relectures:
            debut = re.match(r'QUERY_ATTLOG START=(\d{4}-\d{2}-\d{2})', r.cmd)
            if debut and debut.group(1) <= debut_max:
                return r.result_at
        return False

    def action_relire_pointages(self):
        self.ensure_one()
        return self.device_id.action_query_attlog()

    def action_effacer_pointages(self):
        self.ensure_one()
        device = self.device_id
        if (self.confirmation or '').strip() != device.serial_number:
            raise UserError(_("Le N° Série saisi ne correspond pas."))
        if device.state != 'approved':
            raise UserError(_("La pointeuse n'est pas en ligne : l'ordre partirait plus tard et effacerait "
                              "des pointages qu'Odoo n'a pas encore reçus."))
        if not self._derniere_relecture():
            raise UserError(_("Relisez d'abord les pointages : c'est ce qui garantit qu'Odoo les a tous. "
                              "Attendez que la commande soit « OK », puis effacez dans l'heure."))
        device._send_command('CLEAR LOG')
        _logger.warning("[zkteco] effacement des pointages de %s demandé par %s",
                        device.serial_number, self.env.user.login)
        return device._notif(_('Effacement demandé'),
                             _('%s va effacer ses pointages. Odoo garde les siens.', device.display_name), 'warning')

    # ── vidage complet ────────────────────────────────────────────

    def action_wipe(self):
        self.ensure_one()
        if (self.confirmation or '').strip() != self.device_serial:
            raise UserError("Le N° Série saisi ne correspond pas.")

        device = self.device_id
        device._send_command('WIPE_USERS')
        _logger.info(f"[zkteco] wipe requested on {device.serial_number}")

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': 'Vidage lancé',
                'message': f'Suppression de tous les utilisateurs de {device.display_name or device.serial_number}.',
                'type': 'warning',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            },
        }