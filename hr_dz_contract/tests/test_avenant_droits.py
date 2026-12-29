"""D76 : dans un avenant, le salaire se lit avec le même droit que sur le contrat.
D77 : un avenant qui ne change rien ne se confirme pas."""
from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import Form, TransactionCase, new_test_user, tagged
from odoo.tools import html2plaintext


@tagged('post_install', '-at_install', 'dz_contract', 'dz_avenant_droits')
class AvenantCase(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.today = fields.Date.context_today(cls.env['hr.version'])
        cls.calendar, cls.other_calendar = cls.env['resource.calendar'].create([
            {'name': name, 'company_id': cls.env.company.id} for name in ('Jour', 'Autre')])
        cls.job, cls.other_job = cls.env['hr.job'].create([{'name': 'Agent'}, {'name': 'Chef'}])
        cls.department, cls.other_department = cls.env['hr.department'].create([{'name': 'Atelier'}, {'name': 'Dépôt'}])
        employee = cls.env['hr.employee'].create({'name': 'Salarié droits', 'company_id': cls.env.company.id})
        cls.contract = employee.version_id
        cls.contract.write({
            'contract_date_start': cls.today - relativedelta(months=11), 'wage': 54321.0, 'state': 'active',
            'contract_reference': 'CTR-DROIT-1', 'resource_calendar_id': cls.calendar.id, 'job_id': cls.job.id,
            'department_id': cls.department.id})
        cls.rh = new_test_user(cls.env, 'rh_simple', groups='hr.group_hr_user,base.group_allow_export')
        cls.manager = new_test_user(cls.env, 'rh_responsable', groups='hr.group_hr_manager')

    def _avenant(self, kind, user=None, days=0, **vals):
        return self.env['hr.contract.avenant'].with_user(user or self.manager).create(dict({
            'version_id': self.contract.id, 'avenant_type': kind, 'date_effet': self.today + timedelta(days=days)}, **vals))


class TestSalaireDansLAvenant(AvenantCase):

    def test_a_wage_amendment_is_out_of_reach(self):
        """Pas seulement les deux montants : le motif, les messages et la pièce signée les citent aussi."""
        avenant = self._avenant('wage', new_wage=77777.0, reason='Porté à 77 777 DA')
        avenant.message_post(body='Accord sur 77 777 DA')
        scan = self.env['ir.attachment'].create({
            'name': 'signe.pdf', 'raw': b'77777', 'res_model': avenant._name, 'res_id': avenant.id})
        self.env.invalidate_all()
        seen = avenant.with_user(self.rh)
        self.assertFalse(seen.search([('id', '=', avenant.id)]))
        for read in (lambda: seen.read(['reason']), lambda: seen.export_data(['name', 'new_wage']),
                     lambda: scan.with_user(self.rh).read(['raw']),
                     lambda: avenant.message_ids[:1].with_user(self.rh).read(['body']),
                     lambda: self._print(avenant, self.rh)):
            with self.assertRaises(AccessError):
                read()
        self.assertEqual(avenant.with_user(self.manager).new_wage, 77777.0)
        self.assertRegex(self._print(avenant, self.manager), r'77\D{0,3}777')

    @staticmethod
    def _print(avenant, user):
        report = avenant.env['ir.actions.report'].with_user(user)
        return report._render_qweb_html('hr_dz_contract.report_avenant_document', avenant.ids)[0].decode()

    def test_the_currency_is_printed_once(self):
        """« 66 000,00 DA DA » sur le papier que le salarié signe."""
        dinar = self.env.ref('base.DZD')
        dinar.active = True
        self.contract.company_id = self.env['res.company'].create({'name': 'Société en dinars', 'currency_id': dinar.id})
        avenant = self._avenant('wage', self.env.user, new_wage=77777.0)
        papers = [self._print(avenant, self.env.user)] + [
            self.env['ir.actions.report']._render_qweb_html(report.report_name, record.ids)[0].decode()
            for report, record in ((self.env.ref('hr_dz_contract.action_report_contract'), self.contract.employee_id),
                                   (self.env.ref('hr_dz_contract.action_report_contract_version'), self.contract))]
        for paper in papers:
            text = ' '.join(html2plaintext(paper).split())
            self.assertIn('DA', text)
            self.assertNotIn('DA DA', text.replace('*', ''))

    def test_the_former_wage_on_another_type(self):
        """L'ancien salaire est gardé sur tous les avenants, même celui d'un horaire."""
        avenant = self._avenant('schedule', new_resource_calendar_id=self.other_calendar.id)
        self.assertEqual(avenant.old_wage, 54321.0)
        self.env.invalidate_all()
        seen = avenant.with_user(self.rh)
        self.assertEqual(seen.new_resource_calendar_id, self.other_calendar)
        for name in ('old_wage', 'new_wage'):
            self.assertNotIn(name, seen.fields_get())
            with self.assertRaises(AccessError):
                seen.read([name])

    def test_the_wage_type_is_not_offered(self):
        def offered(user):
            return [key for key, _label in self.env['hr.contract.avenant'].with_user(user).fields_get(
                ['avenant_type'])['avenant_type']['selection']]
        self.assertNotIn('wage', offered(self.rh))
        self.assertEqual(len(offered(self.rh)), 5)
        self.assertEqual(len(offered(self.manager)), 6)
        with self.assertRaisesRegex(AccessError, 'salaire'):
            self._avenant('wage', self.rh)
        avenant = self._avenant('other', self.rh, reason='x')
        with self.assertRaisesRegex(AccessError, 'salaire'):
            avenant.avenant_type = 'wage'

    def test_the_rest_of_the_work_goes_on(self):
        """Il prépare, applique et imprime un changement d'horaire."""
        form = Form(self.env['hr.contract.avenant'].with_user(self.rh).with_context(default_version_id=self.contract.id))
        form.date_effet = self.today
        form.avenant_type = 'schedule'
        form.new_resource_calendar_id = self.other_calendar
        avenant = form.save()
        avenant.action_confirm()
        avenant.action_apply()
        self.assertEqual(self.contract.employee_id._get_version(self.today).resource_calendar_id, self.other_calendar)
        printed = self._print(avenant, self.rh)
        self.assertIn('CTR-DROIT-1', printed)
        self.assertNotRegex(printed, r'54\D{0,3}321')

    def test_printing_the_contract_and_renewing_it(self):
        """Ils portent le salaire : réservés à qui peut le lire."""
        manager = self.env.ref('hr.group_hr_manager')
        for name in ('action_report_contract', 'action_report_contract_version'):
            self.assertEqual(self.env.ref('hr_dz_contract.' + name).group_ids, manager, name)
        Wizard = self.env['hr.contract.renewal.wizard']
        self.assertFalse(Wizard.with_user(self.rh).has_access('create'))
        self.assertTrue(Wizard.with_user(self.manager).has_access('create'))
        self.assertEqual(Wizard._fields['new_wage'].groups, 'hr.group_hr_manager')


class TestAvenantSansChangement(AvenantCase):

    def _refused(self, avenant, words):
        with self.assertRaisesRegex(ValidationError, words):
            avenant.action_confirm()
        self.assertEqual(avenant.state, 'draft')

    def test_nothing_filled_in(self):
        for kind, words in (('wage', 'nouveau salaire'), ('job', 'nouveau poste'), ('schedule', 'nouvel horaire')):
            self._refused(self._avenant(kind), words)

    def test_the_value_already_in_force(self):
        for kind, vals in (('wage', {'new_wage': 54321.0}), ('job', {'new_job_id': self.job.id}),
                           ('job', {'new_job_id': self.job.id, 'new_department_id': self.department.id}),
                           ('schedule', {'new_resource_calendar_id': self.calendar.id})):
            self._refused(self._avenant(kind, **vals), 'déjà')

    def test_one_change_is_enough(self):
        for vals in ({'new_department_id': self.other_department.id},
                     {'new_job_id': self.job.id, 'new_department_id': self.other_department.id},
                     {'new_job_id': self.other_job.id}):
            avenant = self._avenant('job', **vals)
            avenant.action_confirm()
            self.assertEqual(avenant.state, 'confirmed')

    def test_in_force_means_on_the_effective_date(self):
        """Une augmentation prévue dans 5 jours : la même valeur est un changement aujourd'hui, pas après."""
        self.contract.employee_id.create_version({'date_version': self.today + timedelta(days=5)}).wage = 60000.0
        self._avenant('wage', new_wage=60000.0).action_confirm()
        self._refused(self._avenant('wage', days=6, new_wage=60000.0), 'déjà')

    def test_an_empty_one_confirmed_before_the_update(self):
        avenant = self._avenant('schedule')
        avenant.state = 'confirmed'
        with self.assertRaisesRegex(ValidationError, 'nouvel horaire'):
            avenant.action_apply()

    def test_only_what_is_shown_is_applied(self):
        """Un département choisi, puis le type changé : le champ n'est plus à l'écran."""
        avenant = self._avenant('wage', new_wage=60000.0, new_department_id=self.other_department.id)
        avenant.action_confirm()
        avenant.action_apply()
        period = self.contract.employee_id._get_version(self.today)
        self.assertEqual((period.wage, period.department_id), (60000.0, self.department))
