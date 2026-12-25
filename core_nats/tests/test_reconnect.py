# -*- coding: utf-8 -*-
"""Abonnements NATS à la reconnexion : un seul abonnement vivant par sujet.

Le serveur NATS est embarqué dans le bridge : chaque redémarrage du bridge
(mise à jour, coupure de courant) fait vivre une reconnexion à Odoo. nats-py
restaure alors de lui-même les abonnements de la connexion ; ces tests figent
que le service ne se réabonne pas par-dessus (chaque message serait traité deux
fois) et qu'un sujet couvert par un flux finit toujours en JetStream.

Aucun serveur NATS ni base de données : le client est simulé, avec la seule
règle du vrai serveur qui compte ici — un consommateur durable déjà lié à un
abonnement refuse le suivant.
"""
import asyncio
from types import SimpleNamespace

try:  # sous Odoo
    from odoo.tests.common import BaseCase, tagged
    from odoo.addons.core_nats.services.nats_service import NatsService
except ImportError:  # exécution autonome : python -m unittest tests/test_reconnect.py
    import importlib.util
    import os
    import unittest

    BaseCase = unittest.TestCase

    def tagged(*_tags):
        return lambda cls: cls

    _spec = importlib.util.spec_from_file_location(
        'nats_service',
        os.path.join(os.path.dirname(__file__), '..', 'services', 'nats_service.py'),
    )
    _mod = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_mod)
    NatsService = _mod.NatsService


class _FakeSub:
    def __init__(self, registry, subject, kind):
        self.subject, self.kind, self.active = subject, kind, True
        registry.append(self)

    async def unsubscribe(self, *_args):
        self.active = False


class _FakeJS:
    """JetStream simulé : consommateur durable en mode pull (comme le service)."""
    def __init__(self, nc):
        self._nc = nc

    async def pull_subscribe(self, subject, durable=None, stream=None, config=None):
        if not self._nc.js_ready or subject not in self._nc.stream_subjects:
            raise RuntimeError('no stream matches subject')
        if any(s.active and s.kind == 'js' and s.subject == subject for s in self._nc.subs):
            raise RuntimeError('consumer is already bound to a subscription')
        return _FakeSub(self._nc.subs, subject, 'js')

    async def find_stream_name_by_subject(self, subject):
        from nats.js.errors import NotFoundError
        if not self._nc.js_ready or subject not in self._nc.stream_subjects:
            raise NotFoundError()
        return 'TA_EVENTS'

    async def consumer_info(self, stream, durable):
        from nats.js.errors import NotFoundError
        raise NotFoundError()

    async def delete_consumer(self, stream, durable):
        from nats.js.errors import NotFoundError
        raise NotFoundError()


class _FakeNC:
    """Client NATS simulé. Les abonnements restent vivants d'une « reconnexion »
    à l'autre : c'est exactement ce que fait nats-py en les restaurant."""
    is_closed = False

    def __init__(self, stream_subjects):
        self.stream_subjects = set(stream_subjects)
        self.js_ready = True
        self.subs = []

    def jetstream(self):
        return _FakeJS(self)

    async def subscribe(self, subject, cb=None, queue=''):
        return _FakeSub(self.subs, subject, 'core')

    def active(self, subject):
        return sorted(s.kind for s in self.subs if s.active and s.subject == subject)


class _NoDatabase:
    def cursor(self):
        raise RuntimeError('pas de base dans ce test')


JS_SUBJECT = 'zkteco.ta.device.>'      # couvert par un flux JetStream
CORE_SUBJECT = 'zkteco.ta.bridge.online'  # sujet core, sans flux


@tagged('post_install', '-at_install')
class TestNatsReconnect(BaseCase):

    def _service(self):
        nc = _FakeNC(stream_subjects=[JS_SUBJECT])
        svc = NatsService('nats://test', _NoDatabase())
        svc._nc, svc._js, svc._connected = nc, nc.jetstream(), True
        svc._handlers = {JS_SUBJECT: ['fake.model'], CORE_SUBJECT: ['fake.model']}
        return svc, nc

    def _run(self, *coros):
        async def _all():
            for coro in coros:
                await coro
        asyncio.run(_all())

    def _subscribe_all(self, svc):
        return [svc._subscribe(s) for s in list(svc._handlers)]

    def test_reconnect_keeps_one_subscription_per_subject(self):
        svc, nc = self._service()
        self._run(*self._subscribe_all(svc))
        self.assertEqual(nc.active(JS_SUBJECT), ['js'])
        self.assertEqual(nc.active(CORE_SUBJECT), ['core'])

        for _ in range(3):  # trois redémarrages du bridge d'affilée
            self._run(svc._on_reconnected())

        self.assertEqual(nc.active(JS_SUBJECT), ['js'],
                         "le sujet JetStream doit rester en JetStream, une seule fois")
        self.assertEqual(nc.active(CORE_SUBJECT), ['core'],
                         "le sujet core ne doit pas être abonné une seconde fois")
        self.assertEqual(svc._subscribed_as_js, {JS_SUBJECT})

    def test_jetstream_not_ready_falls_back_then_upgrades(self):
        svc, nc = self._service()
        self._run(*self._subscribe_all(svc))

        nc.js_ready = False  # serveur tout juste relancé : flux pas encore chargés
        self._run(svc._on_reconnected())
        self.assertEqual(nc.active(JS_SUBJECT), ['core'],
                         "sans JetStream, repli en core — une seule fois")
        self.assertEqual(svc._subscribed_as_js, set())

        self._run(svc._upgrade_core_subscriptions())  # toujours pas prêt
        self.assertEqual(nc.active(JS_SUBJECT), ['core'],
                         "un rattrapage qui échoue laisse l'abonnement core intact")

        nc.js_ready = True
        self._run(svc._upgrade_core_subscriptions())
        self.assertEqual(nc.active(JS_SUBJECT), ['js'],
                         "dès que le flux existe, le sujet repasse en JetStream")
        self.assertEqual(svc._subscribed_as_js, {JS_SUBJECT})

    def test_upgrade_leaves_core_only_subjects_alone(self):
        svc, nc = self._service()
        self._run(*self._subscribe_all(svc))
        core_sub = svc._subs[CORE_SUBJECT]

        self._run(svc._upgrade_core_subscriptions())

        self.assertIs(svc._subs[CORE_SUBJECT], core_sub)
        self.assertEqual(nc.active(CORE_SUBJECT), ['core'])

    def test_replay_does_not_leave_the_old_subscription(self):
        svc, nc = self._service()
        self._run(*self._subscribe_all(svc))

        self._run(svc._unsubscribe(JS_SUBJECT), svc._subscribe(JS_SUBJECT))

        self.assertEqual(nc.active(JS_SUBJECT), ['js'])


class _LegacyJS(_FakeJS):
    """Un ancien consommateur push existe, il avait acquitté jusqu'au message 41."""
    configs = []

    async def consumer_info(self, stream, durable):
        from types import SimpleNamespace
        if durable.startswith('odoo-pull-'):   # le nouveau n'existe pas encore
            return await super().consumer_info(stream, durable)
        return SimpleNamespace(ack_floor=SimpleNamespace(stream_seq=41))

    async def delete_consumer(self, stream, durable):
        return True

    async def pull_subscribe(self, subject, durable=None, stream=None, config=None):
        _LegacyJS.configs.append(config)
        return await super().pull_subscribe(subject, durable=durable, stream=stream, config=config)


@tagged('post_install', '-at_install')
class TestLegacyConsumerHandover(BaseCase):

    def test_new_consumer_resumes_after_legacy_ack_floor(self):
        nc = _FakeNC(stream_subjects=[JS_SUBJECT])
        svc = NatsService('nats://test', _NoDatabase())
        svc._nc, svc._js, svc._connected = nc, _LegacyJS(nc), True
        svc._handlers = {JS_SUBJECT: ['fake.model']}
        _LegacyJS.configs.clear()
        asyncio.run(svc._subscribe(JS_SUBJECT))
        cfg = _LegacyJS.configs[0]
        self.assertEqual(cfg.opt_start_seq, 42, "pas de rejeu de tout le flux")


class _AncienneLimite(_FakeJS):
    """Le consommateur existe déjà, créé par une version qui bornait les essais."""
    maj = []

    async def consumer_info(self, stream, durable):
        from types import SimpleNamespace
        from nats.js.api import ConsumerConfig
        if not durable.startswith('odoo-pull-'):
            return await super().consumer_info(stream, durable)
        return SimpleNamespace(config=ConsumerConfig(
            durable_name=durable, opt_start_seq=42, max_deliver=8, filter_subject=JS_SUBJECT))

    async def add_consumer(self, stream, config=None):
        _AncienneLimite.maj.append((stream, config))


@tagged('post_install', '-at_install')
class TestEssaisSansLimite(BaseCase):
    """Le bus cesse de relivrer après max_deliver essais : un message que Odoo n'a
    pu ni traiter ni ranger y resterait sans jamais revenir."""

    def _abonner(self, js):
        nc = _FakeNC(stream_subjects=[JS_SUBJECT])
        svc = NatsService('nats://test', _NoDatabase())
        svc._nc, svc._js, svc._connected = nc, js(nc), True
        svc._handlers = {JS_SUBJECT: ['fake.model']}
        asyncio.run(svc._subscribe(JS_SUBJECT))
        self.assertEqual(nc.active(JS_SUBJECT), ['js'])

    def test_consommateur_neuf(self):
        _LegacyJS.configs.clear()
        self._abonner(_LegacyJS)
        self.assertEqual(_LegacyJS.configs[0].max_deliver, -1)

    def test_consommateur_existant(self):
        _AncienneLimite.maj.clear()
        self._abonner(_AncienneLimite)
        [(stream, cfg)] = _AncienneLimite.maj
        self.assertEqual((stream, cfg.max_deliver, cfg.opt_start_seq), ('TA_EVENTS', -1, 42),
                         "seule la limite change : le reste refuserait la mise à jour")


class TestNonLus(BaseCase):
    """Combien de messages Odoo n'a pas encore traités : en attente, et en cours."""

    def _service(self, js):
        svc = NatsService('nats://test', _NoDatabase())
        svc._js = js
        return svc

    def test_en_attente_et_en_cours(self):
        class _JS:
            async def find_stream_name_by_subject(self, subject):
                return 'TA_EVENTS'

            async def consumer_info(self, stream, durable):
                assert (stream, durable) == ('TA_EVENTS', NatsService._durable_name(JS_SUBJECT))
                return SimpleNamespace(num_pending=3, num_ack_pending=2)
        self.assertEqual(asyncio.run(self._service(_JS())._non_lus(JS_SUBJECT)), 5)

    def test_inconnu_quand_on_ne_peut_pas_demander(self):
        """None, surtout pas zéro : l'appelant en conclurait que tout est lu."""
        self.assertIsNone(self._service(None).non_lus(JS_SUBJECT))
