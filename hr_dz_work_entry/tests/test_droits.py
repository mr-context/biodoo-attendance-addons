"""Un responsable des présences, sans autre droit, ouvre une présence qui a des heures
supplémentaires (défaut D15 du 26/12/2026)."""
from datetime import date, datetime

from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install', 'dz_work_entry')
class TestDroits(TransactionCase):

    def test_responsable_lit_la_regle_appliquee(self):
        user = new_test_user(self.env, 'resp_presences',
                             groups='base.group_user,hr_attendance.group_hr_attendance_officer')
        employee = self.env['hr.employee'].create({'name': 'Employé suivi', 'attendance_manager_id': user.id})
        attendance = self.env['hr.attendance'].create({
            'employee_id': employee.id,
            'check_in': datetime(2026, 10, 10, 7), 'check_out': datetime(2026, 10, 10, 15)})
        rule = self.env.ref('hr_dz_work_entry.overtime_rule_dz_rest_days')
        attendance.linked_overtime_ids.unlink()
        self.env['hr.attendance.overtime.line'].create({
            'employee_id': employee.id, 'date': date(2026, 10, 10), 'duration': 8, 'manual_duration': 8,
            'time_start': attendance.check_in, 'time_stop': attendance.check_out, 'rule_ids': [(6, 0, rule.ids)]})
        self.env.invalidate_all()
        # Ce que la fiche présence d'Odoo demande au serveur.
        [data] = attendance.with_user(user).web_read({
            'linked_overtime_ids': {'fields': {'rule_ids': {'fields': {'display_name': {}}}}}})
        self.assertEqual(data['linked_overtime_ids'][0]['rule_ids'][0]['display_name'], rule.display_name)
        self.assertFalse(rule.with_user(user).has_access('write'))
