"""Outils des tests : une société, un planning de jour, des employés, des pointages.

Ramadan de référence : du lundi 9 au dimanche 29 novembre 2026 (dates choisies
pour couvrir une veille ouvrée, un mois à cheval et un lendemain ouvré), hommes
9 h - 16 h, femmes 9 h - 15 h. Horaire normal : dimanche-jeudi, 8 h - 12 h et
13 h - 17 h, à Alger.
"""
from datetime import date, datetime, timedelta

import pytz

from odoo.tests import TransactionCase

ALGER = pytz.timezone('Africa/Algiers')
DEBUT, FIN = date(2026, 11, 9), date(2026, 11, 29)
VEILLE, LENDEMAIN = date(2026, 11, 8), date(2026, 11, 30)
SEMAINE = ('6', '0', '1', '2', '3')     # dimanche → jeudi


def utc(day, hour):
    """Heure d'Alger (18.5 = 18 h 30 ; 26 = 2 h le lendemain) → UTC naïf."""
    return ALGER.localize(datetime.combine(day, datetime.min.time()) + timedelta(hours=hour)).astimezone(
        pytz.utc).replace(tzinfo=None)


class RamadanCase(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tz='Africa/Algiers', tracking_disable=True))
        cls.company = cls.env['res.company'].create({'name': 'Société Ramadan'})
        cls.env.user.write({'company_ids': [(4, cls.company.id)], 'company_id': cls.company.id})
        cls.env = cls.env(context=dict(cls.env.context, allowed_company_ids=cls.company.ids))
        cls.company = cls.company.with_env(cls.env)
        cls.policy = cls.company.attendance_policy_id
        cls.policy.write({'mode': 'auto', 'late_tolerance_minutes': 5, 'early_tolerance_minutes': 5})
        cls.company.attendance_overtime_validation = 'no_validation'
        cls.engine = cls.env['hr.dz.work.entry.engine']
        cls.Period = cls.env['hr.dz.ramadan.period']
        cls.calendar = cls._calendar('Jour', cls._day_lines())
        cls.homme = cls._employee('Homme', 'male')
        cls.femme = cls._employee('Femme', 'female')

    # ── Fabriques ────────────────────────────────────────────────────────────

    @staticmethod
    def _day_lines(days=SEMAINE):
        lines = []
        for day in days:
            lines += [
                (0, 0, {'name': 'Matin', 'dayofweek': day, 'hour_from': 8, 'hour_to': 12, 'day_period': 'morning'}),
                (0, 0, {'name': 'Pause', 'dayofweek': day, 'hour_from': 12, 'hour_to': 13, 'day_period': 'lunch'}),
                (0, 0, {'name': 'Soir', 'dayofweek': day, 'hour_from': 13, 'hour_to': 17, 'day_period': 'afternoon'}),
            ]
        return lines

    @staticmethod
    def _night_lines():
        """22 h - 6 h, saisi comme Odoo l'impose : 22-24 puis 0-6 le lendemain."""
        lines = []
        for day in SEMAINE:
            lines += [
                (0, 0, {'name': 'Nuit', 'dayofweek': day, 'hour_from': 22, 'hour_to': 24, 'day_period': 'afternoon'}),
                (0, 0, {'name': 'Nuit (fin)', 'dayofweek': str((int(day) + 1) % 7), 'hour_from': 0, 'hour_to': 6,
                        'day_period': 'morning'})]
        return lines

    @classmethod
    def _calendar(cls, name, lines, company=None, **vals):
        return cls.env['resource.calendar'].create(dict({
            'name': name, 'tz': 'Africa/Algiers', 'company_id': (company or cls.company).id,
            'hours_per_day': 8.0, 'attendance_ids': [(5, 0, 0)] + lines}, **vals))

    @classmethod
    def _employee(cls, name, sex, calendar=None, company=None, **version):
        calendar = calendar or cls.calendar
        employee = cls.env['hr.employee'].create({
            'name': name, 'tz': 'Africa/Algiers', 'company_id': (company or cls.company).id,
            'resource_calendar_id': calendar.id})
        employee.version_id.write(dict({
            'contract_date_start': date(2025, 1, 1), 'date_version': date(2025, 1, 1),
            'resource_calendar_id': calendar.id, 'sex': sex, 'wage': 60000,
            'work_entry_source': 'attendance'}, **version))
        return employee

    @classmethod
    def _period(cls, start=DEBUT, stop=FIN, calendars=None, **vals):
        return cls.Period.create(dict({
            'date_from': start, 'date_to': stop, 'company_id': cls.company.id,
            'calendar_ids': [(6, 0, (calendars or cls.calendar).ids)], 'mode': 'by_sex',
            'hour_from': 9, 'hour_to': 16, 'hour_from_female': 9, 'hour_to_female': 15}, **vals))

    def _punch(self, employee, day, start, stop):
        """Un pointage, puis le calcul de nuit : c'est lui qui retient les écarts en
        mode automatique, une fois la journée finie."""
        att = self.env['hr.attendance'].create({
            'employee_id': employee.id, 'check_in': utc(day, start), 'check_out': stop and utc(day, stop)})
        self.engine.sync(employee, day, day)
        return att

    # ── Lectures ─────────────────────────────────────────────────────────────

    def _planned(self, employee, day):
        """Créneaux prévus en heures après minuit : [(9.0, 16.0)]."""
        calendar = self.engine._calendar(employee, employee._get_version(day))
        midnight = datetime.combine(day, datetime.min.time())
        return [((a - midnight).total_seconds() / 3600, (b - midnight).total_seconds() / 3600)
                for a, b in self.engine._planned_intervals(employee, calendar, day)]

    def _entries(self, employee, day):
        """{code: heures} des prestations du jour."""
        entries = self.env['hr.work.entry'].search([('employee_id', '=', employee.id), ('date', '=', day)])
        return {e.code: round(e.duration, 2) for e in entries if round(e.duration, 2)}

    def _overtime(self, employee, day):
        lines = self.env['hr.attendance.overtime.line'].search(
            [('employee_id', '=', employee.id), ('date', '=', day)])
        return round(sum(lines.mapped('duration')), 2)

    def _deductions(self, employee, day):
        return self.env['hr.attendance.deduction'].search(
            [('employee_id', '=', employee.id), ('date', '=', day)])
