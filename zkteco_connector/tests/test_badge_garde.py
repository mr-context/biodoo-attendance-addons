"""D22 : ce qu'Odoo ne sait pas ne doit rien effacer. Un pointage ne donne qu'un
numéro ; il remettait à zéro le badge et le droit d'administrateur de la personne."""
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged

from ..models.zkteco_device import ZktecoDevice

BADGE = '0012345678'


@tagged('post_install', '-at_install', 'zkteco_badge')
class TestBadgeGarde(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.a, cls.b = cls.env['zkteco.device'].create([
            {'serial_number': 'BADGE000%s' % n, 'custom_name': 'Pointeuse %s' % n, 'state': 'approved',
             'device_kind': 'ta'} for n in 'AB'])
        cls.handler = cls.env['zkteco.ta.handler']

    def setUp(self):
        super().setUp()
        self.sent = []
        self.startPatcher(patch.object(
            ZktecoDevice, '_send_command',
            lambda device, cmd, soft=False: self.sent.append((device.custom_name[-1], cmd))))

    def _userinfo(self, device, pin, **values):
        self.handler._process_userinfo('userinfo', {
            'SerialNumber': device.serial_number, 'PIN': pin, 'Name': 'N.SAADI', 'Privilege': 14, 'Card': BADGE,
            **values})
        return self._user(device, pin)

    def _user(self, device, pin):
        return self.env['zkteco.device.user'].search([('device_id', '=', device.id), ('pin', '=', pin)])

    def _attached(self, device, pin, employee):
        """La personne envoyée par la pointeuse, une fois rattachée par le RH."""
        user = self._userinfo(device, pin)
        user._do_map(employee)
        return user

    def _punch(self, device, pin):
        self.handler._process_attendance('attendance', {
            'SerialNumber': device.serial_number, 'UserID': pin, 'Timestamp': '2026-10-05T07:58:00Z',
            'Status': 0, 'VerifyMode': '4'})

    def _enroll_user_commands(self):
        return [(name, cmd) for name, cmd in self.sent if cmd.startswith('ENROLL_USER')]

    def test_premier_pointage_d_un_inconnu(self):
        user = self._userinfo(self.a, '98701')
        self._punch(self.a, '98701')
        self.assertEqual((user.card, user.privilege, user.name_on_device), (BADGE, 14, 'N.SAADI'))
        self.assertEqual(user.pending_attlog_count, 1)

    def test_pointage_d_un_numero_jamais_vu(self):
        self._punch(self.a, '98702')
        self.assertEqual(self._user(self.a, '98702').state, 'new')

    def test_la_pointeuse_reste_maitre_de_ce_qu_elle_dit(self):
        """Badge retiré, droit rendu sur la pointeuse : Odoo le suit."""
        self._userinfo(self.a, '98703')
        user = self._userinfo(self.a, '98703', Card='', Privilege=0)
        self.assertEqual((user.card, user.privilege), ('', 0))

    def test_le_badge_n_est_pas_efface_de_la_pointeuse(self):
        """La pointeuse prend ce qu'on lui envoie : une carte vide efface le badge."""
        employee = self.env['hr.employee'].create({'name': 'Nadir Saadi', 'zkteco_pin': '98704'})
        user = self._attached(self.a, '98704', employee)
        employee.with_context(zkteco_commands_sent=True).zkteco_authorized_device_ids = self.a
        for change in (employee.action_zkteco_sync, lambda: employee.write({'zkteco_privilege': '2'})):
            self.sent.clear()
            change()
            [(name, cmd)] = self._enroll_user_commands()
            self.assertEqual(name, 'A')
            self.assertIn('CARD=%s ' % BADGE, cmd)
            self.assertEqual(user.card, BADGE)

    def test_nouvelle_pointeuse_recoit_le_badge(self):
        employee = self.env['hr.employee'].create({'name': 'Nadir Saadi', 'zkteco_pin': '98705'})
        self._attached(self.a, '98705', employee)
        self.sent.clear()
        employee.zkteco_authorized_device_ids = self.b
        self.assertIn(('B', 'ENROLL_USER PIN=98705 PRI=0 CARD=%s NAME=Nadir Saadi' % BADGE), self.sent)
