from odoo import api, models


class ResourceCalendarLeaves(models.Model):
    """Un férié saisi sans « type de prestation » est un jour férié ordinaire. Avant, le
    moteur l'ignorait et tout le monde était absent ce jour-là."""
    _inherit = 'resource.calendar.leaves'

    def _dz_can_set_type(self):
        """Champ réservé aux RH. Sans ce droit il reste vide, et le moteur s'en passe."""
        return self._has_field_access(self._fields['work_entry_type_id'], 'write')

    @api.model
    def default_get(self, fields):
        """À l'écran des jours fériés, le type est déjà proposé."""
        res = super().default_get(fields)
        if ({'work_entry_type_id', 'resource_id'} <= set(fields) and self._dz_can_set_type()
                and not res.get('work_entry_type_id') and not res.get('resource_id')):
            res['work_entry_type_id'] = self.env['hr.dz.work.entry.engine']._holiday_type().id
        return res

    @api.onchange('resource_id')
    def _onchange_dz_resource_id(self):
        """Indisponibilité d'une personne : le type proposé pour un férié est retiré."""
        if self.resource_id and self.work_entry_type_id == self.env['hr.dz.work.entry.engine']._holiday_type():
            self.work_entry_type_id = False

    @api.model_create_multi
    def create(self, vals_list):
        if self._dz_can_set_type():
            ordinary = self.env['hr.dz.work.entry.engine']._holiday_type().id
            vals_list = [vals if vals.get('work_entry_type_id') else dict(vals, work_entry_type_id=(
                not vals.get('resource_id') and vals.get('time_type', 'leave') == 'leave' and ordinary))
                for vals in vals_list]
        return super().create(vals_list)
