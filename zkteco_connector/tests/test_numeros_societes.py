"""Chaque société a ses numéros : 71001, 71002… pour l'une, 72001… pour l'autre. On sait à qui est
un numéro en le lisant, et deux sociétés ne donnent jamais le même."""
from unittest import mock

from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged

from .pointeuse_simulee import AvecPointeuses

DOIGT = {(1, 6, 0): 'QUJDREVG'}


@tagged('post_install', '-at_install', 'zkteco_numero')
class TestNumerosSocietes(AvecPointeuses, TransactionCase):

    def setUp(self):
        super().setUp()
        self.a, self.b, self.c = self.env['res.company'].create([
            {'name': 'Société A', 'zkteco_number_prefix': '71'},
            {'name': 'Société B', 'zkteco_number_prefix': '72'},
            {'name': 'Société C'}])
        self.env.user.company_ids += self.a + self.b + self.c
        self.env = self.env(context=dict(self.env.context, allowed_company_ids=[self.a.id, self.b.id, self.c.id]))
        self.Employee = self.env['hr.employee']

    def _create(self, *companies):
        return self.Employee.create([
            {'name': 'Employé %s' % n, 'company_id': company.id} for n, company in enumerate(companies)])

    # ── Attribution ──────────────────────────────────────────────────

    def test_chaque_societe_a_ses_numeros(self):
        self.assertEqual(self.a.zkteco_number_length, 5, 'cinq chiffres par défaut')
        self.assertEqual(self.a.zkteco_number_range, 'De 71001 à 71999')
        self.assertEqual(self._create(self.a).zkteco_pin, '71001')
        self.assertEqual(self._create(self.b, self.a, self.b, self.a).mapped('zkteco_pin'),
                         ['72001', '71002', '72002', '71003'], 'dans un même lot aussi')

    def test_numero_saisi_dans_le_meme_lot(self):
        lot = self.Employee.create([
            {'name': 'Un', 'company_id': self.a.id},
            {'name': 'Deux', 'company_id': self.a.id, 'zkteco_pin': '71002'},
            {'name': 'Trois', 'company_id': self.a.id}])
        self.assertEqual(len(set(lot.mapped('zkteco_pin'))), 3)

    def test_sans_prefixe_hors_des_numeros_des_autres(self):
        """La société C continue comme avant, sans jamais entrer chez A ni chez B."""
        with mock.patch.object(type(self.Employee), '_zkteco_pins_in_use', lambda s: {0, 70999, 71005, 72001}):
            self.assertEqual(self.Employee._next_zkteco_pin(self.c), '73000')
            self.assertEqual(self.Employee._next_zkteco_pin(), '73000', 'un contact non plus')
        with mock.patch.object(type(self.Employee), '_zkteco_pins_in_use', lambda s: {0, 41, 71005}):
            self.assertEqual(self.Employee._next_zkteco_pin(self.c), '42')

    def test_numeros_liberes_repris_a_la_fin_seulement(self):
        self.a.write({'zkteco_number_prefix': '771', 'zkteco_number_length': 4})
        with mock.patch.object(type(self.Employee), '_zkteco_pins_in_use', lambda s: {0, 7711, 7713}):
            self.assertEqual(self.Employee._next_zkteco_pin(self.a), '7714')
        with mock.patch.object(type(self.Employee), '_zkteco_pins_in_use', lambda s: {0, 7711, 7719}):
            self.assertEqual(self.Employee._next_zkteco_pin(self.a), '7712')
        with mock.patch.object(type(self.Employee), '_zkteco_pins_in_use', lambda s: set(range(7711, 7720))), \
                self.assertRaisesRegex(UserError, 'Société A'):
            self.Employee._next_zkteco_pin(self.a)

    # ── Réglage ──────────────────────────────────────────────────────

    def test_reglages_refuses(self):
        for values in ({'zkteco_number_prefix': 'B'}, {'zkteco_number_prefix': '7-'}, {'zkteco_number_prefix': '07'},
                       {'zkteco_number_prefix': '71'},          # celui de A
                       {'zkteco_number_prefix': '7'},           # contient 71 et 72
                       {'zkteco_number_prefix': '711'},         # dans les numéros de A
                       {'zkteco_number_prefix': '73', 'zkteco_number_length': 2},
                       {'zkteco_number_prefix': '73', 'zkteco_number_length': 10}):
            with self.subTest(values), self.assertRaises(ValidationError), self.env.cr.savepoint():
                self.c.write(values)

    def test_memes_chiffres_mais_pas_les_memes_numeros(self):
        self.c.write({'zkteco_number_prefix': '71', 'zkteco_number_length': 4})
        self.assertEqual(self._create(self.c).zkteco_pin, '7101')

    def test_sous_le_plafond(self):
        """Le contrôle d'accès garde les grands numéros pour ses tickets."""
        with mock.patch.object(type(self.Employee), '_zkteco_pin_upper_bound', lambda s: 900000), \
                self.assertRaisesRegex(ValidationError, '900000'):
            self.c.write({'zkteco_number_prefix': '9', 'zkteco_number_length': 6})

    # ── Rattachement ─────────────────────────────────────────────────

    def test_rattache_un_ancien_numero(self):
        """Karim a le 7005 sur la pointeuse de A : il passe dans les numéros de A avec son empreinte."""
        machine = self.machine('NUMSOC00A', [('7005', 'KARIM HADDAD', DOIGT)], company_id=self.a.id)
        machine.connect()
        karim = self.Employee.with_context(import_file=True).create({'name': 'Karim Haddad', 'company_id': self.a.id})
        self.assertFalse(karim.zkteco_pin)
        self.env['zkteco.device.user'].search([('pin', '=', '7005')])._do_map(karim)
        self.assertEqual(karim.zkteco_pin, '71001')
        machine.run()
        self.assertEqual((sorted(machine.people), machine.fingers('71001')), (['71001'], [(1, 6, 0)]))

    def test_rattache_un_numero_deja_bon(self):
        machine = self.machine('NUMSOC01A', [('71050', 'KARIM HADDAD', DOIGT)], company_id=self.a.id)
        machine.connect()
        user = self.env['zkteco.device.user'].search([('pin', '=', '71050')])
        self.env['zkteco.user.mapping.wizard'].create({'device_user_id': user.id}).action_create_employee()
        self.assertEqual((user.employee_id.zkteco_pin, user.employee_id.company_id), ('71050', self.a))

    def test_creer_depuis_la_pointeuse(self):
        machine = self.machine('NUMSOC02B', [('7005', 'KARIM HADDAD', DOIGT)], company_id=self.b.id)
        machine.connect()
        user = self.env['zkteco.device.user'].search([('pin', '=', '7005')])
        self.env['zkteco.user.mapping.wizard'].create({'device_user_id': user.id}).action_create_employee()
        machine.run()
        self.assertEqual(sorted(machine.people), ['72001'])
