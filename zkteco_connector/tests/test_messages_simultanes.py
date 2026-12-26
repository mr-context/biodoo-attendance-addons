"""D27 : une personne inconnue arrive avec son pointage. Deux messages traités en même
temps créaient sa fiche : « duplicate key » en rouge dans le journal."""
from odoo import SUPERUSER_ID, api
from odoo.exceptions import ConcurrencyError
from odoo.tests import TransactionCase, tagged

from odoo.addons.core_nats.services.nats_service import NatsService

PIN = '98801'


@tagged('post_install', '-at_install', 'zkteco_simultane')
class TestMessagesSimultanes(TransactionCase):

    def setUp(self):
        super().setUp()
        # De vraies transactions : ce que la première enregistre, la seconde ne le voit pas.
        with self.registry.cursor() as cr:
            self.device_id = api.Environment(cr, SUPERUSER_ID, {})['zkteco.device'].create({
                'serial_number': 'SIMULTANE1', 'state': 'approved', 'device_kind': 'ta'}).id
        self.addCleanup(self._clean)

    def _clean(self):
        with self.registry.cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            env['zkteco.device.attlog'].search([('device_id', '=', self.device_id)]).unlink()
            env['zkteco.device'].browse(self.device_id).unlink()

    def _during(self, first, second):
        """`second` a déjà commencé quand `first` enregistre."""
        with self.registry.cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            self.assertFalse(env['zkteco.device.user'].search([('device_id', '=', self.device_id)]))
            with self.registry.cursor() as other:
                first(api.Environment(other, SUPERUSER_ID, {}))
            try:
                with self.assertNoLogs(level='ERROR'):
                    second(env)
            finally:
                cr.rollback()

    def test_la_seconde_transaction_recommence_sans_erreur_au_journal(self):
        def create(env):
            env['zkteco.device.user']._upsert('SIMULTANE1', PIN, 'N.SAADI', 0, '')

        def punch(env):
            with self.assertRaises(ConcurrencyError):
                env['zkteco.device.user']._upsert('SIMULTANE1', PIN, on_device=False)
        self._during(create, punch)

    def test_deux_fois_la_meme_empreinte(self):
        def finger(env):
            env['zkteco.device.biodata']._upsert('SIMULTANE1', PIN, 1, 6, 'QUJD', True, 0)

        with self.registry.cursor() as cr:
            api.Environment(cr, SUPERUSER_ID, {})['zkteco.device.user']._upsert('SIMULTANE1', PIN)
        with self.registry.cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            self.assertFalse(env['zkteco.device.biodata'].search([('device_user_id.pin', '=', PIN)]))
            with self.registry.cursor() as other:
                finger(api.Environment(other, SUPERUSER_ID, {}))
            with self.assertNoLogs(level='ERROR'), self.assertRaises(ConcurrencyError):
                finger(env)
            cr.rollback()

    def test_le_bus_recommence_le_message(self):
        """Le pointage est bien enregistré au second essai, sans attendre une relivraison."""
        service = NatsService('nats://test', self.registry)
        service._handlers = {'zkteco.ta.attendance.>': ['zkteco.ta.handler']}
        Users = type(self.env['zkteco.device.user'])
        original, tries = Users._upsert, []

        def upsert(records, *args, **kwargs):
            tries.append(args)
            if len(tries) == 1:
                with self.registry.cursor() as other:
                    original(api.Environment(other, SUPERUSER_ID, {})['zkteco.device.user'],
                             'SIMULTANE1', PIN, 'N.SAADI', 0, '')
            return original(records, *args, **kwargs)
        self.patch(Users, '_upsert', upsert)
        with self.assertNoLogs(level='ERROR'):
            done = service._dispatch('zkteco.ta.attendance.SIMULTANE1', {
                'SerialNumber': 'SIMULTANE1', 'UserID': PIN, 'Timestamp': '2026-10-05T07:58:00Z',
                'Status': 0, 'VerifyMode': '1'}, 'zkteco.ta.attendance.>')
        self.assertEqual((done, len(tries)), ((True, None), 2))
        with self.registry.cursor() as cr:
            user = api.Environment(cr, SUPERUSER_ID, {})['zkteco.device.user'].search(
                [('device_id', '=', self.device_id)])
            self.assertEqual((user.name_on_device, user.pending_attlog_count), ('N.SAADI', 1))
