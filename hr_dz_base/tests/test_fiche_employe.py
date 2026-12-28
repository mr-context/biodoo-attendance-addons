# -*- coding: utf-8 -*-
"""La fiche employé : lieu de naissance (D58), carte d'identité (D59), profil complété (D60), nom légal (D62)."""
from datetime import date

from lxml import etree

from odoo.tests import Form, TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install', 'fiche_employe')
class TestFicheEmploye(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.algeria = cls.env.ref('base.dz')
        cls.oran, cls.blida = cls.env['res.country.state'].create([
            {'name': 'Wilaya Une', 'code': 'W1T', 'country_id': cls.algeria.id},
            {'name': 'Wilaya Deux', 'code': 'W2T', 'country_id': cls.algeria.id}])
        cls.arzew, cls.bethioua, cls.gdyel, cls.boufarik = cls.env['res.city'].create([
            {'name': name, 'state_id': state.id, 'country_id': cls.algeria.id}
            for name, state in (('Arzew T', cls.oran), ('Bethioua T', cls.oran), ('Gdyel T', cls.oran),
                                ('Boufarik T', cls.blida))])

    def _employee(self, **vals):
        return self.env['hr.employee'].create({'name': 'BENALI Karim', **vals})

    def _arch(self):
        return etree.fromstring(self.env['hr.employee'].get_view(view_type='form')['arch'])

    # ── D59 : carte d'identité ────────────────────────────────────

    def test_carte_d_identite_rangee_avec_son_numero(self):
        names = [node.get('name') for node in self._arch().iterfind(".//group[@name='citizenship']//field")]
        start = names.index('identification_id')
        self.assertEqual(names[start:start + 3], ['identification_id', 'pi_delivre_par', 'pi_date_expiration'])
        self.assertLess(start + 2, names.index('passport_id'))
        for name in ('pi_delivre_par', 'pi_date_expiration'):
            self.assertIn("arte d'identité", self.env['hr.employee']._fields[name].string)

    # ── D62 : nom légal ───────────────────────────────────────────

    def test_nom_legal_cache(self):
        """Rempli une seule fois par Odoo, il gardait l'ancien nom. Aucun document ne le lit."""
        shown = [node for node in self._arch().iterfind(".//field[@name='legal_name']") if node.get('invisible') != '1']
        self.assertFalse(shown)
        self.assertIn('legal_name', self.env['hr.employee']._fields)
