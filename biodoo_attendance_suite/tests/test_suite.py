from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'biodoo_suite')
class TestSuite(TransactionCase):

    def test_la_vue_gantt_est_livree(self):
        """D24 : annoncée au client, elle n'arrivait qu'en l'installant à la main."""
        suite = self.env['ir.module.module'].search([('name', '=', 'biodoo_attendance_suite')])
        needed = suite.upstream_dependencies(exclude_states=('uninstallable',)).mapped('name')
        for module in ('hr_dz_gantt', 'web_dz_gantt'):
            self.assertIn(module, needed)
        # La présence et les prestations ont leur Gantt sans autre geste (auto_install).
        for module in ('hr_dz_attendance_gantt', 'hr_dz_work_entry_gantt'):
            self.assertEqual(self.env['ir.module.module']._get(module).state, 'installed', module)
