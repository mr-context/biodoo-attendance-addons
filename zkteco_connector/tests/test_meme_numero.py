"""D52 : le même numéro peut être celui de deux personnes sur deux pointeuses. Rien n'est
rattaché tout seul, sauf si l'employé est autorisé sur la pointeuse."""
from importlib import util
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import Form, TransactionCase, new_test_user, tagged

from .pointeuse_simulee import AvecPointeuses

DOIGT = {(1, 6, 0): 'QUJDREVG'}
MATIN, SOIR = '2026-11-03T07:00:00Z', '2026-11-03T15:00:00Z'


@tagged('post_install', '-at_install', 'zkteco_numero')
class TestMemeNumero(AvecPointeuses, TransactionCase):
    """Ahmed (société A) a le 7005. La pointeuse de B, remplie avant biodoo, a un Karim sous 7005."""

    def setUp(self):
        super().setUp()
        self.company_a = self.env.company
        self.company_b = self.env['res.company'].create({'name': 'Société B'})
        self.env.user.company_ids += self.company_b
        self.env = self.env(context=dict(self.env.context, allowed_company_ids=[self.company_a.id, self.company_b.id]))
        Employee = self.env['hr.employee']
        self.ahmed = Employee.create({'name': 'Ahmed Benali', 'zkteco_pin': '7005', 'company_id': self.company_a.id})
        self.karim = Employee.create({'name': 'Karim Haddad', 'zkteco_pin': '7100', 'company_id': self.company_b.id})
        self.b = self.machine('MEMENUM00B', [('7005', 'KARIM HADDAD', DOIGT)], custom_name='Atelier B',
                              company_id=self.company_b.id)

    def _user(self, machine, pin):
        return self.env['zkteco.device.user'].search([('device_id', '=', machine.device.id), ('pin', '=', pin)])

    def _presences(self, employee):
        return self.env['hr.attendance'].search_count([('employee_id', '=', employee.id)])

    # ── Rien tout seul ───────────────────────────────────────────────

    def test_pas_rattache_a_un_autre(self):
        """Avant : Karim devenait Ahmed sans avertissement, et ses pointages comptaient pour Ahmed."""
        self.b.connect()
        user = self._user(self.b, '7005')
        self.assertEqual((user.state, user.employee_id.id), ('new', False))
        self.b.punch('7005', MATIN)
        self.b.punch('7005', SOIR)
        self.assertFalse(self._presences(self.ahmed))
        self.assertEqual(user.pending_attlog_count, 2, 'ils attendent')

    def test_pointage_avant_la_liste(self):
        """Le pointage peut arriver avant la liste des utilisateurs."""
        self.b.punch('7005', MATIN)
        self.assertFalse(self._presences(self.ahmed))
        self.assertEqual(self._user(self.b, '7005').state, 'new')

    def test_les_deux_noms(self):
        self.b.connect()
        user = self._user(self.b, '7005')
        self.assertEqual(user.name_on_device, 'KARIM HADDAD')
        self.assertIn('Ahmed Benali', user.number_holder)
        wizard = self.env['zkteco.user.mapping.wizard'].browse(user.action_open_mapping_wizard()['res_id'])
        self.assertIn('Ahmed Benali', wizard.number_holder)
        self.assertEqual(wizard.suggestion_line_ids[0].employee_id, self.karim)
        self.assertIn(self.ahmed, wizard.suggestion_line_ids.employee_id, 'le même numéro reste proposé')

    def test_nom_d_une_societe_non_vue(self):
        """Le gestionnaire de B n'a pas à lire le nom d'un salarié de A."""
        self.b.connect()
        manager = new_test_user(self.env, 'gest_b', groups='zkteco_connector.group_zkteco_manager',
                                company_id=self.company_b.id, company_ids=[(6, 0, self.company_b.ids)])
        user = self._user(self.b, '7005').with_user(manager).with_context(allowed_company_ids=self.company_b.ids)
        self.assertNotIn('Ahmed', user.number_holder)
        self.assertIn('autre société', user.number_holder)

    def test_le_rh_choisit(self):
        self.b.connect()
        self.b.punch('7005', MATIN)
        self.b.punch('7005', SOIR)
        self._user(self.b, '7005')._do_map(self.karim)
        self.b.run()
        self.assertEqual((self._presences(self.karim), self._presences(self.ahmed)), (1, 0))
        self.assertEqual(sorted(self.b.people), ['7100'], 'un numéro unique sur la pointeuse')
        self.assertEqual(self.b.people['7100']['bio'], DOIGT)

    def test_pointages_pendant_le_changement(self):
        """Les deux numéros sont sur la pointeuse : les deux comptent pour Karim."""
        self.b.connect()
        self._user(self.b, '7005')._do_map(self.karim)
        self.b.punch('7005', MATIN)
        self.b.punch('7100', SOIR)
        self.assertEqual((self._presences(self.karim), self._presences(self.ahmed)), (1, 0))

    # ── Autorisé : rattaché ──────────────────────────────────────────

    def test_autorise_sans_etre_encore_connu(self):
        """Fichier importé avec ses pointeuses : la liste de la pointeuse se rattache seule."""
        self.karim.with_context(zkteco_commands_sent=True).zkteco_authorized_device_ids = self.b.device
        self.b.people['7100'] = self.b.people.pop('7005')
        self.b.punch('7100', MATIN)
        self.b.connect()
        self.b.punch('7100', SOIR)
        self.assertEqual(self._user(self.b, '7100').employee_id, self.karim)
        self.assertEqual(self._presences(self.karim), 1)

    def test_deja_rattache_continue(self):
        """Un client en place : rattaché, mais jamais coché dans « Pointeuses autorisées »."""
        self.b.connect()
        self._user(self.b, '7005').write({'employee_id': self.karim.id, 'state': 'mapped'})
        self.b.punch('7005', MATIN)
        self.assertEqual((self._presences(self.karim), self._presences(self.ahmed)), (1, 0))

    def test_ignore_n_est_pas_compte(self):
        self.b.connect()
        self._user(self.b, '7005').action_ignore()
        self.b.punch('7005', MATIN)
        self.b.connect()
        self.assertEqual(self._user(self.b, '7005').state, 'ignored')
        self.assertFalse(self._presences(self.ahmed))

    # ── Un numéro occupé ─────────────────────────────────────────────

    def test_autoriser_sur_un_numero_occupe(self):
        """Autoriser Ahmed sur B écrivait son nom sur le numéro, et l'empreinte, de Karim."""
        self.b.connect()
        with self.assertRaises(UserError) as error:
            self.ahmed.zkteco_authorized_device_ids = self.b.device
        for word in ('7005', 'KARIM HADDAD', 'Atelier B', 'Ahmed Benali'):
            self.assertIn(word, str(error.exception))
        self.assertFalse(self.orders('ENROLL_USER'))

    def test_enroler_sur_un_numero_occupe(self):
        self.b.connect()
        service = SimpleNamespace(is_running=False)     # démarré, mais rien ne part
        self.startPatcher(patch('odoo.addons.core_nats.services.nats_service.get_service', lambda: service))
        with self.assertRaises(UserError):
            self.env['zkteco.enroll.wizard'].create({
                'employee_id': self.ahmed.id, 'enroll_type': 'fp', 'device_id': self.b.device.id}).action_confirm()
        self.assertFalse(self.orders())

    def test_autoriser_le_meme_nom(self):
        """Même numéro et même nom, à l'ordre et aux accents près : c'est lui."""
        self.b.people = {'7100': {'name': 'HADDAD KARIM', 'card': '', 'bio': dict(DOIGT), 'photo': ''}}
        self.b.connect()
        self.b.punch('7100', MATIN)
        self.karim.zkteco_authorized_device_ids = self.b.device
        self.assertEqual(self._user(self.b, '7100').employee_id, self.karim)
        self.assertEqual(self._presences(self.karim), 1, 'le pointage qui attendait est compté')

    def test_numero_d_odoo_occupe_sur_la_pointeuse(self):
        """Karim a le 7100 dans Odoo, mais sur cette pointeuse le 7100 est Said."""
        self.b.people['7100'] = {'name': 'SAID MEZIANE', 'card': '', 'bio': {(1, 6, 0): 'U0FJRA=='}, 'photo': ''}
        self.b.connect()
        self._user(self.b, '7005')._do_map(self.karim)
        self.b.run()
        self.assertEqual(self.b.people['7100']['name'], 'SAID MEZIANE', 'Said garde le sien')
        self.assertNotIn(self.karim.zkteco_pin, ('7100', '7005'))
        self.assertEqual(self.b.people[self.karim.zkteco_pin]['bio'], DOIGT)

    # ── Sans numéro dans Odoo ────────────────────────────────────────

    def test_sans_numero_le_sien_est_deja_pris(self):
        """Importé sans numéro : reprendre le 7005 aurait échoué, c'est celui d'Ahmed."""
        self.karim.zkteco_pin = False
        self.b.connect()
        self._user(self.b, '7005')._do_map(self.karim)
        self.b.run()
        self.assertTrue(self.karim.zkteco_pin)
        self.assertNotEqual(self.karim.zkteco_pin, '7005')
        self.assertEqual(sorted(self.b.people), [self.karim.zkteco_pin])

    def test_sans_numero_le_sien_est_libre(self):
        self.karim.zkteco_pin = False
        self.b.people = {'55': self.b.people['7005']}
        self.b.connect()
        self._user(self.b, '55')._do_map(self.karim)
        self.b.run()
        self.assertEqual(self.karim.zkteco_pin, '55')
        self.assertFalse(self.orders('ENROLL_USER', 'DELETE_USER'), 'rien à changer sur la pointeuse')

    def test_creer_l_employe(self):
        """« Créer et lier » reliait Karim à Ahmed, parce qu'il a le même numéro."""
        self.b.connect()
        action = self._user(self.b, '7005').action_open_mapping_wizard()
        wizard = self.env['zkteco.user.mapping.wizard'].browse(action['res_id'])
        wizard.new_emp_name = 'Karim Nouveau'
        wizard.action_create_employee()
        employee = self._user(self.b, '7005').employee_id
        self.assertEqual((employee.name, employee.company_id), ('Karim Nouveau', self.company_b))
        self.assertNotEqual(employee.zkteco_pin, '7005')

    # ── La même personne sur deux pointeuses ─────────────────────────

    def test_une_personne_sur_deux_pointeuses(self):
        """Un seul rattachement suffit quand le numéro ET le nom sont les mêmes."""
        self.karim.zkteco_pin = False
        second = self.machine('MEMENUM0B2', [('7005', 'Karim Haddad', DOIGT)], company_id=self.company_b.id)
        other = self.machine('MEMENUM0B3', [('7005', 'LYES AMRANI', DOIGT)], company_id=self.company_b.id)
        for machine in (self.b, second, other):
            machine.connect()
            machine.punch('7005', MATIN)
        action = self._user(self.b, '7005').action_open_mapping_wizard()
        wizard = self.env['zkteco.user.mapping.wizard'].browse(action['res_id'])
        self.assertIn('MEMENUM0B2', wizard.same_person_devices)
        self.assertNotIn('MEMENUM0B3', wizard.same_person_devices)
        wizard.employee_id = self.karim
        wizard.action_map()
        self.assertEqual(self._user(second, '7005').employee_id, self.karim)
        self.assertEqual(self._user(other, '7005').state, 'new', "Lyes n'est pas Karim")
        self.assertEqual(self._user(other, '7005').pending_attlog_count, 1)

    # ── L'ancien numéro reste en mémoire ─────────────────────────────

    def _moved(self):
        """Karim est passé du 7005 au 7100 le 10 novembre ; Ahmed prend le 7005 sur B ensuite."""
        self.b.connect()
        self._user(self.b, '7005')._do_map(self.karim)
        self.b.run()
        memory = self.env['zkteco.device.old.pin'].search([('device_id', '=', self.b.device.id)])
        self.assertEqual((memory.pin, memory.employee_id), ('7005', self.karim))
        memory.until = '2026-11-10 12:00:00'
        self.ahmed.zkteco_authorized_device_ids = self.b.device
        self.b.run()

    def test_vieux_pointage_a_la_bonne_personne(self):
        self._moved()
        self.assertEqual(self.b.people['7005']['name'], 'Ahmed Benali')
        self.assertEqual(self._user(self.b, '7005').employee_id, self.ahmed)
        self.b.punch('7005', MATIN)
        self.assertEqual((self._presences(self.karim), self._presences(self.ahmed)), (1, 0), 'le 3 : Karim')
        self.b.punch('7005', '2026-11-12T07:00:00Z')
        self.assertEqual((self._presences(self.karim), self._presences(self.ahmed)), (1, 1), 'le 12 : Ahmed')

    def test_numero_libere_repris_sur_l_appareil(self):
        """Une nouvelle personne enregistrée à la main sous le numéro que Karim a quitté."""
        self.b.connect()
        self._user(self.b, '7005')._do_map(self.karim)
        self.b.run()
        self.b.people['7005'] = {'name': 'NOUVEAU', 'card': '', 'bio': {}, 'photo': ''}
        self.b.send_users()
        user = self._user(self.b, '7005')
        self.assertEqual((user.state, user.employee_id.id, user.name_on_device), ('new', False, 'NOUVEAU'))

    # ── Photos ───────────────────────────────────────────────────────

    def test_photo_de_verification(self):
        """La photo suit le pointage : jamais sur la présence d'Ahmed."""
        self.b.connect()
        self._user(self.b, '7005')._do_map(self.karim)
        self.b.punch('7005', MATIN)
        attendance = self.env['hr.attendance'].search([('employee_id', '=', self.karim.id)])
        self.env['hr.attendance'].create({'employee_id': self.ahmed.id, 'check_in': attendance.check_in})
        found = self.env['zkteco.attphoto']._match_attendance('7005', attendance.check_in, self.b.serial)
        self.assertEqual(found, attendance)

    # ── Mise à jour d'un client en place ─────────────────────────────

    def test_mise_a_jour(self):
        """Des pointages déjà comptés, sans fiche dans « Utilisateurs des pointeuses » : elle est créée."""
        self.env['zkteco.device.attlog'].create({
            'device_id': self.b.device.id, 'pin': '7100', 'employee_id': self.karim.id, 'status': 0,
            'timestamp': '2026-10-01 07:00:00', 'source': 'device', 'state': 'imported'})
        path = Path(__file__).parents[1] / 'migrations' / '19.0.3.10.0' / 'post-migrate.py'
        spec = util.spec_from_file_location('migration_numeros', path)
        module = util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.migrate(self.env.cr, '19.0.3.8.0')
        user = self._user(self.b, '7100')
        self.assertEqual((user.employee_id, user.state), (self.karim, 'mapped'))
        self.b.punch('7100', MATIN)
        self.assertEqual(self._presences(self.karim), 1)

    def test_seul_le_bouton_rattache(self):
        """Choisir l'employé sur la fiche sans « Rattacher » : l'air rattaché, et les pointages attendaient toujours."""
        self.b.connect()
        with self.assertRaisesRegex(AssertionError, 'readonly'), Form(self._user(self.b, '7005')) as form:
            form.employee_id = self.karim

    # ── D53 : « Pousser tous les employés » ──────────────────────────

    def test_pousser_tous_reste_dans_la_societe(self):
        """La pointeuse de B recevait aussi les employés de A."""
        machine = self.machine('MEMENUM53B', custom_name='Entrée B', company_id=self.company_b.id)
        action = machine.device.action_enroll_all_employees()
        machine.run()
        self.assertEqual({pin: p['name'] for pin, p in machine.people.items()}, {'7100': 'Karim Haddad'})
        self.assertIn(machine.device, self.karim.zkteco_authorized_device_ids)
        self.assertNotIn(machine.device, self.ahmed.zkteco_authorized_device_ids)
        self.assertIn('1 employé', action['params']['message'])

    def test_pousser_tous_ne_remplace_personne(self):
        """Un numéro déjà pris par quelqu'un d'autre : l'employé est laissé de côté, et nommé."""
        samir = self.env['hr.employee'].create({
            'name': 'Samir Ould', 'zkteco_pin': '7006', 'company_id': self.company_b.id})
        machine = self.machine('MEMENUM53C', [('7100', 'NADIA CHERIF', DOIGT)], company_id=self.company_b.id)
        machine.connect()
        action = machine.device.action_enroll_all_employees()
        machine.run()
        self.assertEqual({pin: p['name'] for pin, p in machine.people.items()},
                         {'7100': 'NADIA CHERIF', '7006': 'Samir Ould'})
        self.assertIn(machine.device, samir.zkteco_authorized_device_ids)
        self.assertNotIn(machine.device, self.karim.zkteco_authorized_device_ids)
        self.assertIn('Karim Haddad', action['params']['message'])
