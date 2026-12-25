"""Contrats et avenants : une référence différente pour chacun, dans toutes les sociétés."""
from datetime import date

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'dz_numeros')
class TestReferencesParSociete(TransactionCase):

    def test_second_company(self):
        branch = self.env['res.company'].create({'name': 'Filiale contrats'})
        self.env.user.company_ids |= branch
        env = self.env['hr.employee'].with_company(branch).env
        employees = env['hr.employee'].create([{
            'name': 'Contrat %s' % n, 'matricule': 'FC-%s' % n, 'company_id': branch.id} for n in range(2)])
        references = [employee.version_id._generate_contract_reference() for employee in employees]
        self.assertNotEqual(references[0], references[1])
        amendments = env['hr.contract.avenant'].create([{
            'version_id': employee.version_id.id, 'avenant_type': 'other', 'date_effet': date(2026, 11, 1)}
            for employee in employees])
        self.assertTrue(all(amendments.mapped('name')))
        self.assertNotEqual(amendments[0].name, amendments[1].name)
