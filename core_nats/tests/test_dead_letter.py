# -*- coding: utf-8 -*-
"""Messages en échec : relivraison avec délai croissant, puis mise à l'écart.

Un message qui échoue n'est jamais acquitté en silence ni rejoué sans fin :
- échec passager → relivré plus tard (délai qui double, plafonné) ;
- échec après MAX_DELIVER essais, ou message malformé → rangé dans
  « Messages en échec » puis acquitté (il ne bloque plus les suivants) ;
- s'il ne peut pas y être rangé (PostgreSQL arrêté) → laissé sur le bus.

PostgreSQL peut s'arrêter sans arrêter Odoo (un seul processus, le réglage par
défaut) : la lecture doit reprendre seule à son retour.
"""
import asyncio
import json
import time
from types import SimpleNamespace

import psycopg2
from nats.errors import TimeoutError as NatsTimeout

from odoo.tests.common import TransactionCase, tagged
from odoo.tools import mute_logger
from odoo.addons.core_nats.services import nats_service
from odoo.addons.core_nats.services.nats_service import NatsService


class _Msg:
    def __init__(self, data, delivered=1, subject='zkteco.ta.attendance.SN1'):
        self.data = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.subject = subject
        self.metadata = SimpleNamespace(num_delivered=delivered)
        self.acked = False
        self.nak_delay = None

    async def ack(self):
        self.acked = True

    async def nak(self, delay=None):
        self.nak_delay = delay


class _BaseArretee:
    """Registre dont PostgreSQL ne répond plus."""
    def cursor(self):
        raise psycopg2.OperationalError('connection refused')


class _Abonnement:
    """Consommateur simulé : rend les lots donnés, puis arrête le service."""
    def __init__(self, svc, *lots):
        self.svc, self.lots = svc, list(lots)

    async def fetch(self, _lot, timeout=None):
        if not self.lots:
            self.svc._running = False
            return []
        lot = self.lots.pop(0)
        if isinstance(lot, Exception):
            raise lot
        return lot


@tagged('post_install', '-at_install', 'core_nats')
class TestDeadLetter(TransactionCase):

    def _service(self, result):
        svc = NatsService('nats://test', None)
        svc.dead = []
        svc._dispatch = lambda subject, payload, pattern: result
        svc._dead_letter = lambda subject, data, reason, n: svc.dead.append((reason, n)) or True
        return svc

    def _handle(self, svc, msg):
        asyncio.run(svc._handle_js_msg('zkteco.ta.attendance.>', msg))

    def test_success_is_acked(self):
        svc, msg = self._service((True, None)), _Msg({'a': 1})
        self._handle(svc, msg)
        self.assertTrue(msg.acked)
        self.assertFalse(svc.dead)

    def test_failure_is_redelivered_later_with_growing_delay(self):
        svc, msg = self._service((False, None)), _Msg({'a': 1}, delivered=3)
        self._handle(svc, msg)
        self.assertFalse(msg.acked)
        self.assertEqual(msg.nak_delay, 8)

    def test_too_many_failures_go_to_dead_letters(self):
        svc = self._service((False, None))
        msg = _Msg({'a': 1}, delivered=nats_service.MAX_DELIVER)
        self._handle(svc, msg)
        self.assertTrue(msg.acked, "acquitté pour ne plus bloquer les suivants")
        self.assertEqual(len(svc.dead), 1)

    def test_non_range_donc_non_acquitte(self):
        """Ni traité ni rangé (PostgreSQL arrêté) : le bus le garde et le relivre."""
        for data, resultat in (({'a': 1}, (False, None)), ({'a': 1}, (False, 'refusé')), (b'{', (True, None))):
            svc = self._service(resultat)
            svc._dead_letter = lambda *a: False
            msg = _Msg(data, delivered=nats_service.MAX_DELIVER + 30)
            self._handle(svc, msg)
            self.assertFalse(msg.acked)
            self.assertTrue(0 < msg.nak_delay <= 60, "relivré peu après le retour de PostgreSQL")

    def test_rangement_dit_s_il_a_reussi(self):
        with mute_logger('odoo.addons.core_nats.services.nats_service'):
            self.assertIs(NatsService('nats://test', _BaseArretee())._dead_letter('s', b'{}', 'r', 1), False)
        self.registry_enter_test_mode()
        svc = NatsService('nats://test', self.registry)
        # PostgreSQL refuse l'octet nul : le message serait relivré sans fin.
        self.assertIs(svc._dead_letter('essai.nul', b'{"a": "\x00"}', 'r', 1), True)
        self.assertTrue(self.env['nats.dead.letter'].search([('subject', '=', 'essai.nul')]))

    def test_postgresql_arrete_n_arrete_pas_la_lecture(self):
        """Après 30 s de calme, le compteur de messages est écrit en base juste
        après le message : son échec arrêtait la lecture jusqu'au redémarrage."""
        svc = NatsService('nats://test', _BaseArretee())
        svc._handlers = {'zkteco.ta.attendance.>': ['fake.model']}
        svc._running = True
        lots = [[_Msg({'n': 1})], [_Msg({'n': 2})]]
        svc._subs['zkteco.ta.attendance.>'] = sub = _Abonnement(svc, *lots)
        with mute_logger('odoo.addons.core_nats.services.nats_service'):
            asyncio.run(svc._pull_loop('zkteco.ta.attendance.>', sub))
        for (msg,) in lots:
            self.assertFalse(msg.acked)
            self.assertEqual(msg.nak_delay, 2, "rendu au bus, qui le relivre")
        self.assertEqual(svc._stat_delta['zkteco.ta.attendance.>'], 2, "compteur reporté, pas perdu")

    def test_erreur_imprevue_n_arrete_pas_la_lecture(self):
        svc = self._service((True, None))
        svc._running = True
        casse, suivant = _Msg({'n': 1}), _Msg({'n': 2})

        async def ack_impossible():
            raise RuntimeError('connexion au bus perdue')
        casse.ack = ack_impossible
        svc._subs['s'] = sub = _Abonnement(svc, [casse, suivant])
        with mute_logger('odoo.addons.core_nats.services.nats_service'):
            asyncio.run(svc._pull_loop('s', sub))
        self.assertTrue(suivant.acked)

    def test_attente_vide_n_est_pas_une_coupure(self):
        """Rien à lire : nats-py lève sa propre erreur ou, en 2.15, celle d'asyncio (D86)."""
        svc = self._service((True, None))
        svc._running = True
        msg = _Msg({'n': 1})
        svc._subs['s'] = sub = _Abonnement(svc, asyncio.TimeoutError(), NatsTimeout(), [msg])
        debut = time.monotonic()
        with self.assertNoLogs('odoo.addons.core_nats.services.nats_service', 'WARNING'):
            asyncio.run(svc._pull_loop('s', sub))
        self.assertTrue(msg.acked)
        self.assertLess(time.monotonic() - debut, 1, 'aucune pause : le message suivant est lu aussitôt')

    def test_malformed_message_is_set_aside_at_once(self):
        svc, msg = self._service((True, None)), _Msg(b'{pas du json', delivered=1)
        self._handle(svc, msg)
        self.assertTrue(msg.acked)
        self.assertIn('illisible', svc.dead[0][0])

    def test_schema_refusal_is_poison(self):
        svc = self._service((False, 'Champ obligatoire manquant : UserID'))
        msg = _Msg({'SerialNumber': 'SN1'}, delivered=1)
        self._handle(svc, msg)
        self.assertTrue(msg.acked)
        self.assertIn('UserID', svc.dead[0][0])

    def test_handler_schema_validation(self):
        handler = self.env['zkteco.ta.handler'] if 'zkteco.ta.handler' in self.env else None
        if handler is None:
            self.skipTest('connecteur ZKTeco non installé')
        self.assertTrue(handler._nats_validate('zkteco.ta.attendance.SN1', {'SerialNumber': 'SN1'}))
        self.assertIsNone(handler._nats_validate('zkteco.ta.attendance.SN1', {
            'SerialNumber': 'SN1', 'UserID': '12', 'Timestamp': '2026-10-05T08:00:00+01:00'}))

    def test_dead_letter_replay(self):
        letter = self.env['nats.dead.letter'].create({
            'subject': 'zkteco.ta.unknown.SN1', 'payload': '{"a": 1}', 'reason': 'test'})
        letter.action_replay()
        self.assertEqual(letter.state, 'new')
        self.assertTrue(letter.last_error)
