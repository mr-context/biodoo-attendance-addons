"""Le bandeau des présences pour un responsable des présences sans droits RH :
il s'affiche (il plantait sur les contrats) et ne compte que SES salariés."""
from datetime import timedelta

from odoo import fields
from odoo.tests import HttpCase, new_test_user, tagged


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

    def test_un_contrat_en_deux_periodes_compte_une_alerte(self):
        """Un avenant ouvre une période : la fin d'essai et la fin de CDD restent celles d'un seul contrat."""
        new_test_user(self.env, 'rh_bandeau', password='rh_bandeau_mdp', groups='base.group_user,'
                      'hr.group_hr_manager,hr_attendance.group_hr_attendance_manager')
        today = fields.Date.today()
        employee = self.env['hr.employee'].create({'name': 'CDD en deux périodes'})
        employee.version_id.write({
            'contract_type_id': self.env['hr.contract.type'].search([('is_cdd', '=', True)], limit=1).id,
            'contract_date_start': today - timedelta(days=60), 'contract_date_end': today + timedelta(days=20),
            'trial_date_end': today + timedelta(days=4), 'trial_state': 'ongoing', 'state': 'active'})
        employee.create_version({'date_version': today + timedelta(days=2)})
        self.authenticate('rh_bandeau', 'rh_bandeau_mdp')
        stats = self.make_jsonrpc_request('/biodoo_attendance/dashboard_stats', {})
        for key in ('trial_alert_ids', 'cdd_alert_ids'):
            found = self.env['hr.version'].browse(stats[key]).filtered(lambda v: v.employee_id == employee)
            self.assertEqual(found, employee.version_id, key)
