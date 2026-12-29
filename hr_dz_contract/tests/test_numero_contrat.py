"""D80 : le numéro du contrat a la forme annoncée dans les réglages, et n'est jamais donné deux fois."""
from odoo import fields
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'dz_contract', 'dz_numero_contrat')
class TestNumeroContrat(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.year = fields.Date.context_today(cls.env['hr.version']).year
        cls.sequence = cls.env.ref('hr_dz_contract.seq_hr_contract_dz')
        cls.company = cls.env['res.company'].create({'name': 'Société numérotée'})
        cls.cdi, cls.cdd = cls.env['hr.contract.type'].create([
            {'name': 'Type %s' % code, 'code': code} for code in ('TCDI', 'TCDD')])

    def setUp(self):
        super().setUp()
        # Une base déjà installée : 41 numéros donnés, l'ancien préfixe dans la séquence.
        # À chaque test : un numéro tiré n'est jamais rendu à la base.
        self.sequence.write({'prefix': 'CTR/%(year)s/', 'padding': 4, 'number_next': 42})

    def _contract(self, kind=None):
        contract = self.env['hr.employee'].create({'name': 'Salarié', 'company_id': self.company.id}).version_id
        contract.write({'contract_date_start': '2026-01-01', 'contract_type_id': (kind or self.cdi).id})
        return contract

    def _number(self, **settings):
        self.company.write(settings)
        contract = self._contract()
        contract.action_confirm()
        return contract.contract_reference

    def test_each_format_as_announced(self):
        self.assertEqual(self._number(), 'CTR-%s-00042' % self.year)
        self.assertEqual(self._number(contract_prefix='ELIT', contract_separator='/'), 'ELIT/%s/00043' % self.year)
        self.assertEqual(self._number(contract_pattern='year_seq', contract_separator='-'), '%s-00044' % self.year)
        self.assertEqual(self._number(contract_pattern='type_seq'), 'TCDI-00045')
        self.assertEqual(self._number(contract_pattern='seq_only'), '00046')
        labels = dict(self.company._fields['contract_pattern'].selection)
        self.assertIn('2024-00001', labels['year_seq'], "l'exemple suit le séparateur d'origine")

    def test_numbers_already_given_do_not_move(self):
        old = self._contract()
        old.write({'state': 'active', 'contract_reference': 'CTR-2026-CTR/2026/0041'})
        self._number()
        old.action_confirm()
        self.assertEqual(old.contract_reference, 'CTR-2026-CTR/2026/0041')

    def test_a_number_already_used_is_skipped(self):
        """Repris d'un ancien logiciel, même sur un contrat archivé."""
        imported, archived = self._contract(), self._contract()
        imported.contract_reference = 'CTR-%s-00042' % self.year
        archived.write({'contract_reference': 'CTR-%s-00043' % self.year, 'active': False})
        self.assertEqual(self._number(), 'CTR-%s-00044' % self.year)

    def test_two_in_a_row_and_two_at_once(self):
        self.company.contract_pattern = 'type_seq'
        both = self._contract() | self._contract(kind=self.cdd)
        both.action_confirm()
        self.assertEqual(both.mapped('contract_reference'), ['TCDI-00042', 'TCDD-00043'])
        self.company.contract_pattern = 'prefix_seq'
        employees = self.env['hr.employee'].create([
            {'name': name, 'company_id': self.company.id} for name in ('Un', 'Deux')])
        made = self.env['hr.version'].create([{
            'employee_id': employee.id, 'date_version': '2027-01-01', 'contract_date_start': '2027-01-01',
            'state': 'active'} for employee in employees])
        self.assertEqual(made.mapped('contract_reference'), ['CTR-%s-%05d' % (self.year, n) for n in (44, 45)])

    def test_the_format_is_the_one_of_the_employee_company(self):
        """Créé depuis une autre société : le numéro prenait les réglages de celle à l'écran."""
        self.company.contract_prefix = 'ELIT'
        employee = self.env['hr.employee'].create({'name': 'Un', 'company_id': self.company.id})
        made = self.env['hr.version'].create({
            'employee_id': employee.id, 'date_version': '2027-01-01', 'contract_date_start': '2027-01-01',
            'state': 'active'})
        self.assertTrue(made.contract_reference.startswith('ELIT-'))

    def test_a_sequence_that_restarts_every_year(self):
        self.sequence.use_date_range = True
        first = self._number(contract_pattern='seq_only')
        self.sequence.date_range_ids.number_next = 1        # une nouvelle année
        self.assertEqual(first, '00001')
        self.assertEqual(self._number(), '00002')

    def test_the_sequence_chosen_by_the_client_is_used_as_is(self):
        own = self.env['ir.sequence'].create({'name': 'Client', 'prefix': 'RH/', 'suffix': '/DZ', 'padding': 3})
        self.assertEqual(self._number(contract_sequence_id=own.id), 'RH/001/DZ')
        taken = self._contract()
        taken.contract_reference = 'RH/002/DZ'
        self.assertEqual(self._number(), 'RH/003/DZ')

    def test_without_any_sequence(self):
        """Elle donnait « 00001 » à tout le monde."""
        self.env['ir.sequence'].search([('code', '=', 'hr.contract.dz')]).unlink()
        self.assertEqual([self._number(), self._number()], ['CTR-%s-%05d' % (self.year, n) for n in (1, 2)])
