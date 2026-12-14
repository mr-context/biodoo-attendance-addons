# -*- coding: utf-8 -*-
"""Questions avec réponse (_nats_responders) : la méthode du module répond, toute
panne rend {'error': …} au lieu de laisser l'appelant sans réponse."""
import json

from odoo.tests.common import TransactionCase, tagged
from odoo.addons.core_nats.services import nats_service


@tagged('post_install', '-at_install', 'core_nats')
class TestResponder(TransactionCase):

    def setUp(self):
        super().setUp()
        self.svc = nats_service.NatsService('nats://127.0.0.1:1', self.env.registry)
        self.avant = dict(nats_service._responder_registry)
        self.addCleanup(self._restaurer)

    def _restaurer(self):
        nats_service._responder_registry.clear()
        nats_service._responder_registry.update(self.avant)

    def _ask(self, subject, payload):
        return self.svc._answer(subject, json.dumps(payload).encode())

    def test_sujet_sans_repondeur(self):
        self.assertEqual(self._ask('test.inconnu', {}), {'error': 'no responder'})

    def test_reponse_et_erreurs(self):
        nats_service.register_responder('test.ok', 'nats.handler', '_nats_validate')
        # _nats_validate rend None (pas un dict) : réponse refusée, pas d'exception.
        self.assertEqual(self._ask('test.ok', {'a': 1}), {'error': 'invalid reply'})
        nats_service.register_responder('test.absente', 'nats.handler', 'methode_absente')
        self.assertIn('error', self._ask('test.absente', {}))
        self.assertEqual(self.svc._answer('test.ok', b'pas du json'), {'error': 'invalid json'})
