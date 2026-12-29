# -*- coding: utf-8 -*-
"""Une personne change de numéro sur une pointeuse.

La pointeuse ne sait pas renommer un numéro : il faut créer le nouveau, y copier les
empreintes et le visage, puis effacer l'ancien. Effacer avant d'être sûr de la copie ferait
perdre les empreintes : l'ancien numéro reste donc jusqu'à ce que la pointeuse ait renvoyé
chacune sous le nouveau, d'une façon qui prouve qu'elle la reconnaît (_zkteco_proves). Si elle
ne le fait pas, il reste, et l'écran le dit."""
import logging
from datetime import timedelta

from odoo import api, fields, models
from odoo.tools.misc import groupby

from .hr_employee import COPY_CONFIRM_DELAY
from .zkteco_device_user import FACE_TYPES

_logger = logging.getLogger(__name__)

# Odoo lit chaque sujet du bus à part : le « OK » d'une pointeuse peut passer avant les
# empreintes qu'elle a envoyées. Rien n'est effacé pendant ce délai.
DATA_LATE = timedelta(minutes=1)


class ZktecoDeviceOldPin(models.Model):
    _name = 'zkteco.device.old.pin'
    _description = 'Ancien numéro sur une pointeuse'
    _order = 'until desc'
    _rec_name = 'pin'

    # La pointeuse garde ses pointages sous l'ancien numéro. Relus plus tard, ils doivent aller
    # à la personne qui l'avait ce jour-là, même si un autre le porte depuis. Sans employé : une
    # personne que le RH n'avait pas rattachée ; ses pointages ne sont à aucun autre.
    device_id = fields.Many2one('zkteco.device', string='Pointeuse', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='device_id.company_id', store=True, index=True, string='Société')
    pin = fields.Char(string='Ancien numéro', required=True, index=True)
    employee_id = fields.Many2one('hr.employee', string='Employé', ondelete='set null', index=True)
    until = fields.Datetime(string="Jusqu'au", required=True, default=fields.Datetime.now)


class ZktecoDeviceUser(models.Model):
    _inherit = 'zkteco.device.user'

    renumbered_to_id = fields.Many2one(
        'zkteco.device.user', string='Nouveau numéro', readonly=True, copy=False, index=True, ondelete='set null',
        help="La même personne, sur la même pointeuse, sous son numéro d'Odoo.")
    # Dernière ligne du journal des ordres avant ce changement : les réponses à un essai
    # précédent ne comptent pas.
    renumber_since = fields.Integer(readonly=True, copy=False)
    renumber_dropped = fields.Boolean(string="Effacement de l'ancien numéro demandé", readonly=True, copy=False)
    renumber_note = fields.Char(string='Changement de numéro', compute='_compute_renumber_note', compute_sudo=True)

    # ── demander le changement ───────────────────────────────────────

    def _zkteco_change_number(self):
        """Donne à ces personnes, sur leur pointeuse, le numéro qu'elles ont dans Odoo."""
        Log = self.env['zkteco.device.cmd.log'].sudo()
        for (employee, device), users in groupby(self.sudo(), lambda user: (user.employee_id, user.device_id)):
            since = Log.search([], order='id desc', limit=1).id
            employee._sync_to_device(device, soft=True)     # nouveau numéro, puis ses gabarits
            new = self.sudo().search([('device_id', '=', device.id), ('pin', '=', employee.zkteco_pin)], limit=1)
            for user in users:
                user.write({'renumbered_to_id': new.id, 'renumber_since': since, 'renumber_dropped': False})
                # Ce qu'elle a vraiment sous l'ancien numéro : un doigt posé sur l'appareil
                # peut manquer à Odoo.
                device._send_command(f'QUERY_BIODATA PIN={user.pin}', soft=True)
                _logger.info('[zkteco] %s : numéro %s → %s (%s)', device.serial_number, user.pin, new.pin,
                             employee.name)

    def action_retry_number(self):
        """« Recopier » : redemande tout, l'ancien numéro reste en attendant."""
        self._zkteco_renumbering()._zkteco_change_number()
        return self._notif('Copie redemandée', "L'ancien numéro sera effacé quand la pointeuse aura confirmé.")

    def action_drop_old_number(self):
        """Effacer l'ancien numéro sans la confirmation de la pointeuse : au choix du RH."""
        self._zkteco_renumbering()._zkteco_drop_old_number(soft=False)
        return self._notif('Effacement demandé', "La pointeuse va effacer l'ancien numéro.", 'warning')

    def _zkteco_renumbering(self):
        """Ceux dont l'ancien numéro est encore sur la pointeuse."""
        return self.filtered(lambda user: user.renumbered_to_id and user.state != 'deleted')

    def _zkteco_drop_old_number(self, soft=True):
        for user in self:
            user.device_id._send_command(f'DELETE_USER PIN={user.pin}', soft=soft)
            user.sudo().renumber_dropped = True

    # ── suivre les réponses de la pointeuse ──────────────────────────

    def _zkteco_template_received(self, biodata):
        """La pointeuse vient de donner un gabarit qu'Odoo n'avait pas sous l'ancien numéro :
        il passe aussi sous le nouveau."""
        for user in self._zkteco_renumbering():
            command = biodata._zkteco_copy_command(user.renumbered_to_id.pin, user.device_id)
            if biodata.valid and command:
                user.device_id._send_command(command, soft=True)
                user.device_id._send_command(f'QUERY_BIODATA PIN={user.renumbered_to_id.pin}', soft=True)

    def _zkteco_follow_number(self):
        """Une réponse vient d'arriver pour ces fiches, ancien ou nouveau numéro : efface
        l'ancien si tout est passé."""
        users = self.sudo()
        users |= users.search([('renumbered_to_id', 'in', users.ids)])
        for user in users._zkteco_renumbering().filtered(lambda user: not user.renumber_dropped):
            if user._zkteco_number_progress()[0]:
                user._zkteco_drop_old_number()

    @api.model
    def _zkteco_follow_all_numbers(self):
        """Filet : deux réponses traitées au même instant ne se voient pas."""
        self.search([('renumbered_to_id', '!=', False), ('state', '!=', 'deleted'),
                     ('renumber_dropped', '=', False)])._zkteco_follow_number()

    # ── relire une personne ──────────────────────────────────────────

    def _zkteco_current_order(self):
        return self.env['zkteco.device.cmd.log'].sudo().search([], order='id desc', limit=1).id

    def _zkteco_heard_since(self, order):
        """La pointeuse a-t-elle donné une empreinte ou un visage de cette personne depuis cet
        ordre ? Son « OK » ne le dit pas : elle le répond aussi quand elle n'a rien envoyé."""
        self.ensure_one()
        given = [*self.biodata_ids.filtered('on_device'), *self.biophoto_ids]
        return bool(order) and any(record.heard_order >= order.id for record in given)

    def _zkteco_last_order(self, command, exact=True):
        """Le dernier ordre de ce changement, et la réponse de la pointeuse."""
        return self.env['zkteco.device.cmd.log'].sudo().search([
            ('device_id', '=', self.device_id.id), ('id', '>', self.renumber_since),
            ('cmd', '=' if exact else '=like', command if exact else command + ' %')], order='id desc', limit=1)

    def _zkteco_number_progress(self):
        """(peut-on effacer l'ancien numéro, où en est-on)."""
        self.ensure_one()
        new = self.renumbered_to_id

        def answered(log):
            """Un code positif est un succès : certains firmwares rendent un nombre."""
            return log.state in ('ok', 'error') and log.return_code >= 0

        if self.renumber_dropped:
            drop = self._zkteco_last_order(f'DELETE_USER PIN={self.pin}')
            if drop.state == 'expired' or (drop.state == 'error' and not answered(drop)):
                return False, "La pointeuse n'a pas effacé l'ancien numéro : cliquez « Recopier »."
            return False, f"Copié sous le {new.pin}. L'ancien numéro est en cours d'effacement."

        read = self._zkteco_last_order(f'QUERY_BIODATA PIN={self.pin}')
        asked = self._zkteco_last_order(f'QUERY_BIODATA PIN={new.pin}')
        # Sait-on tout ce qu'elle a sous l'ancien numéro ?
        known = answered(read) and (
            self._zkteco_heard_since(read) or read.result_at < fields.Datetime.now() - DATA_LATE)
        templates = self.biodata_ids.filtered('valid')
        kept = new.biodata_ids.filtered(lambda biodata: biodata.valid and biodata.on_device)
        left = templates.filtered(lambda old: not any(biodata._zkteco_proves(old) for biodata in kept))
        if templates:
            missing = ', '.join(sorted(set(left.mapped('finger_label'))))
        elif self.biophoto_ids:
            missing = '' if new.biophoto_ids or any(b.bio_type in FACE_TYPES for b in kept) else 'Visage'
        elif self.card:
            enrolled = self._zkteco_last_order(f'ENROLL_USER PIN={new.pin}', exact=False)
            missing = '' if answered(enrolled) else 'Badge'
        elif known:
            return False, ("Ni empreinte, ni visage, ni badge à copier : cette personne pointe peut-être avec un code. "
                           f"Donnez-lui son code sous le {new.pin}, puis effacez l'ancien numéro.")
        else:
            missing = ''
        if known and not missing and (templates or self.biophoto_ids or self.card):
            return True, ''

        orders = read | asked
        refused = any(self._zkteco_last_order(biodata._zkteco_order(new.pin), exact=False).state == 'error'
                      for biodata in left)
        failed = any(log.state == 'expired' or (log.state == 'error' and not answered(log)) for log in orders)
        late = all(log.result_at and log.result_at < fields.Datetime.now() - COPY_CONFIRM_DELAY for log in orders)
        if refused or failed or late:
            what = (f"Pas {'passé' if refused else 'confirmé'} sous le {new.pin} : {missing}." if missing
                    else 'La pointeuse ne répond pas.')
            return False, f"{what} L'ancien numéro marche toujours. Cliquez « Recopier », ou faites reposer le doigt."
        return False, f'Copie en cours vers le {new.pin}.'

    @api.depends('state', 'renumbered_to_id', 'renumber_dropped', 'biodata_ids.valid',
                 'renumbered_to_id.biodata_ids.valid', 'renumbered_to_id.biodata_ids.on_device')
    def _compute_renumber_note(self):
        pending = self._zkteco_renumbering()
        (self - pending).renumber_note = False
        for user in pending:
            user.renumber_note = user._zkteco_number_progress()[1] or f'Copié sous le {user.renumbered_to_id.pin}.'
