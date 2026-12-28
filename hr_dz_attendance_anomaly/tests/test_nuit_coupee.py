"""D45 : la reprise de 3 h n'est ni une arrivée en retard, ni un départ avant l'heure de la
nuit suivante. Retards et départs se jugent sur la nuit entière."""
from datetime import date, timedelta

from freezegun import freeze_time

from odoo.addons.hr_dz_work_entry.tests.common import OvertimeCase, at
from odoo.tests.common import tagged

DIMANCHE, LUNDI = date(2026, 10, 4), date(2026, 10, 5)


@tagged('post_install', '-at_install', 'dz_nuit_coupee')
class TestNuitCoupee(OvertimeCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.startClassPatcher(freeze_time('2026-10-12 12:00:00'))
        cls.veilleur = cls._employee('Veilleur', cls.nuit)

    def _judged(self, attendance):
        return (attendance.scheduled_start, attendance.scheduled_end, attendance.late_minutes,
                attendance.early_leave_minutes,
                attendance.anomaly_ids.mapped('code'))

    def _night(self, employee, start=22, stop=30):
        return self._punch(employee, DIMANCHE, start, 26), self._punch(employee, DIMANCHE, 27, stop)

    def test_nuit_faite_comme_prevu(self):
        for half in self._night(self.veilleur):
            self.assertEqual(self._judged(half), (at(DIMANCHE, 22), at(DIMANCHE, 30), 0, 0, []))
            self.assertFalse(half.deduction_ids)

    def test_retard_et_depart(self):
        evening, morning = self._night(self.veilleur, start=23, stop=29)
        self.assertEqual((evening.late_minutes, evening.early_leave_minutes), (60, 0))
        self.assertEqual((morning.late_minutes, morning.early_leave_minutes), (0, 60))
        self.assertEqual((evening | morning).deduction_ids.mapped('date'), [DIMANCHE] * 2)

    def test_arrivee_saisie_en_retard(self):
        """Seule, la reprise était jugée sur la nuit du lundi ; elle est rejugée."""
        morning = self._punch(self.veilleur, DIMANCHE, 27, 29)
        self.assertEqual(morning.scheduled_start, at(LUNDI, 22))
        self._punch(self.veilleur, DIMANCHE, 22, 26)
        self.assertEqual((morning.scheduled_start, morning.scheduled_end), (at(DIMANCHE, 22), at(DIMANCHE, 30)))
        self.assertEqual((morning.late_minutes, morning.early_leave_minutes), (0, 60))
        self.assertEqual(morning.deduction_ids.mapped(lambda d: (d.date, d.deduction_type, d.duration)),
                         [(DIMANCHE, 'early', 1.0)])

    def test_au_travail_apres_la_pause(self):
        """Il est 4 h, il a repris à 3 h : pas de sortie oubliée. À 10 h, si."""
        with freeze_time('2026-10-05 03:00:00'):
            self._punch(self.veilleur, DIMANCHE, 22, 26)
            morning = self._punch(self.veilleur, DIMANCHE, 27, None)
            self.assertFalse(morning.checkout_forgotten)
        with freeze_time('2026-10-05 09:00:00'):
            morning.invalidate_recordset(['checkout_forgotten'])
            self.assertTrue(morning.checkout_forgotten)

    def test_nuit_de_repos_en_cours(self):
        """Samedi 1 h, venu le vendredi soir : il travaille, sa sortie n'est pas oubliée."""
        vendredi = date(2026, 10, 9)
        with freeze_time('2026-10-10 00:00:00'):
            attendance = self._punch(self.veilleur, vendredi, 22, None)
            self.assertFalse(attendance.checkout_forgotten)
        with freeze_time('2026-10-10 09:00:00'):
            attendance.invalidate_recordset(['checkout_forgotten'])
            self.assertTrue(attendance.checkout_forgotten)


@tagged('post_install', '-at_install', 'dz_minuit')
class TestTravailDeNuit(OvertimeCase):
    """D49 : « Travail de nuit » signale une nuit que le planning ne prévoit pas."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.startClassPatcher(freeze_time('2026-10-12 12:00:00'))

    def _flagged(self, employee):
        return self.env['hr.attendance'].search(
            [('employee_id', '=', employee.id)], order='check_in').mapped(
                lambda a: 'overnight' in a.anomaly_ids.mapped('code'))

    def test_nuits_prevues(self):
        soir = self._calendar('Soir', [(day, 16, 24) for day in '60123'])
        minuit = self._calendar('Minuit', [(day, 0, 8) for day in '60123'])
        for calendar, halves in ((self.nuit, ((22, 30),)), (self.nuit, ((22, 26), (27, 30))),
                                 (soir, ((16, 24.1),)), (minuit, ((-0.2, 8),)), (minuit, ((0.05, 8),))):
            employee = self._employee(calendar.name, calendar)
            for start, stop in halves:
                self._punch(employee, DIMANCHE, start, stop)
            self.assertEqual(self._flagged(employee), [False] * len(halves), (calendar.name, halves))
            self.assertFalse(self.env['hr.attendance'].search(
                [('employee_id', '=', employee.id), ('is_anomaly', '=', True)]))

    def test_reste_tard_apres_un_poste_du_soir(self):
        """D50 : fini à 22 h et sorti à 0 h 30, ce sont des heures en plus, pas une nuit."""
        tard = self._employee('Du soir', self._calendar('14 h - 22 h', [(day, 14, 22) for day in '60123']))
        self._punch(tard, DIMANCHE, 14, 24.5)
        self._punch(tard, LUNDI, 14, 25.5)
        self.assertEqual(self._flagged(tard), [False, True], "au-delà de 3 h, à vérifier")

    def test_nuits_non_prevues(self):
        vendredi = date(2026, 10, 9)
        jour, veilleur = self._employee('De jour', self.jour), self._employee('Veilleur', self.nuit)
        self._punch(jour, DIMANCHE, 14, 25)
        self._punch(jour, LUNDI, 22, 30)
        self._punch(veilleur, vendredi, 22, 30)
        self._punch(veilleur, vendredi + timedelta(days=1), 22, 23.9)
        self.assertEqual(self._flagged(jour), [True, True])
        self.assertEqual(self._flagged(veilleur), [True, False], 'sorti avant minuit : pas une nuit')
