from datetime import timedelta

from odoo import api, models


class HrLeave(models.Model):
    _inherit = 'hr.leave'

    def _to_utc(self, date, hour, resource):
        """Congé d'une nuit : 30 = 6 h le lendemain."""
        days, hour = divmod(float(hour), 24) if hour > 24 else (0, hour)
        return super()._to_utc(date + timedelta(days=days), hour, resource)

    @api.depends('employee_id', 'request_date_from', 'request_date_to', 'request_unit_hours')
    def _compute_request_hour_from_to(self):
        super()._compute_request_hour_from_to()
        for leave in self:
            if leave.request_hour_to > 24:
                leave.request_hour_to -= 24

    @api.depends('request_date_from_period', 'request_date_to_period', 'request_hour_from', 'request_hour_to',
                 'request_date_from', 'request_date_to', 'request_unit_half', 'request_unit_hours', 'employee_id')
    def _compute_date_from_to(self):
        """Quelques heures d'une nuit, 23 h à 2 h : la fin est le lendemain."""
        super()._compute_date_from_to()
        for leave in self:
            if (leave.request_unit_hours and leave.date_from and leave.date_to and leave.date_to <= leave.date_from
                    and leave.request_date_from == leave.request_date_to
                    and leave.resource_calendar_id and leave.resource_calendar_id._dz_has_nights()):
                leave.date_to += timedelta(days=1)

    def _get_overlapping_contracts(self):
        """La dernière nuit d'un horaire finit le lendemain, premier jour du suivant : seuls les
        jours demandés comptent."""
        versions = super()._get_overlapping_contracts()
        if not self.request_date_from or not self.request_date_to:
            return versions
        return versions.filtered(lambda v: v._is_overlapping_period(self.request_date_from, self.request_date_to))

    @api.depends('employee_id', 'leave_type_request_unit', 'request_date_from', 'request_date_to',
                 'request_hour_from', 'request_hour_to', 'request_date_from_period', 'request_date_to_period')
    def _compute_dashboard_warning_message(self):
        """Un congé de nuit accordé quand Odoo coupait à minuit va de lundi 0 h à 24 h : il touche la
        nuit de dimanche sans la prendre. Deux congés de nuit sans jour commun ne se gênent pas."""
        super()._compute_dashboard_warning_message()
        for leave in self.filtered('dashboard_warning_message'):
            calendar = leave.resource_calendar_id
            if calendar and calendar._dz_has_nights() and not self.search_count([
                    ('employee_id', '=', leave.employee_id.id), ('id', 'not in', leave.ids),
                    ('request_date_from', '<=', leave.request_date_to),
                    ('request_date_to', '>=', leave.request_date_from),
                    ('date_from', '<', leave.date_to), ('date_to', '>', leave.date_from),
                    ('holiday_status_id.allow_request_on_top', '=', False),
                    ('state', 'not in', ['cancel', 'refuse'])], limit=1):
                leave.dashboard_warning_message = False
