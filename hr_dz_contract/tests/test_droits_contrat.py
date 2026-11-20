"""Une chargée RH (sans droit « Employés / Administrateur ») ouvre une fiche
employé dont le contrat est numéroté (simulation RH du 09/10/2026)."""
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'droits_profils')
class TestDroitsContrat(TransactionCase):

    def test_nom_du_contrat_lisible_par_une_charge_rh(self):
        rh = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Chargée RH', 'login': 'chargee_rh_contrat',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id, self.env.ref('hr.group_hr_user').id])]})
        emp = self.env['hr.employee'].create({'name': 'Salarié numéroté'})
        emp.version_id.sudo().contract_reference = 'CMB-2026-0001'
        emp.version_id.invalidate_recordset(['display_name'])
        self.assertEqual(emp.version_id.with_user(rh).display_name, 'CMB-2026-0001')
        emp.with_user(rh).read(['version_id', 'name'])
