"""D70 : le « + » de la fiche employé prépare un avenant quand un contrat est en cours."""
from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import fields
from odoo.exceptions import ValidationError
from odoo.tests import Form, TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install', 'dz_contract', 'dz_plus_avenant')
class TestPlusAvenant(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.today = fields.Date.context_today(cls.env['hr.version'])
        cls.start = cls.today - relativedelta(months=11)
        cls.employee = cls.env['hr.employee'].create({'name': 'Salarié plus', 'company_id': cls.env.company.id})
        cls.contract = cls.employee.version_id
        cls.contract.write({'contract_date_start': cls.start, 'date_version': cls.start, 'wage': 50000.0,
                            'state': 'active', 'contract_reference': 'CTR-PLUS-1'})
        cls.hr_user = new_test_user(cls.env, 'rh_plus', groups='hr.group_hr_user')

    def _plus(self, day, user=None):
        return self.employee.with_user(user or self.env.user).dz_timeline_amendment(fields.Date.to_string(day))

    def _avenant(self, kind, day=None, **vals):
        return self.env['hr.contract.avenant'].create(dict({
            'version_id': self.contract.id, 'avenant_type': kind, 'date_effet': day or self.today}, **vals))

    def _notes(self):
        return ' '.join(str(body) for body in self.employee.message_ids.mapped('body'))

    # ── ce que fait le « + » ──

    def test_a_signed_contract_opens_an_amendment(self):
        day = self.today + timedelta(days=3)
        for user in (self.env.user, self.hr_user):
            action = self._plus(day, user)
            self.assertEqual(action['res_model'], 'hr.contract.avenant')
            self.assertFalse(action.get('res_id'))
        self.assertEqual(len(self.employee.version_ids), 1, 'aucune période avant « Appliquer »')
        self.assertFalse(self.env['hr.contract.avenant'].search([('employee_id', '=', self.employee.id)]))
        form = Form(self.env['hr.contract.avenant'].with_context(action['context']), action['views'][0][0])
        self.assertEqual((form.employee_id, form.version_id, form.date_effet), (self.employee, self.contract, day))
        form.avenant_type = 'wage'
        self.assertEqual(form.old_wage, 50000.0)
        form.new_wage = 60000.0
        avenant = form.save()
        avenant.action_confirm()
        self.assertEqual(len(self.employee.version_ids), 1)
        avenant.action_apply()
        self.assertEqual(self.employee.version_ids.sorted('date_version').mapped('date_version'), [self.start, day])

    def test_elsewhere_odoo_does_as_usual(self):
        day = self.today + timedelta(days=3)
        for state in ('draft', 'pending', 'expired', 'terminated'):
            self.contract.state = state
            self.assertFalse(self._plus(day), state)
        self.contract.state = 'active'
        self.assertFalse(self._plus(self.start - timedelta(days=1)), 'avant le contrat')
        self.assertFalse(self._plus(self.start), 'premier jour du contrat')
        self.contract.contract_date_end = self.today + timedelta(days=2)
        self.assertTrue(self._plus(self.contract.contract_date_end))
        self.assertFalse(self._plus(day), 'après le contrat')
        self.contract.write({'contract_date_end': False, 'contract_date_start': False})
        self.assertFalse(self._plus(day), 'pas de contrat')

    def test_without_the_right_to_write_an_amendment(self):
        self.env['ir.model.access'].search([('model_id.model', '=', 'hr.contract.avenant')]).perm_create = False
        self.assertFalse(self._plus(self.today, self.hr_user))

    def test_an_existing_period_is_changed_by_the_amendment(self):
        day = self.today + timedelta(days=3)
        period = self.employee.create_version({'date_version': day})
        self.assertEqual(self._plus(day)['context']['default_version_id'], period.id)
        avenant = self._avenant('wage', day, version_id=period.id, new_wage=70000.0)
        avenant.action_confirm()
        avenant.action_apply()
        self.assertEqual((period.wage, len(self.employee.version_ids)), (70000.0, 2))

    def test_finding_the_contract_from_the_menu(self):
        """Avenants → Nouveau : le contrat se cherche par le nom de l'employé ou par son numéro."""
        self.env['hr.employee'].create({'name': 'Quelqu\'un d\'autre', 'company_id': self.env.company.id})
        for user in (self.env.user, self.hr_user):
            Version = self.env['hr.version'].with_user(user)
            for typed in ('salarié plu', 'PLUS-1'):
                self.assertEqual([found[0] for found in Version.name_search(typed)], self.contract.ids, typed)
            self.assertNotIn(self.contract, Version.search([('display_name', 'not ilike', 'PLUS-1')]))
            self.assertFalse(Version.name_search('introuvable'))

    # ── les types sans champ à remplir ──

    def test_a_written_reason(self):
        for kind in ('workplace', 'renewal', 'other'):
            avenant = self._avenant(kind)
            for reason in (False, '   '):
                avenant.reason = reason
                with self.assertRaisesRegex(ValidationError, 'motif'):
                    avenant.action_confirm()
            avenant.reason = 'Accord du 3 mars'
            avenant.action_confirm()
            self.assertEqual(avenant.state, 'confirmed')
        self._avenant('wage', new_wage=60000.0).action_confirm()

    def test_the_file_says_what_to_complete(self):
        for days, kind, what in ((1, 'workplace', 'lieu de travail'), (2, 'renewal', 'date de fin'), (3, 'other', 'motif')):
            day = self.today + timedelta(days=days)
            avenant = self._avenant(kind, day, reason='Chantier <Oran>')
            avenant.action_confirm()
            notification = avenant.action_apply()['params']
            self.assertIn(what, notification['message'], 'dit aussi en haut de la fiche')
            action = notification['next']
            period = self.employee._get_version(day)
            self.assertEqual(period.date_version, day, kind)
            self.assertEqual((period.wage, period.state), (50000.0, 'active'))
            self.assertEqual((action['res_model'], action['res_id'], action['context']['version_id']),
                             ('hr.employee', self.employee.id, period.id))
            note = str(self.employee.message_ids[:1].body)
            for text in (what, 'Chantier &lt;Oran&gt;', day.strftime('%Y')):
                self.assertIn(text, note, kind)

    def test_a_renewal_starts_the_day_after_the_end(self):
        """Il prolonge le contrat : sa date de fin est pour tout le contrat, pas pour une période."""
        self.contract.contract_date_end = self.today + timedelta(days=2)
        avenant = self._avenant('renewal', self.today + timedelta(days=3), reason='Renouvelé six mois')
        avenant.action_confirm()
        avenant.action_apply()
        self.assertEqual(avenant.state, 'applied')
        self.assertEqual(len(self.employee.version_ids), 1)
        self.assertIn('date de fin', self._notes())

    def test_the_other_types_do_not_write_on_the_file(self):
        before = len(self.employee.message_ids)
        avenant = self._avenant('wage', self.today, new_wage=60000.0)
        avenant.action_confirm()
        self.assertFalse(avenant.action_apply())
        self.assertNotIn('compléter', self._notes())
        self.assertLessEqual(len(self.employee.message_ids) - before, 1)
        self.assertEqual(avenant.action_open_employee()['context']['version_id'],
                         self.employee._get_version(self.today).id)

    # ── la frise ──

    def test_the_timeline_says_what_changed(self):
        calendar = self.env['resource.calendar'].create({'name': 'Autre', 'company_id': self.env.company.id})
        job = self.env['hr.job'].create({'name': 'Chef'})
        periods = [self.employee.create_version({'date_version': self.today + timedelta(days=n)}) for n in range(1, 5)]
        periods[0].resource_calendar_id = calendar
        for period in periods[1:]:
            period.write({'resource_calendar_id': calendar.id, 'wage': 61000.0})
        for period in periods[2:]:
            period.job_id = job
        info = self.employee.dz_timeline_info()
        self.assertTrue(info['amend'])
        self.assertEqual([info['changes'].get(p.id) for p in [self.contract, *periods]],
                         [None, 'Horaire', 'Salaire', 'Poste', None])
        self.assertNotIn('61', str(info['changes'].values()), 'jamais de montant')
        # Même contrat, donc même numéro : c'est la date qui distingue les périodes.
        self.assertEqual(len(set(info['dates'].values())), 5)
        self.assertEqual(set(info['references'].values()), {'CTR-PLUS-1'})
        info = self.employee.with_user(self.hr_user).dz_timeline_info()
        self.assertEqual([info['changes'].get(p.id) for p in periods], ['Horaire', None, 'Poste', None])
        self.contract.state = 'draft'
        self.assertFalse(self.employee.dz_timeline_info()['amend'])
