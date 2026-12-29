"""Les primes et indemnités d'un contrat se lisent avec le même droit que le salaire.
Un RH simple ne les voit pas, et son travail ne les efface pas."""
from datetime import timedelta

from odoo.exceptions import AccessError
from odoo.tests import Form, tagged

from .test_avenant_droits import AvenantCase

ALLOWANCES = ('transport_allowance_enabled', 'daily_transport_allowance', 'meal_allowance_enabled',
              'daily_meal_allowance', 'prime_line_ids')


@tagged('post_install', '-at_install', 'dz_contract', 'dz_primes_droits')
class TestPrimesDroits(AvenantCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.prime = cls.env['hr.prime.type'].create({'name': 'Risque', 'code': 'TEST_DROIT_PRIME'})
        cls.contract.write({
            'daily_transport_allowance': 310.0, 'meal_allowance_enabled': False, 'daily_meal_allowance': 425.0,
            'prime_line_ids': [(0, 0, {'prime_type_id': cls.prime.id, 'amount': 5151.0})]})
        cls.employee = cls.contract.employee_id

    def _pay(self, period):
        period = period.sudo()
        return ([period[name] for name in ALLOWANCES[:-1]],
                [(line.prime_type_id, line.amount) for line in period.prime_line_ids])

    def test_out_of_reach(self):
        for record in (self.contract, self.employee):
            self.env.invalidate_all()
            seen = record.with_user(self.rh)
            shown = seen.fields_get()
            for name in ALLOWANCES:
                with self.subTest('%s.%s' % (record._name, name)):
                    self.assertNotIn(name, shown)
                    for act in (lambda: seen.read([name]), lambda: seen.export_data([name]),
                                lambda: seen.search([(name, '!=', False)]), lambda: seen.write({name: False})):
                        with self.assertRaises(AccessError):
                            act()
        line = self.contract.prime_line_ids
        seen = line.with_user(self.rh)
        for act in (lambda: seen.search([]), lambda: seen.read(['amount']), lambda: seen.write({'amount': 1.0}),
                    lambda: seen._read_group([], ['version_id'], ['amount:sum']), lambda: seen.unlink(),
                    lambda: seen.create({'version_id': self.contract.id, 'prime_type_id': self.prime.id, 'amount': 1.0})):
            with self.assertRaises(AccessError):
                act()
        self.assertEqual(line.amount, 5151.0)

    def test_who_reads_the_wage_still_does_all_this(self):
        contract = self.contract.with_user(self.manager)
        contract.write({'daily_transport_allowance': 320.0, 'prime_line_ids': [
            (1, contract.prime_line_ids.id, {'amount': 5252.0})]})
        self.env.invalidate_all()
        self.assertEqual(contract.read(['daily_transport_allowance'])[0]['daily_transport_allowance'], 320.0)
        self.assertEqual(contract.prime_line_ids.amount, 5252.0)

    def test_the_contract_opens_and_is_saved(self):
        before = self._pay(self.contract)
        view = 'hr_dz_contract.hr_version_contract_view_form'
        arch = self.env['hr.version'].with_user(self.rh).get_view(self.env.ref(view).id)['arch']
        for words in ('Indemnités journalières', 'string="Primes"', 'daily_meal_allowance', 'prime_line_ids'):
            self.assertNotIn(words, arch)
            self.assertIn(words, self.env['hr.version'].with_user(self.manager).get_view(self.env.ref(view).id)['arch'])
        form = Form(self.contract.with_user(self.rh), view=view)
        form.job_id = self.other_job
        form.save()
        self.assertEqual(self.contract.job_id, self.other_job)
        self.assertEqual(self._pay(self.contract), before)

    def test_nothing_is_lost_in_the_new_period(self):
        """Il prépare un changement d'horaire : la nouvelle période garde primes et indemnités."""
        before = self._pay(self.contract)
        avenant = self._avenant('schedule', self.rh, new_resource_calendar_id=self.other_calendar.id)
        avenant.action_confirm()
        avenant.action_apply()
        amended = self.employee._get_version(self.today)
        self.assertNotEqual(amended, self.contract)
        self.assertEqual(self._pay(amended), before)
        later = self.employee.with_user(self.rh).create_version({'date_version': self.today + timedelta(days=9)})
        self.assertNotEqual(later, amended)
        self.assertEqual(self._pay(later), before)
        self.assertEqual(self._pay(self.contract), before)

    def test_a_new_employee_has_the_usual_allowances(self):
        by_rh, by_manager = [self.env['hr.employee'].with_user(user).create({'name': user.login}).version_id
                             for user in (self.rh, self.manager)]
        self.assertEqual(self._pay(by_rh), self._pay(by_manager))
        self.assertEqual(self._pay(by_rh)[0], [True, 200.0, True, 400.0])
