"""Terminaux de contrôle d'accès (A&C) : jamais traités comme des pointeuses.

Rejoue le cas du 29/11/2026 : une SpeedFace-V3L[QR] passée en firmware A&C
apparaissait « en attente » parmi les pointeuses, et l'approuver lui aurait
envoyé les commandes d'une pointeuse (INFO, utilisateurs, fuseau…).
"""
from unittest import mock

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

SN = 'ACTEST0000001'  # fictif : la base de test peut contenir le vrai terminal
# Fiche publiée par le bridge sur zkteco.ac.device.<sn> après l'envoi des
# options du terminal (corps réel).
FICHE_AC = {
    'SerialNumber': SN, 'DeviceType': 'acc', 'DeviceName': 'SpeedFace-V3L[QR]',
    'MAC': '00:17:61:05:d7:e6', 'FWVersion': 'ZMM510-NF24VB-Ver1.3.13',
    'IPAddress': '192.168.2.84', 'UserCount': '1',
}


@tagged('post_install', '-at_install', 'terminal_acces')
class TestTerminalAcces(TransactionCase):

    def _annoncer(self, payload=FICHE_AC, sn=SN):
        self.env['zkteco.ac.handler'].handle_nats_event('zkteco.ac.device.' + sn, dict(payload))
        return self.env['zkteco.device'].search([('serial_number', '=', sn)])

    def test_annonce_cree_un_terminal_en_attente(self):
        dev = self._annoncer()
        self.assertEqual(len(dev), 1)
        self.assertEqual(dev.device_kind, 'ac')
        self.assertEqual(dev.state, 'pending')
        self.assertEqual(dev.mac_address, '00:17:61:05:d7:e6')
        self.assertEqual(dev.device_name, 'SpeedFace-V3L[QR]')

    def test_ancienne_annonce_sans_numero_de_serie(self):
        """Bridges d'avant le 29/11 : pas de SerialNumber, on le lit dans le sujet."""
        dev = self._annoncer({'firmware': 'ZMM510', 'device_type': 'acc'})
        self.assertEqual(dev.device_kind, 'ac')

    def test_pointeuse_passee_en_acces_change_de_type(self):
        """La fiche « en attente » créée quand le terminal était vu comme une
        pointeuse devient un terminal d'accès — pas de doublon."""
        self.env['zkteco.ta.handler'].handle_nats_event(
            'zkteco.ta.device.' + SN, {'SerialNumber': SN})
        self.assertEqual(self.env['zkteco.device'].search([('serial_number', '=', SN)]).device_kind, 'ta')
        dev = self._annoncer()
        self.assertEqual(len(dev), 1)
        self.assertEqual(dev.device_kind, 'ac')
        # Et retour en firmware pointeuse.
        self.env['zkteco.ta.handler'].handle_nats_event(
            'zkteco.ta.device.' + SN, {'SerialNumber': SN})
        self.assertEqual(dev.device_kind, 'ta')

    def test_absent_des_pointeuses(self):
        dev = self._annoncer()
        for xmlid in ('zkteco_connector.action_zkteco_device',
                      'zkteco_connector.action_zkteco_device_pending'):
            action = self.env.ref(xmlid)
            domain = eval(action.domain)  # noqa: S307 — domaine statique du module
            self.assertNotIn(dev, self.env['zkteco.device'].search(domain), xmlid)

    def test_aucune_commande_de_pointeuse(self):
        dev = self._annoncer()
        logs = self.env['zkteco.device.cmd.log']
        avant = logs.search_count([('device_id', '=', dev.id)])
        dev._send_command('DATA UPDATE USERINFO PIN=1', soft=True)  # synchro RH : ignorée
        with self.assertRaises(UserError):
            dev._send_command('INFO')  # action opérateur : refus explicite
        self.assertEqual(logs.search_count([('device_id', '=', dev.id)]), avant)

    def test_pas_propose_aux_employes(self):
        dev = self._annoncer()
        dev.state = 'approved'
        emp = self.env['hr.employee'].create({'name': 'Salarié accès'})
        self.assertNotIn(dev, emp.zkteco_available_device_ids)

    def test_approbation_sans_commande_de_pointeuse(self):
        dev = self._annoncer()
        sent, intents = [], []
        svc = mock.MagicMock(is_running=True)
        with mock.patch('odoo.addons.core_nats.services.nats_service.get_service', return_value=svc), \
                mock.patch.object(type(dev), '_send_command', lambda self, cmd, soft=False: sent.append(cmd)), \
                mock.patch.object(type(dev), '_license_publish',
                                  lambda self, action, payload: intents.append((action, payload))):
            wiz = self.env['zkteco.approve.wizard'].create({'device_id': dev.id})
            wiz.action_approve()
        self.assertEqual(sent, [], "aucune commande de pointeuse à l'approbation d'un terminal A&C")
        self.assertEqual(intents, [('approve', {'mac': '00:17:61:05:d7:e6', 'sn': SN})],
                         "la place de licence est demandée au bridge comme pour une pointeuse")
