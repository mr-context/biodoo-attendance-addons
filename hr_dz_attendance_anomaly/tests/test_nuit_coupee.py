"""D45 : la reprise de 3 h n'est ni une arrivée en retard, ni un départ avant l'heure de la
nuit suivante. Retards et départs se jugent sur la nuit entière."""
from datetime import date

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
        # « Travail de nuit » (overnight) n'est qu'une mention.
        return (attendance.scheduled_start, attendance.scheduled_end, attendance.late_minutes,
                attendance.early_leave_minutes,
                [code for code in attendance.anomaly_ids.mapped('code') if code != 'overnight'])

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
