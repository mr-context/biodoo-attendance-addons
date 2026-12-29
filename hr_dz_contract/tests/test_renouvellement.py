"""D78 : un contrat renouvelé reprend la période en vigueur, seul ce qu'on modifie change."""
from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import fields
from odoo.exceptions import ValidationError
from odoo.tests import Form, TransactionCase, new_test_user, tagged

# Ce qui appartient à UN contrat. Tout autre champ doit suivre, même ajouté plus tard.
OF_ONE_CONTRACT = {
    'name', 'date_version', 'contract_date_start', 'contract_date_end', 'duration_months', 'date_etablissement',
    'parent_version_id', 'renewal_count', 'trial_date_end', 'trial_duration_months', 'trial_state',
    'trial_extension_count', 'trial_notified', 'contract_end_notified',
}
TECHNICAL = {'id', 'create_uid', 'create_date', 'write_uid', 'write_date', 'last_modified_uid', 'last_modified_date'}


@tagged('post_install', '-at_install', 'dz_contract', 'dz_renouvellement')
class TestRenouvellement(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.today = fields.Date.context_today(cls.env['hr.version'])
        cls.start = cls.today + relativedelta(months=1, day=1)
        cls.end = cls.start - timedelta(days=1)
        cls.fixed_term = cls.env['hr.contract.type'].create({
            'name': 'CDD renouvelable', 'is_cdd': True, 'max_renewals': 0, 'max_duration_months': 0})
        cls.calendar, cls.other_calendar = cls.env['resource.calendar'].create([
            {'name': name, 'company_id': cls.env.company.id} for name in ('Jour', 'Autre')])
        cls.prime = cls.env['hr.prime.type'].create({'name': 'Panier de nuit', 'code': 'TEST_RENOUV'})
        cls.manager = new_test_user(cls.env, 'rh_renouvelle', groups='hr.group_hr_manager')

    def setUp(self):
        super().setUp()
        self.employee = self.env['hr.employee'].create({'name': 'Salarié renouvelé', 'company_id': self.env.company.id})
        self.contract = self.employee.version_id
        self.contract.write({
            'contract_date_start': self.start - relativedelta(years=1), 'contract_date_end': self.end,
            'contract_type_id': self.fixed_term.id, 'duration_months': 12, 'state': 'active',
            'contract_reference': 'CTR-ANCIEN', 'wage': 54321.0, 'resource_calendar_id': self.calendar.id,
            'job_id': self.env['hr.job'].create({'name': 'Agent'}).id,
            'department_id': self.env['hr.department'].create({'name': 'Atelier'}).id,
            'daily_transport_allowance': 312.0, 'meal_allowance_enabled': False, 'dz_days_typed': 24,
            'notice_period': 2, 'additional_note': 'Badge 12', 'trial_state': 'confirmed', 'trial_duration_months': 3,
            'trial_date_end': self.start - relativedelta(months=9), 'contract_end_notified': True,
            'prime_line_ids': [(0, 0, {'prime_type_id': self.prime.id, 'amount': 5000.0})]})

    def _renew(self, months=6, **vals):
        form = Form(self.env['hr.contract.renewal.wizard'].with_user(self.manager).with_context(
            default_version_id=self.contract.id))
        form.new_duration_months = months
        for name, value in vals.items():
            form[name] = value
        action = form.save().action_renew()
        return self.env['hr.version'].browse(
            (action.get('params', {}).get('next') or action)['context']['version_id'])

    def _on(self, day):
        return self.employee._get_version(day)

    # ── ce qui suit, ce qui ne suit pas ──

    def test_everything_follows_but_the_contract_itself(self):
        renewed = self._renew()
        lost = []
        for name, field in self.contract._fields.items():
            if not field.store or not field.copy or name in OF_ONE_CONTRACT | TECHNICAL:
                continue
            old, new = self.contract[name], renewed[name]
            if field.type == 'one2many':
                old, new = len(old), len(new)
            if old != new:
                lost.append((name, old, new))
        self.assertFalse(lost)
        self.assertEqual((renewed.prime_line_ids.prime_type_id, renewed.prime_line_ids.amount), (self.prime, 5000.0))
        self.assertEqual(renewed.wage, 54321.0)
        self.assertEqual(self.contract.prime_line_ids.amount, 5000.0, "l'ancien contrat garde ses primes")

    def test_what_belongs_to_the_former_contract_stays_there(self):
        renewed = self._renew()
        self.assertEqual((renewed.date_version, renewed.contract_date_start, renewed.contract_date_end),
                         (self.start, self.start, self.start + relativedelta(months=6, days=-1)))
        self.assertEqual((renewed.duration_months, renewed.renewal_count, renewed.parent_version_id),
                         (6, 1, self.contract))
        self.assertEqual(renewed.date_etablissement, self.today)
        self.assertFalse(renewed.trial_date_end or renewed.trial_extension_count)
        self.assertFalse(renewed.contract_end_notified, "l'alerte de fin doit repartir")
        self.assertFalse(renewed.avenant_ids)
        self.assertEqual((self.contract.contract_date_end, self.contract.contract_reference, self.contract.state),
                         (self.end, 'CTR-ANCIEN', 'active'))

    def test_the_new_contract_waits_for_its_signature(self):
        """Ni un brouillon payé sans le dire, ni un contrat dit signé."""
        renewed = self._renew()
        self.assertEqual(renewed.state, 'pending')
        self.assertTrue(renewed.contract_reference)
        self.assertNotEqual(renewed.contract_reference, 'CTR-ANCIEN')
        self.assertIn(renewed.contract_reference, str(self.contract.message_ids.mapped('body')))
        self.assertNotIn('&lt;br', str(self.contract.message_ids.mapped('body')))
        renewed.action_sign()
        self.assertEqual((renewed.state, self.contract.state), ('active', 'active'))

    def test_only_the_wage_is_changed(self):
        renewed = self._renew(keep_same_wage=False, new_wage=60000.0)
        self.assertEqual((renewed.wage, self.contract.wage), (60000.0, 54321.0))
        self.assertEqual(renewed.daily_transport_allowance, 312.0)

    # ── la période en vigueur, pas celle d'où l'on part ──

    def test_the_period_in_force_is_renewed(self):
        """Augmenté en cours de contrat, renouvelé depuis la première période : l'ancien salaire revenait."""
        self.employee.create_version({'date_version': self.today}).write({
            'wage': 70000.0, 'resource_calendar_id': self.other_calendar.id})
        form = Form(self.env['hr.contract.renewal.wizard'].with_context(default_version_id=self.contract.id))
        self.assertEqual(form.new_wage, 70000.0)
        renewed = self._renew()
        self.assertEqual((renewed.wage, renewed.resource_calendar_id), (70000.0, self.other_calendar))

    # ── ce qui était déjà prévu après ──

    def test_a_period_already_planned_joins_the_new_contract(self):
        day = self.start + timedelta(days=40)
        planned = self.employee.create_version({'date_version': day})
        planned.resource_calendar_id = self.other_calendar
        self.assertFalse(planned.contract_date_start)
        renewed = self._renew(keep_same_wage=False, new_wage=60000.0)
        self.assertEqual(self._on(day), planned)
        self.assertEqual((planned.resource_calendar_id, planned.wage), (self.other_calendar, 60000.0))
        self.assertEqual((planned.contract_date_start, planned.contract_date_end, planned.contract_reference, planned.state),
                         (renewed.contract_date_start, renewed.contract_date_end, renewed.contract_reference, 'pending'))
        self.assertEqual(renewed.resource_calendar_id, self.calendar)

    def test_a_period_already_opened_that_day(self):
        planned = self.employee.create_version({'date_version': self.start})
        planned.resource_calendar_id = self.other_calendar
        renewed = self._renew()
        self.assertEqual((renewed, renewed.resource_calendar_id), (planned, self.other_calendar))
        self.assertEqual((renewed.contract_date_start, renewed.state, renewed.renewal_count), (self.start, 'pending', 1))

    def test_renewed_before_the_end(self):
        """L'ancien contrat s'arrête la veille ; ce qui était prévu après reste prévu."""
        early, day = self.today + timedelta(days=1), self.today + timedelta(days=2)
        if day > self.end:
            self.contract.contract_date_end = self.end = day + timedelta(days=5)
        raise_ = self.env['hr.contract.avenant'].create({
            'version_id': self.contract.id, 'avenant_type': 'wage', 'date_effet': day, 'new_wage': 70000.0})
        raise_.action_confirm()
        raise_.action_apply()
        waiting = self.env['hr.contract.avenant'].create({
            'version_id': self.contract.id, 'avenant_type': 'schedule', 'date_effet': day + timedelta(days=1),
            'new_resource_calendar_id': self.other_calendar.id})
        waiting.action_confirm()
        with self.assertRaisesRegex(ValidationError, 'Clôturer'):
            self._renew(new_date_start=early, close_current_contract=False)
        renewed = self._renew(new_date_start=early)
        self.assertEqual(self.contract.contract_date_end, self.today)
        self.assertEqual((renewed.wage, self._on(day).wage), (54321.0, 70000.0))
        self.assertEqual(self._on(day).contract_date_start, early)
        self.assertEqual(waiting.version_id, renewed)
        waiting.action_apply()
        self.assertEqual(self._on(day + timedelta(days=1)).resource_calendar_id, self.other_calendar)
        self.assertEqual(raise_.version_id, self.contract, "un avenant appliqué reste sur le contrat qu'il cite")

    # ── refus clairs ──

    def test_not_twice(self):
        self._renew()
        with self.assertRaisesRegex(ValidationError, 'déjà'):
            self._renew()

    def test_dates_that_make_no_sense(self):
        with self.assertRaisesRegex(ValidationError, 'durée'):
            self._renew(months=0)
        with self.assertRaisesRegex(ValidationError, 'début'):
            self._renew(new_date_start=self.start - relativedelta(years=2))
