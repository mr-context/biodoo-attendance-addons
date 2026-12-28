from odoo import api, fields, models


class ResourceCalendarLeaves(models.Model):
    """Jours fériés de l'Aïd posés par l'annonce officielle."""
    _inherit = 'resource.calendar.leaves'

    dz_ramadan_announcement_id = fields.Many2one(
        'hr.dz.ramadan.announcement', string='Annonce', ondelete='set null', index='btree_not_null', copy=False,
        help="Férié posé par l'annonce : il suit une correction. Modifié par les RH, il ne la suit plus.")

    def _dz_close_solved(self):
        holidays = self.filtered(lambda leave: not leave.resource_id)
        if holidays:
            self.env['hr.dz.ramadan.announcement']._close_solved(holidays.company_id)

    @api.model_create_multi
    def create(self, vals_list):
        leaves = super().create(vals_list)
        leaves._dz_close_solved()
        return leaves

    def write(self, vals):
        if not {'date_from', 'date_to', 'calendar_id', 'company_id'} & set(vals):
            return super().write(vals)
        if not self.env.context.get('dz_announcement'):
            vals = dict(vals, dz_ramadan_announcement_id=False)
        result = super().write(vals)
        self._dz_close_solved()
        return result
