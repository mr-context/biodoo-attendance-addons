"""D81 : le message d'une période d'essai se lit, et donne la bonne date."""
from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import fields
from odoo.tests import TransactionCase, tagged
from odoo.tools import format_date


@tagged('post_install', '-at_install', 'dz_contract', 'dz_messages_essai')
class TestMessagesEssai(TransactionCase):

    def setUp(self):
        super().setUp()
        self.today = fields.Date.context_today(self.env['hr.version'])
        self.end = self.today + timedelta(days=20)
        self.contract = self.env['hr.employee'].create({'name': 'Salarié à l\'essai'}).version_id
        self.contract.write({
            'contract_date_start': self.today - relativedelta(months=2), 'state': 'active',
            'trial_date_end': self.end, 'trial_state': 'ongoing'})

    def _said(self, kind, **vals):
        wizard = self.env['hr.trial.confirmation.wizard'].create(dict(
            {'version_id': self.contract.id, 'action_type': kind}, **vals))
        self.env.flush_all()
        self.env.invalidate_all()       # « Valider » arrive dans une nouvelle requête
        wizard.action_execute()
        return str(self.contract.message_ids[:1].body)

    def test_no_tag_in_plain_sight(self):
        for kind in ('extend', 'confirm', 'fail'):
            said = self._said(kind, reason='Avis de <Karim>')
            self.assertNotIn('&lt;br', said)
            self.assertIn('Avis de &lt;Karim&gt;', said)
            self.assertFalse(self._said_nothing_more(kind))

    def _said_nothing_more(self, kind):
        """Sans motif, pas de ligne vide."""
        if kind == 'extend':        # une seule prolongation
            return False
        return '<br' in self._said(kind)

    def test_the_new_end_is_the_one_of_the_contract(self):
        said = self._said('extend', extension_months=1)
        expected = self.end + relativedelta(months=1)
        self.assertEqual(self.contract.trial_date_end, expected)
        self.assertIn(format_date(self.env, expected), said)
