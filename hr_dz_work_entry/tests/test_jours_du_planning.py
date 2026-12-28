"""D67 : un planning compte les journées de travail commencées, pas les jours touchés.
D71 : les titres « Première semaine / Deuxième semaine » d'un planning ne sont pas des horaires."""
from datetime import date, timedelta

from odoo.tests.common import tagged

from .common import DIMANCHE_JEUDI, OvertimeCase

DIMANCHE = date(2026, 10, 4)


@tagged('post_install', '-at_install', 'dz_nuit', 'dz_jours_planning')
class TestJoursDuPlanning(OvertimeCase):

    def _average(self, calendar):
        """(jours par semaine, heures par jour), recalculés d'après les lignes."""
        self.env.add_to_compute(calendar._fields['hours_per_day'], calendar)
        return calendar._get_days_per_week(), calendar.hours_per_day

    def _two_weeks(self, calendar):
        calendar.switch_calendar_type()
        return calendar

    def test_five_nights_are_five_days(self):
        self.assertEqual(self._average(self.nuit), (5, 8.0))

    def test_a_night_cut_by_a_break(self):
        cut = self._calendar('Pause à 2 h', [
            line for eve in DIMANCHE_JEUDI for morning in [str((int(eve) + 1) % 7)]
            for line in ((eve, 22, 24), (morning, 0, 2), (morning, 2, 3, 'lunch'), (morning, 3, 6))])
        self.assertEqual(self._average(cut), (5, 7.0))

    def test_days_and_evenings_do_not_change(self):
        self.assertEqual(self._average(self.jour), (5, 8.0))
        evening = self._calendar('Soir', [(day, 16, 24) for day in DIMANCHE_JEUDI])
        self.assertEqual(self._average(evening), (5, 8.0), 'finit à minuit pile')

    def test_around_the_clock(self):
        always = self._calendar('Jour et nuit', [(str(day), 0, 24) for day in range(7)])
        self.assertEqual(self._average(always), (7, 24.0))

    def test_a_night_and_a_day_the_same_day(self):
        """Nuit du dimanche, puis lundi 14-22 : deux journées."""
        mixed = self._calendar('Mixte', [('6', 22, 24), ('0', 0, 6), ('0', 14, 22)])
        self.assertEqual(self._average(mixed), (2, 8.0))

    def test_a_night_of_recovery_is_one_day(self):
        watchman = self._employee('Veilleur récup', self.nuit)
        self.env.add_to_compute(self.nuit._fields['hours_per_day'], self.nuit)
        right = self.env['hr.dz.recovery'].new({
            'employee_id': watchman.id, 'date': DIMANCHE, 'hours': 8.0, 'state': 'active'})
        self.assertAlmostEqual(right.days, 1.0)

    def test_two_weeks_every_day(self):
        both = self._two_weeks(self.jour.copy({'name': 'Jour, deux semaines'}))
        for n in range(14):
            day = DIMANCHE + timedelta(days=n)
            spans = [(start.hour, stop.hour) for start, stop in self.engine._usual_intervals(both, day)]
            self.assertEqual(spans, [(8, 16)] if str(day.weekday()) in DIMANCHE_JEUDI else [], day)
        self.assertEqual(self._average(both), (5, 8.0))

    def test_two_weeks_of_nights(self):
        both = self._two_weeks(self.nuit.copy({'name': 'Nuit, deux semaines'}))
        self.assertEqual(self._average(both), (5, 8.0))
        self.assertEqual({self.engine._hours_of(self.engine._usual_intervals(both, DIMANCHE + timedelta(days=n)))
                          for n in range(14)}, {0, 8.0})
