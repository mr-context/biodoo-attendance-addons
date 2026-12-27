from odoo import _, api, fields, models


class ResourceCalendar(models.Model):
    _inherit = 'resource.calendar'

    dz_ramadan_notice = fields.Char(
        string='Ramadan', compute='_compute_dz_ramadan_notice', compute_sudo=True,
        help="Période de Ramadan en cours ou à venir pour ce planning.")

    @api.depends_context('allowed_company_ids', 'tz')
    def _compute_dz_ramadan_notice(self):
        """« En cours : Ramadan 2027, du 08/02/2027 au 09/03/2027, 09:00 – 16:00 »."""
        today = fields.Date.context_today(self)
        periods = self.env['hr.dz.ramadan.period'].search([
            ('calendar_ids', 'in', self._origin.ids), ('company_id', 'in', self.env.companies.ids),
            ('date_to', '>=', today)], order='date_from')
        phases = dict(periods._fields['phase'].selection)
        for calendar in self:
            calendar.dz_ramadan_notice = ' ; '.join(_(
                "%(phase)s : %(name)s, du %(start)s au %(stop)s, %(hours)s",
                phase=_('À vérifier') if period.state == 'to_check' else phases[period.phase], name=period.name,
                start=period.date_from.strftime('%d/%m/%Y'), stop=period.date_to.strftime('%d/%m/%Y'),
                hours=period.hours_label,
            ) for period in periods if calendar._origin in period.calendar_ids) or False
