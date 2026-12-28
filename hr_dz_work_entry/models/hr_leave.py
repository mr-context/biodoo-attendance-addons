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
                    and leave.resource_calendar_id._dz_night_lines()):
                leave.date_to += timedelta(days=1)
