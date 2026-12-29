"""D65 : un avenant change le contrat à sa date d'effet, jamais avant."""
from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import fields
from odoo.exceptions import ValidationError
from odoo.tests import Form, TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install', 'dz_contract', 'avenant_date_effet')
class TestAvenantDateEffet(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.today = fields.Date.context_today(cls.env['hr.version'])
        cls.start = cls.today - relativedelta(months=11)
        cls.day, cls.night = cls.env['resource.calendar'].create([{
            'name': name, 'company_id': cls.env.company.id, 'attendance_ids': [(5, 0, 0)] + [
                (0, 0, {'name': 'Jour', 'dayofweek': str(day), 'hour_from': 8, 'hour_to': 8 + hours,
                        'day_period': 'morning'}) for day in (6, 0, 1, 2, 3)]}
            for name, hours in (('Équipe A', 8), ('Équipe B', 6))])
        cls.employee = cls.env['hr.employee'].create({
            'name': 'Salarié avenant', 'company_id': cls.env.company.id, 'resource_calendar_id': cls.day.id})
        cls.contract = cls.employee.version_id
        cls.contract.write({'contract_date_start': cls.start, 'wage': 50000.0, 'state': 'active',
                            'contract_reference': 'CTR-AV-1'})

    def _avenant(self, effect, kind='wage', apply=True, **vals):
        vals = vals or {'new_wage': 60000.0}
        avenant = self.env['hr.contract.avenant'].create({
            'version_id': self.contract.id, 'avenant_type': kind, 'date_effet': effect, **vals})
        if apply:
            avenant.action_confirm()
            avenant.action_apply()
        return avenant

    def _on(self, day):
        return self.employee._get_version(day)

    # ── date d'effet à venir ──

    def test_the_wage_waits_for_the_effective_date(self):
        effect = self.today + timedelta(days=6)
        avenant = self._avenant(effect)
        self.assertEqual(avenant.state, 'applied')
        self.assertEqual(self._on(self.today).wage, 50000.0, "rien ne change avant la date d'effet")
        self.assertEqual(self._on(effect - timedelta(days=1)).wage, 50000.0)
        self.assertEqual(self._on(effect).wage, 60000.0)
        self.assertEqual(self._on(effect).date_version, effect)

    def test_the_schedule_of_days_already_worked_stays(self):
        effect = self.today + timedelta(days=6)
        self._avenant(effect, 'schedule', new_resource_calendar_id=self.night.id)
        self.assertEqual(self._on(self.today - timedelta(days=7)).resource_calendar_id, self.day)
        after = self._on(effect)
        self.assertEqual(after.resource_calendar_id, self.night)
        self.assertAlmostEqual(after.monthly_hours, 130.0, 2, "heures du mois du nouvel horaire")
        self.assertAlmostEqual(self.contract.monthly_hours, 173.33, 2)

    def test_the_job_title_follows_the_new_job(self):
        old, new = self.env['hr.job'].create([{'name': 'Agent'}, {'name': "Chef d'équipe"}])
        department = self.env['hr.department'].create({'name': 'Atelier avenant'})
        self.contract.job_id = old
        effect = self.today + timedelta(days=6)
        self._avenant(effect, 'job', new_job_id=new.id, new_department_id=department.id)
        self.assertEqual((self.contract.job_id, self.contract.job_title), (old, 'Agent'))
        after = self._on(effect)
        self.assertEqual((after.job_id, after.job_title, after.department_id), (new, "Chef d'équipe", department))

    def test_it_is_still_the_same_contract(self):
        effect = self.today + timedelta(days=6)
        self._avenant(effect)
        after = self._on(effect)
        self.assertEqual(after.contract_reference, 'CTR-AV-1', "un avenant ne change pas le numéro du contrat")
        self.assertEqual((after.contract_date_start, after.state), (self.start, 'active'))
        self.assertEqual(self.employee.contract_count, 1)

    def test_the_plus_button_keeps_the_same_contract(self):
        """Bouton « + » de la fiche employé : même numéro, même statut, pas un brouillon."""
        period = self.employee.create_version({'date_version': self.today + timedelta(days=6)})
        self.assertEqual((period.contract_reference, period.state), ('CTR-AV-1', 'active'))

    def test_a_new_contract_is_still_a_draft(self):
        self.contract.contract_date_end = self.today + timedelta(days=30)
        renewed = self.employee.create_contract(self.today + timedelta(days=31))
        self.assertEqual((renewed.contract_reference, renewed.state), (False, 'draft'))

    def test_the_status_is_the_one_of_the_whole_contract(self):
        effect = self.today + timedelta(days=6)
        self._avenant(effect)
        self.contract.action_terminate()
        self.assertEqual(self._on(effect).state, 'terminated')

    # ── date d'effet passée ──

    def test_an_effective_date_in_the_past(self):
        effect = self.today - timedelta(days=20)
        self._avenant(effect)
        self.assertEqual(self._on(effect - timedelta(days=1)).wage, 50000.0)
        self.assertEqual(self._on(effect).wage, 60000.0)
        self.assertEqual(self._on(self.today).wage, 60000.0)

    def test_an_effective_date_before_the_first_period(self):
        """Fiche saisie il y a deux mois pour un contrat plus ancien : la première période
        vaut depuis le début du contrat."""
        self.contract.date_version = self.today - relativedelta(months=2)
        effect = self.today - relativedelta(months=5)
        self._avenant(effect)
        self.assertEqual(self._on(effect - timedelta(days=1)).wage, 50000.0)
        self.assertEqual(self._on(effect).wage, 60000.0)
        self.assertEqual(self._on(self.today).wage, 60000.0)

    # ── périodes voisines ──

    def test_an_effective_date_on_the_start_of_a_period(self):
        effect = self.today + timedelta(days=6)
        existing = self.employee.create_version({'date_version': effect, 'resource_calendar_id': self.night.id})
        self._avenant(effect)
        self.assertEqual(self._on(effect), existing, "pas de deuxième période le même jour")
        self.assertEqual((existing.wage, existing.resource_calendar_id), (60000.0, self.night))
        self.assertEqual(self.contract.wage, 50000.0)

    def test_the_change_lasts_through_later_periods(self):
        later = self.employee.create_version({
            'date_version': self.today + timedelta(days=60), 'resource_calendar_id': self.night.id})
        self._avenant(self.today + timedelta(days=6))
        self.assertEqual(later.wage, 60000.0, "l'augmentation ne s'arrête pas au changement d'horaire suivant")
        self.assertEqual(later.resource_calendar_id, self.night)

    def test_a_later_raise_is_kept(self):
        later = self.employee.create_version({'date_version': self.today + timedelta(days=60), 'wage': 70000.0})
        last = self.employee.create_version({'date_version': self.today + timedelta(days=90)})
        self._avenant(self.today + timedelta(days=6))
        self.assertEqual((later.wage, last.wage), (70000.0, 70000.0))

    def test_the_next_contract_is_not_changed(self):
        self.contract.contract_date_end = self.today + timedelta(days=30)
        renewed = self.env['hr.version'].create({
            'employee_id': self.employee.id, 'date_version': self.today + timedelta(days=31), 'wage': 50000.0,
            'contract_date_start': self.today + timedelta(days=31)})
        self._avenant(self.today + timedelta(days=6))
        self.assertEqual(renewed.wage, 50000.0)

    def test_the_effective_date_must_be_inside_the_contract(self):
        self.contract.contract_date_end = self.today + timedelta(days=30)
        for effect in (self.start - timedelta(days=1), self.today + timedelta(days=31)):
            avenant = self._avenant(effect, apply=False)
            avenant.action_confirm()
            with self.assertRaises(ValidationError):
                avenant.action_apply()
            self.assertEqual((avenant.state, self.employee.version_ids), ('confirmed', self.contract))

    # ── ce que disent l'avenant et le contrat ──

    def test_the_former_values_are_those_of_the_effective_date(self):
        """Imprimé : « portée de 55 000 DA à 60 000 DA »."""
        self.employee.create_version({'date_version': self.today + timedelta(days=3), 'wage': 55000.0})
        form = Form(self.env['hr.contract.avenant'])
        form.version_id = self.contract
        form.avenant_type = 'wage'
        form.date_effet = self.today + timedelta(days=6)
        self.assertEqual(form.old_wage, 55000.0)
        form.new_wage = 60000.0
        avenant = form.save()
        self.assertEqual(avenant.old_wage, 55000.0)
        avenant.date_effet = self.today + timedelta(days=1)
        self.assertEqual(avenant.old_wage, 50000.0)

    def test_an_hr_user_can_change_a_schedule_without_reading_the_wage(self):
        user = new_test_user(self.env, 'rh_avenant', groups='base.group_user,hr.group_hr_user')
        effect = self.today + timedelta(days=6)
        avenant = self.env['hr.contract.avenant'].with_user(user).create({
            'version_id': self.contract.id, 'avenant_type': 'schedule', 'date_effet': effect,
            'new_resource_calendar_id': self.night.id})
        self.assertNotIn('old_wage', avenant.fields_get())
        self.assertEqual(avenant.old_resource_calendar_id, self.day)
        avenant.action_confirm()
        avenant.action_apply()
        self.assertEqual(self._on(effect).resource_calendar_id, self.night)

    def test_the_contract_lists_its_amendments_in_every_period(self):
        effect = self.today + timedelta(days=6)
        avenant = self._avenant(effect)
        after = self._on(effect)
        for period in (self.contract, after):
            period.invalidate_recordset(['avenant_count'])
            self.assertEqual(period.avenant_count, 1)
            self.assertEqual(self.env['hr.contract.avenant'].search(period.action_view_avenants()['domain']), avenant)

    # ── période d'essai et alertes : une seule fois par contrat ──

    def test_the_trial_period_is_decided_for_every_period(self):
        self.contract.write({'trial_date_end': self.today + timedelta(days=20), 'trial_state': 'ongoing'})
        effect = self.today + timedelta(days=6)
        self._avenant(effect)
        after = self._on(effect)
        wizard = self.env['hr.trial.confirmation.wizard'].create({
            'version_id': self.contract.id, 'action_type': 'extend', 'extension_months': 1})
        wizard.action_execute()
        end = self.today + timedelta(days=20) + relativedelta(months=1)
        for period in (self.contract, after):
            self.assertEqual((period.trial_date_end, period.trial_state, period.trial_extension_count),
                             (end, 'extended', 1))
        self.env['hr.trial.confirmation.wizard'].create({
            'version_id': self.contract.id, 'action_type': 'confirm'}).action_execute()
        self.assertEqual(after.trial_state, 'confirmed')

    def test_one_alert_for_a_contract_in_two_periods(self):
        self.contract.write({
            'contract_type_id': self.env['hr.contract.type'].search([('is_cdd', '=', True)], limit=1).id,
            'contract_date_end': self.today + timedelta(days=25), 'trial_state': 'ongoing',
            'trial_date_end': self.today + timedelta(days=5)})
        self.assertTrue(self.contract.is_cdd)
        self._avenant(self.today + timedelta(days=3))
        self.assertEqual(len(self.employee.version_ids), 2)
        Version = self.env['hr.version']
        for _again in range(2):
            Version._cron_contract_end_alerts()
            Version._cron_trial_period_alerts()
        self.assertEqual(len(self.employee.version_ids.activity_ids), 2, "une fin d'essai, une fin de contrat")
        self.assertEqual(self.employee.version_ids.activity_ids.mapped('res_id'), [self.contract.id] * 2)
