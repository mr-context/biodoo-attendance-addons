"""Le responsable des présences ouvre ses écrans (simulation RH du 08/10/2026) :
les présences plantaient sur anomaly_ids, les retenues sur retained_hours."""
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'droits_profils')
class TestDroitsPresences(TransactionCase):

    def test_responsable_presences_lit_anomalies_et_retenues(self):
        officer = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Responsable présences', 'login': 'resp_presences_test',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('hr_attendance.group_hr_attendance_officer').id])]})
        emp = self.env['hr.employee'].create({'name': 'Salarié suivi', 'attendance_manager_id': officer.id})
        att = self.env['hr.attendance'].create({
            'employee_id': emp.id, 'check_in': '2026-10-05 07:30:00', 'check_out': '2026-10-05 15:00:00'})
        att.with_user(officer).read(['anomaly_ids'])
        ded = self.env['hr.attendance.deduction'].create({
            'employee_id': emp.id, 'date': '2026-10-05', 'deduction_type': 'late', 'duration': 0.25})
        ded.with_user(officer).read(['retained_hours', 'display_name'])
