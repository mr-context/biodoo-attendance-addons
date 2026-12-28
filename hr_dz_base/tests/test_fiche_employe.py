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

    # ── D58 : lieu de naissance ───────────────────────────────────

    def test_le_lieu_suit_la_commune(self):
        """Corrigée plusieurs fois avant d'enregistrer, puis encore une fois plus tard."""
        with Form(self.env['hr.employee']) as form:
            form.name = 'BENALI Karim'
            form.wilaya_naissance_id = self.oran
            for city in (self.arzew, self.bethioua, self.gdyel):
                form.commune_naissance_id = city
                self.assertEqual(form.place_of_birth, city.name)
        employee = form.record
        self.assertEqual(employee.place_of_birth, 'Gdyel T')
        with Form(employee) as form:
            for city in (self.arzew, self.bethioua):
                form.commune_naissance_id = city
        self.assertEqual(employee.place_of_birth, 'Bethioua T')

    def test_autre_wilaya(self):
        employee = self._employee(wilaya_naissance_id=self.oran.id, commune_naissance_id=self.arzew.id)
        self.assertEqual(employee.place_of_birth, 'Arzew T')
        with Form(employee) as form:
            form.wilaya_naissance_id = self.blida
            self.assertFalse(form.commune_naissance_id)
            self.assertFalse(form.place_of_birth, "l'ancienne commune ne reste pas")
            form.commune_naissance_id = self.boufarik
        self.assertEqual(employee.place_of_birth, 'Boufarik T')

    def test_lieu_tape_a_la_main(self):
        """Né à l'étranger, ou lieu plus précis que la commune : jamais écrasé."""
        abroad = self._employee(place_of_birth='Lyon')
        with Form(abroad) as form:
            form.wilaya_naissance_id = self.oran
            form.commune_naissance_id = self.arzew
        self.assertEqual(abroad.place_of_birth, 'Lyon')
        precise = self._employee(wilaya_naissance_id=self.oran.id, commune_naissance_id=self.arzew.id)
        with Form(precise) as form:
            form.place_of_birth = 'Arzew T, El Mohgoun'
            form.commune_naissance_id = self.bethioua
        self.assertEqual(precise.place_of_birth, 'Arzew T, El Mohgoun')

    def test_import_et_modification_en_liste(self):
        """Sans passer par la fiche : même règle, et un lieu donné avec la commune est gardé."""
        same = self._employee(commune_naissance_id=self.arzew.id, place_of_birth='Arzew T')
        abroad = self._employee(commune_naissance_id=self.arzew.id, place_of_birth='Lyon')
        (same | abroad).write({'commune_naissance_id': self.bethioua.id})
        self.assertEqual((same.place_of_birth, abroad.place_of_birth), ('Bethioua T', 'Lyon'))
        same.write({'commune_naissance_id': self.gdyel.id, 'place_of_birth': 'Oran'})
        self.assertEqual(same.place_of_birth, 'Oran')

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
