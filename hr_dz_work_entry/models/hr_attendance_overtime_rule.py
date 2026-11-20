from pytz import timezone

from odoo import models
from odoo.tools.intervals import Intervals


class HrAttendanceOvertimeRule(models.Model):
    _inherit = 'hr.attendance.overtime.rule'

    def _get1_timing_overtime_intervals(self, attendances, version_map):
        """Jours travaillés / jours de repos lus sur l'horaire du SALARIÉ.

        Odoo les lit sur l'horaire de la société. Une société algérienne restée
        sur l'horaire standard (lundi-vendredi) voyait donc chaque dimanche
        travaillé compté entièrement en « jour de repos travaillé » pour des
        salariés dont l'horaire va du dimanche au jeudi (T33, simulation RH :
        272 h sur une semaine). Ici, chaque jour est jugé sur l'horaire du
        contrat en vigueur ce jour-là ; les jours fériés de la société restent
        des jours de repos."""
        self.ensure_one()
        if self.timing_type not in ('work_days', 'non_work_days'):
            return super()._get1_timing_overtime_intervals(attendances, version_map)
        employee = attendances.employee_id
        company = self.company_id or employee.company_id
        start_dt = min(attendances.mapped('check_in'))
        end_dt = max(attendances.mapped('check_out'))
        engine = self.env['hr.dz.work.entry.engine']
        holidays = company.resource_calendar_id._get_unusual_days(start_dt, end_dt, company_id=company) \
            if company.resource_calendar_id else {}
        want_rest = self.timing_type == 'non_work_days'

        intervals = []
        for date, day_attendances in attendances.grouped('date').items():
            version = version_map[employee][date]
            calendar = version.resource_calendar_id or employee.resource_calendar_id
            if calendar:
                is_rest = not engine._planned_intervals(employee, calendar, date)
            else:
                is_rest = bool(holidays.get(date.strftime('%Y-%m-%d')))
            if not is_rest and self._dz_is_public_holiday(company, date):
                is_rest = True
            if is_rest != want_rest:
                continue
            tz = timezone(version._get_tz())
            time_start = self._get_local_time_start(date, tz)
            time_stop = self._get_local_time_stop(date, tz)
            intervals.extend(
                (max(time_start, att.check_in), min(time_stop, att.check_out), att)
                for att in day_attendances
                if time_start <= att.check_out and att.check_in <= time_stop)
        return Intervals(intervals, keep_distinct=True)

    def _dz_is_public_holiday(self, company, date):
        """Jour férié de la société (congé global sans ressource)."""
        return bool(self.env['resource.calendar.leaves'].sudo().search_count([
            ('resource_id', '=', False),
            ('company_id', 'in', (company.id, False)),
            ('date_from', '<', f'{date} 23:59:59'),
            ('date_to', '>', f'{date} 00:00:00')], limit=1))
