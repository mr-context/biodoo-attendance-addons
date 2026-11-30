"""Présence annoncée par le bridge : bascule immédiate en ligne / hors ligne,
sans attendre le cron (qui reste le filet de sécurité)."""
from datetime import datetime, timedelta

from odoo import fields
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestPresence(TransactionCase):

    def setUp(self):
        super().setUp()
        self.ta = self.env['zkteco.device'].create({'serial_number': 'PRESTA0001', 'state': 'approved',
                                                    'last_seen': fields.Datetime.now()})
        self.ac = self.env['zkteco.device'].create({'serial_number': 'PRESAC0001', 'state': 'approved',
                                                    'device_kind': 'ac', 'last_seen': fields.Datetime.now()})

    def _evt(self, famille, sn, online, at):
        handler = self.env['zkteco.%s.handler' % famille]
        handler.handle_nats_event('zkteco.%s.presence.%s' % (famille, sn),
                                  {'SerialNumber': sn, 'Online': online, 'At': at, 'Kind': famille})

    @staticmethod
    def _iso(dt):
        return dt.strftime('%Y-%m-%dT%H:%M:%SZ')

    def test_hors_ligne_puis_retour(self):
        maintenant = fields.Datetime.now()
        self._evt('ac', 'PRESAC0001', False, self._iso(maintenant))
        self.assertEqual(self.ac.state, 'offline')
        self._evt('ac', 'PRESAC0001', True, self._iso(maintenant + timedelta(seconds=40)))
        self.assertEqual(self.ac.state, 'approved')
        self.assertEqual(self.ac.last_seen, (maintenant + timedelta(seconds=40)).replace(microsecond=0))

    def test_pointeuse_hors_ligne(self):
        self._evt('ta', 'PRESTA0001', False, self._iso(fields.Datetime.now()))
        self.assertEqual(self.ta.state, 'offline')

    def test_annonce_perimee_ignoree(self):
        """Un contact plus récent est déjà enregistré : l'annonce « hors ligne »
        (dernier contact il y a 10 min) ne fait pas tomber le terminal."""
        self._evt('ac', 'PRESAC0001', False, self._iso(fields.Datetime.now() - timedelta(minutes=10)))
        self.assertEqual(self.ac.state, 'approved')

    def test_terminal_en_attente_ou_inconnu(self):
        self.ac.state = 'pending'
        self._evt('ac', 'PRESAC0001', True, self._iso(fields.Datetime.now()))
        self.assertEqual(self.ac.state, 'pending', "jamais d'approbation par la présence")
        self._evt('ac', 'INCONNU0001', True, self._iso(fields.Datetime.now()))
        self.assertFalse(self.env['zkteco.device'].search([('serial_number', '=', 'INCONNU0001')]))

    def test_date_illisible(self):
        self._evt('ac', 'PRESAC0001', False, 'pas une date')
        self.assertEqual(self.ac.state, 'offline')
