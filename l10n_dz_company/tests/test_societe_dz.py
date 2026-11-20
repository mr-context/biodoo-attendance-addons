"""Société algérienne : dinar par défaut, n° employeur CNAS jamais tronqué."""
from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestSocieteDz(TransactionCase):

    def test_dinar_applique_sans_comptabilite(self):
        company = self.env['res.company'].create({
            'name': 'PME de test', 'currency_id': self.env.ref('base.USD').id,
            'country_id': self.env.ref('base.dz').id})
        self.env['res.company']._l10n_dz_set_currency()
        self.assertEqual(company.currency_id, self.env.ref('base.DZD'))

    def test_societe_etrangere_garde_sa_devise(self):
        company = self.env['res.company'].create({
            'name': 'Filiale FR', 'currency_id': self.env.ref('base.EUR').id,
            'country_id': self.env.ref('base.fr').id})
        self.env['res.company']._l10n_dz_set_currency()
        self.assertEqual(company.currency_id, self.env.ref('base.EUR'))

    def test_numero_cnas_long_conserve_et_lettres_refusees(self):
        company = self.env.company
        company.num_employeur_cnas = '31045871225'
        self.assertEqual(company.num_employeur_cnas, '31045871225')
        with self.assertRaises(ValidationError):
            company.num_employeur_cnas = '31A45'
