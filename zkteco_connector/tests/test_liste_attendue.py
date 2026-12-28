"""D56 : une pointeuse déjà remplie vient d'être approuvée. Tant qu'elle n'a pas donné la liste de ses
personnes, Odoo n'écrit rien dessus : il remplacerait quelqu'un sans le savoir."""
from contextlib import contextmanager
from datetime import timedelta
from importlib import util
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from .pointeuse_simulee import AvecPointeuses

INDEX, KARIM = (1, 6, 0), 'S0FSSU1L'
MATIN = '2026-11-03T07:00:00Z'
SERVICE = SimpleNamespace(is_running=True, publish_js_sync=lambda subject, payload: True)


@tagged('post_install', '-at_install', 'zkteco_numero')
class TestListeAttendue(AvecPointeuses, TransactionCase):

    def setUp(self):
        super().setUp()
        self.company = self.env['res.company'].create({'name': 'Atelier Sud'})
        self.env.user.company_ids += self.company
        self.env = self.env(context=dict(self.env.context, allowed_company_ids=self.company.ids))
        self.amine = self.env['hr.employee'].create({
            'name': 'Amine Haddad', 'zkteco_pin': '1', 'company_id': self.company.id})
        self.samir = self.env['hr.employee'].create({
            'name': 'Samir Ould', 'zkteco_pin': '7006', 'company_id': self.company.id})
        self.a = self.machine('LISTE0000A', [('1', 'KARIM SLIMANI', {INDEX: KARIM})], custom_name='Entrée',
                              company_id=self.company.id, users_awaited=True)

    def _user(self, pin, machine=None):
        return self.env['zkteco.device.user'].search([
            ('device_id', '=', (machine or self.a).device.id), ('pin', '=', pin)])

    def _presences(self, employee):
        return self.env['hr.attendance'].search_count([('employee_id', '=', employee.id)])

    @contextmanager
    def _refused(self, message):
        """Refusé avec ce message, et rien n'est gardé, comme à l'écran."""
        with self.assertRaisesRegex(UserError, message), self.env.cr.savepoint():
            yield

    def _written(self):
        return self.orders('ENROLL_USER', 'SYNC_BIODATA', 'DELETE_USER')

    # ── Rien avant la liste ──────────────────────────────────────────

    def test_nouvelle_pointeuse_vue_par_le_bridge(self):
        Device = self.env['zkteco.device']
        self.assertTrue(Device._upsert_device('LISTE0000N', kind='ta').users_awaited)
        self.assertFalse(Device.create({'serial_number': 'LISTE0000M'}).users_awaited)

    def test_mise_a_jour(self):
        """Chez un client en place : seules les pointeuses pas encore approuvées doivent donner leur liste."""
        self.a.device.users_awaited = False
        pending = self.env['zkteco.device'].create({'serial_number': 'LISTE0000P', 'state': 'pending'})
        self.env.flush_all()
        path = Path(__file__).parents[1] / 'migrations' / '19.0.3.12.3' / 'post-migrate.py'
        spec = util.spec_from_file_location('migration_liste', path)
        module = util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.migrate(self.env.cr, '19.0.3.12.2')
        self.env.invalidate_all()
        self.assertEqual((pending.users_awaited, self.a.device.users_awaited), (True, False))

    def test_pousser_tous_attend_la_liste(self):
        action = self.a.device.action_enroll_all_employees()
        self.assertFalse(self._written())
        self.assertIn('liste', action['params']['message'])
        self.assertFalse(self.amine.zkteco_authorized_device_ids)
        self.a.run()
        self.a.connect()
        action = self.a.device.action_enroll_all_employees()
        self.a.run()
        self.assertEqual({pin: p['name'] for pin, p in self.a.people.items()},
                         {'1': 'KARIM SLIMANI', '7006': 'Samir Ould'})
        self.assertIn('Amine Haddad', action['params']['message'])

    def test_autoriser_attend_la_liste(self):
        with self._refused('liste'):
            self.samir.zkteco_authorized_device_ids = self.a.device
        self.assertFalse(self._written())
        self.a.connect()
        self.samir.zkteco_authorized_device_ids = self.a.device
        self.a.run()
        self.assertEqual(self.a.people['7006']['name'], 'Samir Ould')

    def test_enroler_attend_la_liste(self):
        with patch('odoo.addons.core_nats.services.nats_service.get_service', lambda: SERVICE), \
                self.assertRaisesRegex(UserError, 'liste'):
            self.env['zkteco.enroll.wizard'].create({
                'employee_id': self.samir.id, 'enroll_type': 'fp', 'device_id': self.a.device.id}).action_confirm()

    def test_pointeuse_vide(self):
        """Une pointeuse neuve répond aussitôt, parfois par une erreur : rien à attendre."""
        for serial, code in (('LISTE0000V', 0), ('LISTE0000W', -2)):
            machine = self.machine(serial, company_id=self.company.id, users_awaited=True)
            machine.announce()
            machine.confirm_users(code)
            self.samir.zkteco_authorized_device_ids += machine.device
            machine.run()
            self.assertEqual(machine.people['7006']['name'], 'Samir Ould')

    # ── La liste arrive ──────────────────────────────────────────────

    def test_reponse_avant_la_fin_de_la_liste(self):
        """La pointeuse annonce deux personnes et répond « OK » avant de les avoir données."""
        self.a.people['7006'] = {'name': 'NADIA CHERIF', 'card': '', 'bio': {}, 'photo': ''}
        self.a.announce()
        self.a.confirm_users()
        with self._refused('liste'):
            self.samir.zkteco_authorized_device_ids = self.a.device
        self.a.send_users()
        with self._refused('NADIA CHERIF'):
            self.samir.zkteco_authorized_device_ids = self.a.device

    def test_compte_faux(self):
        """Son compte de personnes peut être faux : on n'attend pas toujours."""
        self.a.device.user_count = 5
        self.a.connect()
        with self._refused('liste'):
            self.samir.zkteco_authorized_device_ids = self.a.device
        self.a.device.users_answered_at -= timedelta(minutes=10)
        self.samir.zkteco_authorized_device_ids = self.a.device
        self.assertFalse(self.a.device.users_awaited)

    def test_ordre_expire_n_est_pas_une_reponse(self):
        self.a.confirm_users(-9999)
        self.assertTrue(self.a.device.users_awaited)
        self.assertFalse(self.a.device.users_answered_at)

    def test_redemandee_si_rien_ne_vient(self):
        """La demande du bridge s'est perdue : Odoo la refait, une seule fois à la fois."""
        self.a.device.approved_date = fields.Datetime.now() - timedelta(hours=1)
        for _pass in range(2):
            self.env['zkteco.device']._zkteco_ask_missing_lists()
        self.assertEqual(self.orders('QUERY_USERS'), ['QUERY_USERS'])
        self.a.run()
        self.assertFalse(self.a.device.users_awaited)
        self.assertEqual(self._user('1').name_on_device, 'KARIM SLIMANI')
        self.env['zkteco.device']._zkteco_ask_missing_lists()
        self.assertEqual(len(self.orders('QUERY_USERS')), 1)

    # ── Autorisé, mais ce n'est pas lui ──────────────────────────────

    def test_autorise_mais_un_autre_nom(self):
        """L'autorisation est arrivée sans ordre (import, création) : le nom de la pointeuse décide."""
        self.amine.with_context(zkteco_commands_sent=True).zkteco_authorized_device_ids = self.a.device
        self.a.punch('1', MATIN)
        self.a.connect()
        self.assertEqual((self._user('1').state, self._user('1').employee_id.id), ('new', False))
        self.assertEqual((self._presences(self.amine), self._user('1').pending_attlog_count), (0, 1))

    def test_autorise_et_le_meme_nom(self):
        self.a.people['1']['name'] = 'HADDAD AMINE'
        self.amine.with_context(zkteco_commands_sent=True).zkteco_authorized_device_ids = self.a.device
        self.a.punch('1', MATIN)
        self.a.connect()
        self.assertEqual(self._user('1').employee_id, self.amine)
        self.assertEqual(self._presences(self.amine), 1)

    def test_pousser_tous_nom_deforme(self):
        """La pointeuse rend le nom abîmé : c'est Odoo qui l'a écrit, on sait qui c'est."""
        self.a.connect()
        self.a.device.action_enroll_all_employees()
        self.a.run()
        self.a.people['7006']['name'] = 'S?m?r ???'
        self.a.send_users()
        self.assertEqual(self._user('7006').employee_id, self.samir)

    # ── Les autres ordres qui ne visent qu'un numéro ─────────────────

    def test_supprimer_n_efface_que_l_employe(self):
        """« Supprimer » sur la fiche d'Amine (n° 1, sur aucune pointeuse) effaçait Karim, n° 1 sur A."""
        self.a.connect()
        self.amine.action_zkteco_remove()
        self.a.run()
        self.assertEqual(self.a.people['1']['name'], 'KARIM SLIMANI')
        with patch('odoo.addons.core_nats.services.nats_service.get_service', lambda: SERVICE), \
                self.assertRaisesRegex(UserError, 'KARIM SLIMANI'):
            self.env['zkteco.enroll.wizard'].create({
                'employee_id': self.amine.id, 'enroll_type': 'remove', 'all_devices': False,
                'device_ids': [(6, 0, self.a.device.ids)]}).action_confirm()
        self.assertFalse(self.orders('DELETE_USER'))

    def test_synchroniser_n_ecrit_que_l_employe(self):
        """« Sync données » sans pointeuse autorisée renommait Karim en Amine."""
        self.a.connect()
        self.amine.action_zkteco_sync()
        self.a.run()
        self.assertEqual(self.a.people['1']['name'], 'KARIM SLIMANI')

    def test_niveau_de_droit(self):
        self.amine.with_context(zkteco_commands_sent=True).zkteco_authorized_device_ids = self.a.device
        self.a.connect()
        self.amine.zkteco_privilege = '14'
        self.a.run()
        self.assertEqual(self.a.people['1']['name'], 'KARIM SLIMANI')
