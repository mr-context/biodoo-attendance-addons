"""D72 : les jours et heures du mois se lisent dans le planning. Le contrat n'en garde plus de
copie : elle restait à 22 jours quand les RH ajoutaient le samedi au planning."""
from dateutil.relativedelta import relativedelta

from odoo import fields
from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'dz_contract', 'dz_jours_contrat')
class TestJoursDuContrat(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.today = fields.Date.context_today(cls.env['hr.version'])
        cls.calendar = cls._calendar('Planning', 5)
        cls.contract = cls._contract('Salarié', cls.calendar)

    @staticmethod
    def _lines(days, hours=8):
        return [(5, 0, 0)] + [(0, 0, {'name': 'Jour', 'dayofweek': day, 'hour_from': 8, 'hour_to': 8 + hours,
                                      'day_period': 'morning'}) for day in '601235'[:days]]

    @classmethod
    def _calendar(cls, name, days, hours=8):
        return cls.env['resource.calendar'].create({
            'name': name, 'company_id': cls.env.company.id, 'attendance_ids': cls._lines(days, hours)})

    @classmethod
    def _contract(cls, name, calendar, **vals):
        contract = cls.env['hr.employee'].create({
            'name': name, 'company_id': cls.env.company.id, 'resource_calendar_id': calendar.id}).version_id
        contract.write(dict({'contract_date_start': cls.today - relativedelta(months=6), 'wage': 50000.0,
                             'state': 'active', 'contract_reference': name}, **vals))
        return contract

    def _month(self, contract=None):
        contract = contract or self.contract
        return contract.working_days_per_month, round(contract.monthly_hours, 2)

    # ── une seule source : le planning ──

    def test_the_contract_follows_its_schedule(self):
        self.assertEqual(self._month(), (22, 173.33))
        self.calendar.attendance_ids = self._lines(6)
        self.assertEqual(self._month(), (26, 208.0), 'samedi ajouté au même planning')
        self.calendar.attendance_ids = self._lines(4)
        self.assertEqual(self._month(), (17, 138.67), 'deux jours retirés')
        self.calendar.attendance_ids[:1].unlink()
        self.assertEqual(self._month(), (13, 104.0), 'une ligne supprimée')
        self.calendar.attendance_ids[:1].hour_to = 12
        self.assertEqual(self._month(), (13, 86.67), 'une journée raccourcie')
        self.contract.resource_calendar_id = self._calendar('Autre', 5)
        self.assertEqual(self._month(), (22, 173.33), 'autre planning')

    def test_there_is_no_copy_left(self):
        for name in ('working_days_per_month', 'monthly_hours'):
            field = self.contract._fields[name]
            self.assertFalse(field.store, name)
            self.assertTrue(field.readonly, name)

    def test_without_a_schedule(self):
        """Le nombre de la société, donné par la paie ; ici, ses valeurs de départ."""
        self.contract.resource_calendar_id = False
        self.assertEqual(self._month(), self.contract._dz_month_without_schedule())

    # ── une saisie à part ──

    def test_typed_apart(self):
        self.assertEqual((self.contract.dz_days_typed, self.contract.dz_hours_typed), (0, 0))
        self.assertFalse(self.contract.dz_typed_info)
        self.contract.dz_days_typed = 26
        self.assertEqual(self._month(), (26, 173.33), 'les heures suivent toujours le planning')
        self.assertIn('26', self.contract.dz_typed_info)
        self.assertIn('22', self.contract.dz_typed_info, 'ce que donne le planning')
        self.calendar.attendance_ids = self._lines(4)
        self.assertEqual(self._month(), (26, 138.67), 'la décision des RH reste')
        self.contract.dz_days_typed = 0
        self.assertEqual(self._month(), (17, 138.67), 'vidée : le planning')

    def test_impossible_numbers(self):
        for vals in ({'dz_days_typed': 32}, {'dz_days_typed': -1}, {'dz_hours_typed': 745}, {'dz_hours_typed': -1}):
            with self.assertRaises(ValidationError), self.cr.savepoint():
                self.contract.write(vals)

    def test_an_amendment_keeps_it_and_says_so(self):
        self.contract.dz_days_typed = 26
        avenant = self.env['hr.contract.avenant'].create({
            'version_id': self.contract.id, 'avenant_type': 'schedule', 'date_effet': self.today,
            'new_resource_calendar_id': self._calendar('Quatre jours', 4).id})
        avenant.action_confirm()
        avenant.action_apply()
        period = self.contract.employee_id._get_version(self.today)
        self.assertEqual((period.working_days_per_month, period.dz_days_typed), (26, 26))
        said = ' '.join(avenant.message_ids.mapped('body'))
        self.assertIn('26', said)
        self.assertIn('17', said)

    # ── à la mise à jour ──

    def _updated(self, contract, days, hours):
        """Comme après la mise à jour : l'ancien chiffre du contrat, gardé à part."""
        contract.write({'dz_days_before': days, 'dz_hours_before': hours})
        contract._dz_flag_old_numbers()
        return contract.dz_month_review == 'to_check'

    def test_old_numbers_that_differ_are_shown(self):
        self.assertFalse(self._updated(self.contract, 22, 173.33), 'pareil : rien à décider')
        self.assertFalse(self._updated(self.contract, 0, 0), 'contrat sans ancien chiffre')
        self.assertTrue(self._updated(self.contract, 26, 173.33))
        self.assertEqual(self._month(), (22, 173.33), 'en attendant : le planning')
        ended = self._contract('Parti', self.calendar, contract_date_start=self.today - relativedelta(years=2),
                               contract_date_end=self.today - relativedelta(months=6))
        self.assertFalse(self._updated(ended, 26, 208), 'contrat fini depuis longtemps')

    def test_follow_or_keep(self):
        others = self.contract | self._contract('Deux', self.calendar) | self._contract('Trois', self.calendar)
        for contract in others:
            self.assertTrue(self._updated(contract, 26, 180))
        others[:2].action_dz_follow_schedule()
        others[2].action_dz_keep_old_numbers()
        self.assertEqual(others.mapped('dz_month_review'), ['decided'] * 3)
        self.assertEqual([self._month(contract) for contract in others], [(22, 173.33)] * 2 + [(26, 180.0)])
        self.assertEqual(others.mapped('dz_days_before'), [26] * 3, "l'ancien chiffre n'est pas effacé")
        self.assertIn('26', ' '.join(others[2].message_ids.mapped('body')), 'la décision est tracée')

    def test_only_the_number_that_differs_is_kept(self):
        self._updated(self.contract, 26, 173.33)
        self.contract.action_dz_keep_old_numbers()
        self.assertEqual((self.contract.dz_days_typed, self.contract.dz_hours_typed), (26, 0))

    def test_deciding_on_the_contract_itself(self):
        self._updated(self.contract, 26, 173.33)
        self.contract.dz_days_typed = 24
        self.assertEqual(self.contract.dz_month_review, 'decided')
        other = self._contract('Autre', self.calendar)
        self._updated(other, 26, 173.33)
        other.resource_calendar_id = self._calendar('Quatre jours', 4)
        self.assertEqual(other.dz_month_review, 'decided', "l'ancien chiffre venait d'un autre planning")

    def test_a_decision_is_not_asked_twice(self):
        self._updated(self.contract, 26, 173.33)
        self.contract.action_dz_follow_schedule()
        self.assertFalse(self._updated(self.contract, 26, 173.33))

    def test_where_the_old_number_comes_from(self):
        """Cinq nuits en deux lignes touchent six jours : l'ancien calcul donnait 26."""
        nights = self._calendar('Nuits', 5)
        nights.attendance_ids = [(5, 0, 0)] + [(0, 0, dict(line, name='Nuit', day_period='morning')) for day in range(5)
                                               for line in ({'dayofweek': str(day), 'hour_from': 22, 'hour_to': 24},
                                                            {'dayofweek': str(day + 1), 'hour_from': 0, 'hour_to': 6})]
        guard, alone = self._contract('Veilleur', nights), self._contract('Sans planning', self.calendar)
        alone.resource_calendar_id = False
        one_line = self._contract('Une ligne', self._calendar('Nuits, une ligne', 5))
        one_line.resource_calendar_id.attendance_ids = [(5, 0, 0)] + [(0, 0, {
            'name': 'Nuit', 'dayofweek': day, 'hour_from': 22, 'hour_to': 30, 'day_period': 'afternoon'}) for day in '60123']
        for contract, reason in ((guard, 'nuits'), (one_line, 'nuits'), (alone, 'société'), (self.contract, 'saisie')):
            self._updated(contract, 26, 173.33)
            self.assertIn(reason, contract.dz_old_number_hint)

    def test_the_cost_of_one_day_is_shown(self):
        self._updated(self.contract, 26, 173.33)
        self.assertAlmostEqual(self.contract.dz_day_amount_before, 1923.08, 2)
        self.assertAlmostEqual(self.contract.dz_day_amount_schedule, 2272.73, 2)
