"""D34 : la page Assiduité et la feuille de présence en PDF annoncent le même écart d'heures."""
from datetime import date, datetime, timedelta

from freezegun import freeze_time

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'dz_assiduity')
class TestEcartHeures(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.calendar = cls.env['resource.calendar'].create({
            'name': 'Dimanche-jeudi, 8 h - 16 h', 'tz': 'Africa/Algiers', 'attendance_ids': [(5, 0, 0)] + [
                (0, 0, {'name': 'Jour', 'dayofweek': day, 'hour_from': 8, 'hour_to': 16, 'day_period': 'morning'})
                for day in '60123']})
        cls.employee = cls.env['hr.employee'].create({
            'name': 'Encore au travail', 'tz': 'Africa/Algiers', 'resource_calendar_id': cls.calendar.id})
        cls.employee.version_id.write({
            'contract_date_start': date(2026, 1, 1), 'resource_calendar_id': cls.calendar.id,
            'work_entry_source': 'attendance'})

    def _punch(self, day, start, hours=None):
        """Heure d'Alger ; sans durée, l'employé est encore là (ou a oublié de sortir)."""
        start = datetime(2026, 10, day) + timedelta(hours=start - 1)
        return self.env['hr.attendance'].create({
            'employee_id': self.employee.id, 'check_in': start,
            'check_out': hours and start + timedelta(hours=hours)})

    def _both(self, first=4, last=15):
        """(dues, faites, écart) : d'abord la page, puis la feuille imprimée."""
        start, stop = date(2026, 10, first), date(2026, 10, last)
        page = self.env['hr.dz.assiduity.analysis'].analyse(self.employee, start, stop)['summary']
        report = self.env['attendance.anomaly.report'].create({
            'employee_id': self.employee.id, 'date_from': start, 'date_to': stop})
        report.action_analyze()
        return (
            tuple(round(page[key], 2) for key in ('planned_hours', 'worked_hours', 'balance_hours')),
            tuple(round(report[key], 2) for key in ('total_scheduled_hours', 'total_worked_hours', 'delta_hours')))

    def _check(self, expected, **period):
        page, sheet = self._both(**period)
        self.assertEqual(page, expected, 'page Assiduité')
        self.assertEqual(sheet, expected, 'feuille de présence')

    @freeze_time('2026-10-06 09:00:00')
    def test_journee_en_cours(self):
        """À 10 h, l'employé est au travail : sa journée ne compte pas encore."""
        self._punch(4, 8, 9)
        self._punch(5, 8, 8)
        self._punch(6, 8)
        self._check((16, 17, 1))
        summary = self.env['hr.dz.assiduity.analysis'].analyse(
            self.employee, date(2026, 10, 4), date(2026, 10, 6))['summary']
        self.assertTrue(summary['has_day_in_progress'])
        self.assertEqual((summary['present_days'], summary['expected_days']), (3, 3), "présent aujourd'hui, lui")

    @freeze_time('2026-10-06 11:30:00')
    def test_sorti_dejeuner(self):
        self._punch(5, 8, 8)
        self._punch(6, 8, 4)
        self._check((8, 8, 0), first=5)

    @freeze_time('2026-10-06 16:00:00')
    def test_journee_finie_dans_l_apres_midi(self):
        """L'horaire du jour est passé et l'employé est sorti : la journée compte."""
        self._punch(5, 8, 8)
        self._punch(6, 8, 6)
        self._check((16, 14, -2), first=5)

    @freeze_time('2026-10-20 12:00:00')
    def test_toutes_sortes_de_journees(self):
        """Absence, sortie oubliée, jour de repos travaillé, férié travaillé (rien
        n'était dû ce jour-là) et minutes qui ne tombent pas juste."""
        self.env['resource.calendar.leaves'].create({
            'name': 'Férié', 'company_id': self.employee.company_id.id, 'resource_id': False,
            'work_entry_type_id': self.env['hr.work.entry.type'].search([], limit=1).id,
            'date_from': datetime(2026, 10, 10, 23), 'date_to': datetime(2026, 10, 11, 22, 59, 59)})
        for day in (4, 5, 6):
            self._punch(day, 8, 7 + 59 / 60)
        self._punch(7, 8)           # sortie oubliée
        self._punch(9, 9, 3)        # vendredi ; le jeudi 8, absent
        self._punch(11, 8, 5)       # férié
        self._punch(12, 8, 8)
        worked = 3 * (7 + 59 / 60) + 3 + 5 + 8
        self._check((48, round(worked, 2), round(worked - 48, 2)), last=12)
