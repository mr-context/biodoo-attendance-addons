from datetime import date, timedelta

from odoo import api, models

# Un lundi : les jours d'un planning se lisent sur la semaine, ou les deux semaines, qui suivent.
MONDAY = date(2024, 1, 1)


class ResourceCalendar(models.Model):
    _inherit = 'resource.calendar'

    @api.depends('attendance_ids.dayofweek', 'attendance_ids.week_type', 'attendance_ids.day_period')
    def _compute_hours_per_day(self):
        return super()._compute_hours_per_day()

    def _get_days_per_week(self):
        """Journées de travail commencées dans la semaine. Odoo compte les jours touchés : six
        pour cinq nuits, soit 6 h 40 par nuit de 8 h, et une nuit de repos valait 1,2 jour."""
        self.ensure_one()
        engine = self.env['hr.dz.work.entry.engine']
        if not any(line.hour_to >= 24 for line in self.attendance_ids):
            return super()._get_days_per_week()
        weeks = 2 if self.two_weeks_calendar else 1
        started = sum(bool(engine._usual_intervals(self, MONDAY + timedelta(days=n))) for n in range(7 * weeks))
        return started / weeks or super()._get_days_per_week()      # 0 h - 24 h tous les jours : rien ne commence
