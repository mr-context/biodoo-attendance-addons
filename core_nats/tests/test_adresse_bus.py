# -*- coding: utf-8 -*-
"""Adresse et jeton du bus : l'environnement (conteneurs), puis odoo.conf,
puis la fiche. Sans rien, une installation Windows/Linux garde localhost."""
import os
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged
from odoo.tools import config


@tagged('post_install', '-at_install')
class TestAdresseBus(TransactionCase):

    def setUp(self):
        super().setUp()
        self.server = self.env['nats.server'].create({'name': 'Bus', 'url': 'nats://localhost:4222',
                                                      'auto_start': False})
        env = {k: v for k, v in os.environ.items() if k not in ('BIODOO_NATS_URL', 'BIODOO_NATS_TOKEN')}
        p = patch.dict(os.environ, env, clear=True)
        p.start(); self.addCleanup(p.stop)
        q = patch.dict(config.options, {'nats_url': None, 'nats_token': None})
        q.start(); self.addCleanup(q.stop)

    def test_installation_classique_garde_la_fiche(self):
        self.assertEqual(self.server._effective_url(), 'nats://localhost:4222')
        self.assertIsNone(self.server._effective_token())

    def test_odoo_conf_puis_environnement(self):
        config.options['nats_url'] = 'nats://bus-conf:4222'
        config.options['nats_token'] = 'jeton-conf'
        self.assertEqual(self.server._effective_url(), 'nats://bus-conf:4222')
        self.assertEqual(self.server._effective_token(), 'jeton-conf')
        os.environ['BIODOO_NATS_URL'] = 'nats://bridge-clienta:4222'
        os.environ['BIODOO_NATS_TOKEN'] = 'jeton-env'
        self.assertEqual(self.server._effective_url(), 'nats://bridge-clienta:4222')
        self.assertEqual(self.server._effective_token(), 'jeton-env')
        self.server.invalidate_recordset(['effective_url'])
        self.assertEqual(self.server.effective_url, 'nats://bridge-clienta:4222')

    def test_jeton_de_la_fiche_avant_odoo_conf(self):
        config.options['nats_token'] = 'jeton-conf'
        self.server.sudo().auth_token = 'jeton-fiche'
        self.assertEqual(self.server._effective_token(), 'jeton-fiche')
