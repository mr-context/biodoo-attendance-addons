from datetime import datetime, time, timedelta

from pytz import timezone, utc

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
        if self.timing_type == 'schedule':
            return self._dz_outside_schedule(attendances, version_map)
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
                # Horaires flexibles : pas de créneaux, mais une durée attendue pendant
                # le Ramadan. Ce jour-là est un jour travaillé, pas un jour de repos.
                is_rest = (not engine._planned_intervals(employee, calendar, date)
                           and engine._special_hours(employee, calendar, date) is None)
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

    def _dz_outside_schedule(self, attendances, version_map):
        """« En dehors de tel horaire » : les jours où cet horaire est remplacé
        (Ramadan), les heures sup. commencent à la fin du créneau de ce jour-là."""
        engine, calendar = self.env['hr.dz.work.entry.engine'].sudo(), self.resource_calendar_id
        employee = attendances.employee_id
        special = attendances.filtered(
            lambda a: engine._special_hours(employee, calendar, a.date) is not None)
        result = Intervals(keep_distinct=True)
        if attendances - special:
            result = super()._get1_timing_overtime_intervals(attendances - special, version_map)
        if not special:
            return result
        nobody = self.env['resource.calendar.attendance']
        planned = Intervals(
            (*(engine._to_utc(moment, timezone(calendar.tz)) for moment in interval), nobody)
            for day in set(special.mapped('date'))
            for interval in engine._planned_intervals(employee, calendar, day))
        outside = Intervals([(a.check_in, a.check_out, a) for a in special], keep_distinct=True) - planned
        minimum = timedelta(hours=self.employer_tolerance or 0.0)
        return result | Intervals(
            [item for item in outside if item[1] - item[0] >= minimum], keep_distinct=True)

    def _get_expected_hours_from_contract(self, date, version, period='day'):
        """Heures au-delà desquelles commencent les heures sup. : celles de l'horaire
        qui s'applique vraiment ce jour-là (Ramadan compris). Odoo lit le planning ;
        seuls les jours où il est remplacé sont repris ici. Un férié ou un congé
        n'attend toujours aucune heure."""
        expected = super()._get_expected_hours_from_contract(date, version, period)
        engine, employee = self.env['hr.dz.work.entry.engine'].sudo(), version.employee_id.sudo()
        monday = date - timedelta(days=date.weekday())
        native = expected
        for day in [date] if period == 'day' else [monday + timedelta(days=n) for n in range(7)]:
            calendar = engine._calendar(employee, employee._get_version(day))
            special = engine._special_hours(employee, calendar, day)
            if special is None:
                continue
            if period == 'week' and calendar.flexible_hours:
                # Un volume pour la semaine, sans jours fixes : chaque jour réduit
                # enlève sa part de ce volume.
                expected -= native / 7 * (1 - special / engine._usual_hours(calendar, day))
                continue
            counted = super()._get_expected_hours_from_contract(day, version)
            start, stop = (utc.localize(datetime.combine(day, bound)) for bound in (time.min, time.max))
            resource = employee.resource_id
            whole = sum((b - a).total_seconds() / 3600.0 for a, b, _lines in
                        calendar._attendance_intervals_batch(start, stop, resource)[resource.id])
            expected += special * (min(counted / whole, 1.0) if whole else 0.0) - counted
        return max(expected, 0.0)
