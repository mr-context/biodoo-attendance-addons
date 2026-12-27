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
        unusual = company.resource_calendar_id._get_unusual_days(start_dt, end_dt, company_id=company) \
            if company.resource_calendar_id else {}
        dates = attendances.mapped('date')
        holidays = engine._public_holidays(employee.company_id, min(dates), max(dates), engine._tz(employee))
        want_rest = self.timing_type == 'non_work_days'

        intervals = []
        for date, day_attendances in attendances.grouped('date').items():
            version = version_map[employee][date]
            calendar = version.resource_calendar_id or employee.resource_calendar_id
            if calendar:
                # Horaires flexibles : pas de créneaux, mais une durée attendue chaque
                # jour. Seul un férié y est un jour de repos.
                is_rest = not calendar.flexible_hours and not engine._planned_intervals(employee, calendar, date)
            else:
                is_rest = bool(unusual.get(date.strftime('%Y-%m-%d')))
            if not is_rest and engine._holiday_on(holidays, date, calendar):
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

    def _generate_overtime_vals(self, employee, attendances, version_map):
        """Odoo calcule en heures à virgule : une journée faite à l'heure pile laissait
        parfois un milliardième d'heure sup. Moins d'une seconde n'en est pas une."""
        return [vals for vals in super()._generate_overtime_vals(employee, attendances, version_map)
                if vals['duration'] * 3600 >= 1]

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
        qui s'applique vraiment ce jour-là. Odoo lit le planning ; sont repris ici les
        jours où il est remplacé (Ramadan), les postes de nuit et les horaires flexibles
        (_expected_hours du moteur). Un férié ou un congé n'attend aucune heure."""
        native = super()._get_expected_hours_from_contract
        engine, employee = self.env['hr.dz.work.entry.engine'].sudo(), version.employee_id.sudo()
        monday = date - timedelta(days=date.weekday())
        days = [date] if period == 'day' else [monday + timedelta(days=n) for n in range(7)]
        expected = {}
        for day in days:
            current = employee._get_version(day)
            calendar = engine._calendar(employee, current)
            hours = engine._expected_hours(employee, calendar, day)
            if hours is not None:
                if not engine._in_contract(current, day):
                    hours = 0.0
                elif period == 'week' and calendar.flexible_hours:
                    # Un volume pour la semaine, sans jours fixes : chaque jour réduit,
                    # férié ou de congé enlève sa part de ce volume.
                    volume = calendar.hours_per_week or calendar.full_time_required_hours
                    hours = volume / 7 * hours / calendar.hours_per_day
                expected[day] = hours
                continue
            special = engine._special_hours(employee, calendar, day)
            if special is None:
                continue
            start, stop = (utc.localize(datetime.combine(day, bound)) for bound in (time.min, time.max))
            resource = employee.resource_id
            whole = sum((b - a).total_seconds() / 3600.0 for a, b, _lines in
                        calendar._attendance_intervals_batch(start, stop, resource)[resource.id])
            expected[day] = special * (min(native(day, version) / whole, 1.0) if whole else 0.0)
        if not expected:
            return native(date, version, period)
        return sum(expected[day] if day in expected else native(day, version) for day in days)
