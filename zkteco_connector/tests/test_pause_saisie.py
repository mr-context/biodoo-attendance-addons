"""D35 : une pause saisie par les RH change les heures de la journée. Heures sup. et
prestations suivent, à la création, à la correction et à la suppression."""
from datetime import date

from odoo.tests import tagged

from .test_resolution import ResolutionCase, utc

LUNDI = date(2026, 10, 5)


@tagged('post_install', '-at_install', 'zkteco_pauses')
class TestPauseSaisie(ResolutionCase):

    def setUp(self):
        super().setUp()
        if 'hr.dz.work.entry.engine' not in self.env:
            self.skipTest('module des prestations non installé')
        self.env.company.attendance_overtime_validation = 'no_validation'
        self.day_emp.version_id.write({
            'date_version': date(2026, 1, 1), 'contract_date_start': date(2026, 1, 1),
            'resource_calendar_id': self.day_cal.id, 'work_entry_source': 'attendance'})
        self.attendance = self.env['hr.attendance'].create({
            'employee_id': self.day_emp.id, 'check_in': utc(5, 8), 'check_out': utc(5, 19)})

    def _day(self):
        """Heures par prestation, hors retenues."""
        return {entry.work_entry_type_id.code: entry.duration for entry in self.env['hr.work.entry'].search([
            ('employee_id', '=', self.day_emp.id), ('date', '=', LUNDI)])}

    def test_pause_ajoutee_corrigee_supprimee(self):
        self.assertEqual(self._day(), {'WORK100': 8.0, 'OT50': 3.0})
        self.attendance.write({'break_ids': [(0, 0, {'break_start': utc(5, 15), 'break_end': utc(5, 16)})]})
        self.assertEqual(self._day(), {'WORK100': 8.0, 'OT50': 2.0})
        self.attendance.break_ids.break_end = utc(5, 17)
        self.assertEqual(self._day(), {'WORK100': 8.0, 'OT50': 1.0})
        self.attendance.break_ids.unlink()
        self.assertEqual(self._day(), {'WORK100': 8.0, 'OT50': 3.0})

    def test_pause_de_la_pointeuse_ne_refait_rien(self):
        """Une pause pointée est déjà un trou entre deux présences."""
        self.env['zkteco.attendance.break'].create({
            'employee_id': self.day_emp.id, 'break_start': utc(5, 15), 'break_end': utc(5, 16), 'source': 'device'})
        self.assertEqual(self._day(), {'WORK100': 8.0, 'OT50': 3.0})
