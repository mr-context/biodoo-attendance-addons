"""Société, horaires et pointages pour les tests d'heures sup. (jour, nuit, flexible, fériés)."""
from datetime import date, datetime, timedelta

from odoo.tests.common import TransactionCase

DIMANCHE_JEUDI = '60123'


def at(day, hour, minute=0):
    """Heure d'Alger → UTC naïf ; 30 = 6 h le lendemain."""
    return datetime.combine(day, datetime.min.time()) + timedelta(hours=hour - 1, minutes=minute)


class OvertimeCase(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env['res.company'].create({
            'name': 'Horaires', 'attendance_overtime_validation': 'no_validation'})
        cls.env.user.write({'company_ids': [(4, cls.company.id)], 'company_id': cls.company.id,
                            'tz': 'Africa/Algiers'})
        cls.env = cls.env(context=dict(cls.env.context, allowed_company_ids=cls.company.ids))
        cls.company = cls.company.with_env(cls.env)
        cls.engine = cls.env['hr.dz.work.entry.engine']
        cls.jour = cls._calendar('Jour', [(day, 8, 16) for day in DIMANCHE_JEUDI])
        cls.nuit = cls._calendar('Nuit', cls._nights())
        cls.souple = cls._calendar('Souple', [], schedule_type='flexible', flexible_hours=True,
                                   hours_per_week=40.0, full_time_required_hours=40.0)

    @staticmethod
    def _nights(days=DIMANCHE_JEUDI):
        """22 h - 6 h, saisi comme Odoo l'impose : 22-24, puis 0-6 le lendemain."""
        return [line for day in days
                for line in ((day, 22, 24), (str((int(day) + 1) % 7), 0, 6))]

    @classmethod
    def _calendar(cls, name, lines, **vals):
        """lines : (jour, de, à) ou (jour, de, à, 'lunch')."""
        return cls.env['resource.calendar'].create(dict({
            'name': name, 'tz': 'Africa/Algiers', 'company_id': cls.company.id, 'hours_per_day': 8.0,
            'attendance_ids': [(5, 0, 0)] + [
                (0, 0, {'name': name, 'dayofweek': line[0], 'hour_from': line[1], 'hour_to': line[2],
                        'day_period': line[3] if len(line) > 3 else 'morning' if line[1] < 12 else 'afternoon'})
                for line in lines]}, **vals)).with_env(cls.env)      # Odoo le rend avec un contexte de création

    @classmethod
    def _employee(cls, name, calendar, **version):
        employee = cls.env['hr.employee'].create({
            'name': name, 'tz': 'Africa/Algiers', 'company_id': cls.company.id,
            'resource_calendar_id': calendar.id})
        employee.version_id.write(dict({
            'date_version': date(2026, 1, 1), 'contract_date_start': date(2026, 1, 1),
            'resource_calendar_id': calendar.id, 'work_entry_source': 'attendance'}, **version))
        return employee

    @classmethod
    def _holiday(cls, first, last=None, **vals):
        """Férié du premier au dernier jour, en heure d'Alger, comme à l'écran."""
        return cls.env['resource.calendar.leaves'].create(dict({
            'name': 'Aïd', 'resource_id': False,
            'date_from': at(first, 0), 'date_to': at(last or first, 23, 59) + timedelta(seconds=59)}, **vals))

    def _punch(self, employee, day, start, stop):
        return self.env['hr.attendance'].create({
            'employee_id': employee.id, 'check_in': at(day, start), 'check_out': stop and at(day, stop)})

    def _lines(self, employee, day=None):
        return self.env['hr.attendance.overtime.line'].search(
            [('employee_id', '=', employee.id)] + ([('date', '=', day)] if day else []))

    def _overtime(self, employee, day):
        return round(sum(self._lines(employee, day).mapped('duration')), 2)

    def _entries(self, employee, day):
        """{code: heures} des prestations du jour."""
        return {entry.work_entry_type_id.code: round(entry.duration, 4)
                for entry in self.env['hr.work.entry'].search(
                    [('employee_id', '=', employee.id), ('date', '=', day)])}
