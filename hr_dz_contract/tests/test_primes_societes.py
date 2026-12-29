"""D79 : les primes d'un contrat se lisent dans les sociétés où l'on lit le contrat."""
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install', 'dz_contract', 'dz_primes_societes')
class TestPrimesSocietes(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.here = cls.env.company
        cls.there = cls.env['res.company'].create({'name': 'Autre société'})
        prime = cls.env['hr.prime.type'].create({'name': 'Prime société', 'code': 'TEST_SOCIETE'})
        cls.mine, cls.theirs = [cls.env['hr.employee'].create({
            'name': company.name, 'company_id': company.id}).version_id for company in (cls.here, cls.there)]
        for contract in (cls.mine, cls.theirs):
            contract.prime_line_ids = [(0, 0, {'prime_type_id': prime.id, 'amount': 5000.0})]

    def test_one_company(self):
        line = self.theirs.prime_line_ids
        for group in ('hr.group_hr_user', 'hr.group_hr_manager'):
            user = new_test_user(self.env, 'primes_%s' % group[-7:], groups=group,
                                 company_id=self.here.id, company_ids=[(6, 0, self.here.ids)])
            self.env.invalidate_all()
            Line = self.env['hr.version.prime.line'].with_user(user)
            self.assertEqual(Line.search([('id', 'in', (line | self.mine.prime_line_ids).ids)]), self.mine.prime_line_ids)
            self.assertFalse(Line._read_group([('id', '=', line.id)], ['version_id'], ['amount:sum']))
            for act in (lambda: line.with_user(user).read(['amount']), lambda: line.with_user(user).write({'amount': 1})):
                with self.assertRaises(AccessError):
                    act()
            self.mine.prime_line_ids.with_user(user).amount = 6000.0

    def test_both_companies(self):
        user = new_test_user(self.env, 'primes_deux', groups='hr.group_hr_user',
                             company_id=self.here.id, company_ids=[(6, 0, (self.here | self.there).ids)])
        lines = (self.mine | self.theirs).prime_line_ids
        Line = self.env['hr.version.prime.line'].with_user(user)
        self.assertEqual(Line.with_context(allowed_company_ids=(self.here | self.there).ids).search(
            [('id', 'in', lines.ids)]), lines)
        self.assertEqual(Line.with_context(allowed_company_ids=self.here.ids).search(
            [('id', 'in', lines.ids)]), self.mine.prime_line_ids)
