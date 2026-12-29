"""Nouveau client : ses pointeuses sont déjà remplies, chacune à sa façon. La liste montre chaque
personne avec l'employé proposé et son nouveau numéro ; rien ne change avant la validation."""
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged

from .pointeuse_simulee import AvecPointeuses

POUCE, INDEX = {(1, 6, 0): 'UE9VQ0U='}, {(1, 5, 0): 'SU5ERVg='}
MATIN, SOIR = '2026-11-03T07:00:00Z', '2026-11-03T15:00:00Z'


@tagged('post_install', '-at_install', 'zkteco_numero')
class TestRenumeroter(AvecPointeuses, TransactionCase):

    def setUp(self):
        super().setUp()
        self.company = self.env['res.company'].create({'name': 'Client neuf', 'zkteco_number_prefix': '71'})
        self.env.user.company_ids += self.company
        self.env = self.env(context=dict(self.env.context, allowed_company_ids=self.company.ids))
        # Importés d'un fichier Excel : sans numéro.
        self.karim, self.nadia, self.samir = self.env['hr.employee'].with_context(import_file=True).create([
            {'name': name, 'company_id': self.company.id} for name in ('Karim Haddad', 'Nadia Chérif', 'Samir Ould')])

    def _machine(self, serial, *people, **vals):
        machine = self.machine(serial, people, company_id=self.company.id, **vals)
        machine.connect()
        return machine

    def _lines(self, mode='all'):
        wizard = self.env['zkteco.renumber.wizard'].create({'company_id': self.company.id, 'mode': mode})
        wizard.action_prepare()
        return wizard.line_ids

    def _rows(self, lines):
        return {(line.name_on_device, line.old_pin): (line.employee_id.name, line.match, line.new_pin) for line in lines}

    def _presences(self, employee):
        return self.env['hr.attendance'].search_count([('employee_id', '=', employee.id)])

    # ── Tout renuméroter ─────────────────────────────────────────────

    def test_nouveau_client(self):
        gate = self._machine('RENUM0001', ('5', 'HADDAD KARIM', POUCE), ('6', 'NADIA CHERIF', INDEX), ('7', 'S.OULD', {}))
        gate.punch('5', MATIN)
        gate.punch('5', SOIR)
        lines = self._lines()
        self.assertEqual(self._rows(lines), {
            ('HADDAD KARIM', '5'): ('Karim Haddad', 'same', '71001'),
            ('NADIA CHERIF', '6'): ('Nadia Chérif', 'same', '71002'),
            ('S.OULD', '7'): ('Samir Ould', 'close', '71003')})
        self.assertEqual(lines.filtered(lambda l: l.old_pin == '5').pending_count, 2)
        self.assertFalse(self.karim.zkteco_pin, 'rien avant la validation')
        self.assertEqual(set(lines.user_ids.mapped('state')), {'new'})

        lines.action_apply()
        self.assertFalse(lines.exists())
        self.assertEqual((self.karim | self.nadia | self.samir).mapped('zkteco_pin'), ['71001', '71002', '71003'])
        self.assertEqual(sorted(gate.people), ['5', '6', '7'], "les anciens restent jusqu'à la copie")
        gate.run()
        self.assertEqual({pin: (p['name'], sorted(p['bio'])) for pin, p in gate.people.items()}, {
            '71001': ('Karim Haddad', [(1, 6, 0)]), '71002': ('Nadia Chérif', [(1, 5, 0)]), '71003': ('Samir Ould', []),
            '7': ('S.OULD', [])}, "Samir pointe avec un code, que la pointeuse ne donne pas : l'ancien reste")
        [waiting] = self.samir.zkteco_device_user_ids.filtered('renumber_note')
        self.env['zkteco.device.cmd.log'].search([('result_at', '!=', False)]).result_at = (
            fields.Datetime.now() - timedelta(hours=1))
        self.env.invalidate_all()
        self.assertIn('Donnez-lui son code sous le 71003', waiting.renumber_note)
        self.assertEqual(self._presences(self.karim), 1, 'les pointages qui attendaient')

    def test_un_vieux_pointage_va_a_la_bonne_personne(self):
        gate = self._machine('RENUM0002', ('5', 'KARIM HADDAD', POUCE))
        self._lines().action_apply()
        gate.run()
        gate.punch('5', MATIN)
        gate.punch('5', SOIR)
        self.assertEqual(self._presences(self.karim), 1)

    def test_meme_personne_sur_deux_pointeuses(self):
        """Même numéro : une ligne. Deux numéros : deux lignes, un seul nouveau numéro."""
        gate = self._machine('RENUM0003', ('5', 'KARIM HADDAD', POUCE), ('6', 'NADIA CHERIF', INDEX))
        shop = self._machine('RENUM0004', ('5', 'KARIM HADDAD', POUCE), ('9', 'NADIA CHERIF', INDEX))
        lines = self._lines()
        self.assertEqual(self._rows(lines), {
            ('KARIM HADDAD', '5'): ('Karim Haddad', 'same', '71001'),
            ('NADIA CHERIF', '6'): ('Nadia Chérif', 'same', '71002'),
            ('NADIA CHERIF', '9'): ('Nadia Chérif', 'same', '71002')})
        lines.action_apply()
        for machine in (gate, shop):
            machine.run()
            self.assertEqual((sorted(machine.people), machine.fingers('71002')), (['71001', '71002'], [(1, 5, 0)]))

    def test_deja_rattaches_et_deja_bons(self):
        """Un client qui choisit un préfixe après coup : ses anciens numéros suivent aussi."""
        self.company.zkteco_number_prefix = False
        self._machine('RENUM0005', ('970005', 'KARIM HADDAD', POUCE), ('71050', 'NADIA CHERIF', INDEX))
        for user in self.env['zkteco.device.user'].search([('company_id', '=', self.company.id)]):
            user._do_map(self.karim if user.pin == '970005' else self.nadia)
        self.samir.zkteco_pin = '970008'     # sur aucune pointeuse
        self.company.zkteco_number_prefix = '71'
        self.assertEqual(self._rows(self._lines()), {
            ('KARIM HADDAD', '970005'): ('Karim Haddad', 'known', '71051'),
            ('Samir Ould', '970008'): ('Samir Ould', 'known', '71052')})
        self._lines().action_apply()
        self.machines['RENUM0005'].run()
        self.assertEqual(sorted(self.machines['RENUM0005'].people), ['71050', '71051'])
        self.assertEqual(self.samir.zkteco_pin, '71052')
        self.assertFalse(self._lines(), 'plus rien à faire')

    def test_sans_prefixe(self):
        self.company.zkteco_number_prefix = False
        with self.assertRaisesRegex(UserError, 'onglet Pointeuses'):
            self._lines()

    # ── Seulement les doublons ───────────────────────────────────────

    def test_seulement_les_doublons(self):
        self.company.zkteco_number_prefix = False
        gate = self._machine('RENUM0006', ('970055', 'KARIM HADDAD', POUCE))
        shop = self._machine('RENUM0007', ('970055', 'NADIA CHERIF', INDEX), ('970060', 'SAMIR OULD', {}))
        lines = self._lines('duplicates')
        rows = self._rows(lines)
        nadia = rows['NADIA CHERIF', '970055'][2]
        self.assertNotIn(nadia, ('970055', '970060'))
        self.assertEqual(rows, {
            ('KARIM HADDAD', '970055'): ('Karim Haddad', 'same', '970055'),
            ('NADIA CHERIF', '970055'): ('Nadia Chérif', 'same', nadia),
            ('SAMIR OULD', '970060'): ('Samir Ould', 'same', '970060')})
        lines.action_apply()
        gate.run()
        shop.run()
        self.assertEqual((sorted(gate.people), sorted(shop.people)), (['970055'], sorted(['970060', nadia])))
        self.assertEqual(shop.fingers(nadia), [(1, 5, 0)])

    def test_numero_de_l_employe_deja_pris_sur_la_pointeuse(self):
        """Karim a le 970100 dans Odoo, mais c'est Nadia qui l'a sur l'appareil : l'écrire l'effacerait."""
        self.company.zkteco_number_prefix = False
        self.karim.zkteco_pin = '970100'
        gate = self._machine('RENUM0008', ('970100', 'NADIA CHERIF', INDEX), ('5', 'KARIM HADDAD', POUCE))
        lines = self._lines('duplicates')
        self.assertNotIn('970100', lines.mapped('new_pin'))
        lines.action_apply()
        gate.run()
        self.assertEqual({p['name']: sorted(p['bio']) for p in gate.people.values()},
                         {'KARIM HADDAD': [(1, 6, 0)], 'Nadia Chérif': [(1, 5, 0)]}, 'Karim garde le 5')

    # ── Le choix du RH ───────────────────────────────────────────────

    def test_une_partie_de_la_liste(self):
        self._machine('RENUM0009', ('5', 'KARIM HADDAD', POUCE), ('6', 'NADIA CHERIF', INDEX))
        lines = self._lines()
        karim = lines.filtered(lambda l: l.employee_id == self.karim)
        karim.action_apply()
        self.assertEqual((lines - karim).user_ids.state, 'new')
        self.assertFalse(self.nadia.zkteco_pin)

    def test_longue_liste(self):
        """Des centaines de personnes : le serveur ne coupe pas au milieu, le reste attend un second clic."""
        self._machine('RENUM0018', ('5', 'KARIM HADDAD', POUCE), ('6', 'NADIA CHERIF', INDEX))
        lines = self._lines()
        with patch('odoo.addons.zkteco_connector.wizards.zkteco_renumber_wizard.TIME_BUDGET', -1):
            action = lines.action_apply()
        self.assertIn('1 restent', action['params']['message'])
        self.assertEqual((self.karim.zkteco_pin, self.nadia.zkteco_pin), ('71001', False))
        lines.exists().action_apply()
        self.assertEqual(self.nadia.zkteco_pin, '71002')

    def test_autre_employe_choisi(self):
        self._machine('RENUM0010', ('5', 'KARIM HADDAD', POUCE))
        line = self._lines()
        other = self.env['hr.employee'].create({'name': 'Karim Hadad', 'company_id': self.company.id})
        line.employee_id = other
        self.assertEqual((line.match, line.new_pin), ('chosen', other.zkteco_pin), 'il a déjà un bon numéro')
        line.action_apply()
        self.assertEqual(line.exists() or other.zkteco_device_user_ids.mapped('state'), ['mapped', 'mapped'])
        self.assertFalse(self.karim.zkteco_pin)

    def test_numero_pris_entre_temps(self):
        self._machine('RENUM0011', ('5', 'KARIM HADDAD', POUCE))
        line = self._lines()
        self.assertEqual(line.new_pin, '71001')
        self.env['hr.employee'].create({'name': 'Entre-temps', 'company_id': self.company.id})
        line.action_apply()
        self.assertEqual(self.karim.zkteco_pin, '71002')

    def test_initiale(self):
        """« K.HADDAD » : proposé s'il n'y en a qu'un, jamais au hasard entre deux."""
        self._machine('RENUM0017', ('5', 'K.HADDAD', POUCE), ('6', 'N.CHERIF', INDEX))
        self.env['hr.employee'].with_context(import_file=True).create([
            {'name': name, 'company_id': self.company.id} for name in ('Kamel Haddad', 'Karima Hadj', 'Lina Cherif')])
        self.assertEqual({line.old_pin: (line.employee_id.name, line.match) for line in self._lines()},
                         {'5': (False, 'none'), '6': ('Nadia Chérif', 'close')})

    def test_sans_employe(self):
        self._machine('RENUM0012', ('5', 'LINA BOUDIAF', POUCE), ('6', '', {}))
        self._machine('RENUM0013', ('8', 'ALI SEDDIK', {}))
        self._machine('RENUM0014', ('9', 'ALI SEDDIK', {}))     # le même, ou un homonyme ?
        lines = self._lines()
        self.assertEqual(set(lines.mapped('match')), {'none'})
        with self.assertRaisesRegex(UserError, 'employé'):
            lines.action_apply()
        action = lines.action_create_and_apply()
        self.assertIn('ALI SEDDIK', action['params']['message'])
        lina = self.env['hr.employee'].search([('name', '=', 'LINA BOUDIAF')])
        self.assertEqual((lina.zkteco_pin, lina.company_id), ('71001', self.company))
        self.assertEqual(sorted(lines.exists().mapped('old_pin')), ['6', '8', '9'], 'à voir un par un')

    def test_droits_et_societe(self):
        other = self.env['res.company'].create({'name': 'Voisine'})
        self.machine('RENUM0015', [('5', 'KARIM HADDAD', POUCE)], company_id=other.id).connect()
        self.assertFalse(self._lines().filtered('user_ids'), "les personnes d'une autre société n'y sont pas")
        self._machine('RENUM0016', ('5', 'KARIM HADDAD', POUCE))
        groups = 'zkteco_connector.group_zkteco_%s'
        manager, viewer = (new_test_user(self.env, 'renum_' + name, groups % name, company_id=self.company.id,
                                         company_ids=[(6, 0, self.company.ids)]) for name in ('manager', 'user'))
        wizard = self.env['zkteco.renumber.wizard'].with_user(manager).create({'company_id': self.company.id})
        wizard.action_prepare()
        wizard.line_ids.action_apply()
        self.assertEqual(self.karim.zkteco_pin, '71001')
        with self.assertRaises(AccessError):
            self.env['zkteco.renumber.wizard'].with_user(viewer).create({'company_id': self.company.id})
