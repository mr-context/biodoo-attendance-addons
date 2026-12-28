"""D68 : le jour même, un employé n'est absent qu'une fois son équipe commencée."""
from datetime import date

from freezegun import freeze_time

from odoo.tests.common import tagged

from .common import OvertimeCase, at

LUNDI = date(2026, 10, 5)
MARDI = date(2026, 10, 6)


@tagged('post_install', '-at_install', 'dz_absents')
class TestEquipePasCommencee(OvertimeCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        soir = cls._calendar('Soir', [(day, 14, 22) for day in '60123'])
        cls.team = {name: cls._employee(name, calendar) for name, calendar in (
            ('jour', cls.jour), ('soir', soir), ('nuit', cls.nuit))}
        cls.employees = cls.env['hr.employee'].union(*cls.team.values())

    def _missing(self, day, hour):
        with freeze_time(at(LUNDI, hour)):
            return self.engine._missing_employees(self.employees, day).mapped('name')

    def test_each_team_from_its_own_start(self):
        for hour, expected in ((7, []), (8, ['jour']), (9, ['jour']), (15, ['jour', 'soir']),
                               (23, ['jour', 'soir', 'nuit'])):
            self.assertEqual(self._missing(LUNDI, hour), expected, '%s h' % hour)

    def test_nobody_is_missing_tomorrow(self):
        self.assertEqual(self._missing(MARDI, 23), [])

    def test_a_past_day_counts_everybody(self):
        self.assertEqual(self._missing(date(2026, 10, 4), 9), ['jour', 'soir', 'nuit'])

    def test_who_came_is_not_missing(self):
        self._punch(self.team['jour'], LUNDI, 8, None)
        self.assertEqual(self._missing(LUNDI, 15), ['soir'])
