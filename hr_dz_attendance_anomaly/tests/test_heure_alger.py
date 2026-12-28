"""D51 : horaire resté en heure universelle. Arrivé à 8 h 20 et parti à l'heure, l'employé était noté
« départ anticipé » d'une heure, et son retard n'apparaissait pas."""
from datetime import date

from odoo.tests import tagged

from odoo.addons.hr_dz_work_entry.tests.common import OvertimeCase, at

LUNDI, MARDI = date(2026, 10, 5), date(2026, 10, 6)


@tagged('post_install', '-at_install', 'dz_heure')
class TestHeureAlgerRetards(OvertimeCase):

    def _late(self, day):
        return self.env['hr.attendance'].create({
            'employee_id': self.employee.id, 'check_in': at(day, 8, 20), 'check_out': at(day, 16)})

    def test_retard_apres_la_correction(self):
        self.jour.tz = 'UTC'
        self.employee = self._employee('Samia Kaci', self.jour)
        before = self._late(LUNDI)
        wrong = (before.late_minutes, before.early_leave_minutes)
        self.assertEqual(wrong, (0, 60))
        self.company._dz_set_algiers_hours()
        after = self._late(MARDI)
        self.assertEqual((after.late_minutes, after.early_leave_minutes), (20, 0))
        self.assertEqual((before.late_minutes, before.early_leave_minutes), wrong, 'le jour déjà jugé reste')
        self.engine.schedule_changed(self.employee, LUNDI, LUNDI)
        self.assertEqual((before.late_minutes, before.early_leave_minutes), (20, 0), "refait par l'outil")
