"""Le bandeau des présences pour un responsable des présences sans droits RH :
il s'affiche (il plantait sur les contrats) et ne compte que SES salariés."""
from odoo.tests import HttpCase, tagged


@tagged('post_install', '-at_install', 'droits_profils')
class TestDashboardDroits(HttpCase):

    def test_responsable_presences_voit_son_perimetre(self):
        officer = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Responsable présences', 'login': 'resp_bandeau', 'password': 'resp_bandeau_mdp',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('hr_attendance.group_hr_attendance_officer').id])]})
        mine = self.env['hr.employee'].create({'name': 'Le mien', 'attendance_manager_id': officer.id})
        other = self.env['hr.employee'].create({'name': "L'autre"})
        for emp in (mine, other):
            self.env['hr.attendance'].create({
                'employee_id': emp.id, 'check_in': '2026-10-05 07:00:00', 'check_out': '2026-10-05 15:00:00'})
        self.authenticate('resp_bandeau', 'resp_bandeau_mdp')
        stats = self.make_jsonrpc_request('/biodoo_attendance/dashboard_stats', {'date_str': '2026-10-05'})
        self.assertTrue(stats['authorized'])
        presents = self.env['hr.attendance'].browse(stats['present_attendance_ids']).employee_id
        self.assertEqual(presents, mine, "seuls les salariés dont il est responsable sont comptés")
        self.assertEqual(stats['trial_alert_count'], 0)   # alertes de contrat : pas pour lui
