"""D91 : une erreur au milieu d'un message ne laisse rien d'à moitié écrit. Le pointage brut
reste, la journée se refait dès que la cause est réglée, et l'administrateur voit le message.

Vu en vrai : le calcul des heures sup. échouait à chaque sortie, l'erreur était avalée, le
message acquitté et la moitié du travail enregistrée."""
import asyncio
import json
from datetime import datetime, timedelta
from types import SimpleNamespace

from odoo import fields
from odoo.exceptions import ConcurrencyError, UserError
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger

from odoo.addons.core_nats.services.nats_service import NatsService

SN = 'ECHEC1'
JOURNAUX = ('odoo.addons.core_nats.services.nats_service', 'odoo.addons.core_nats.models.nats_handler',
            'odoo.addons.zkteco_connector.models.zkteco_ta_handler',
            'odoo.addons.zkteco_connector.models.zkteco_device_attlog')


class _Msg:
    def __init__(self, subject, payload):
        self.subject, self.data = subject, json.dumps(payload).encode()
        self.metadata = SimpleNamespace(num_delivered=1)
        self.answer = None

    async def ack(self):
        self.answer = 'acquitté'

    async def nak(self, delay=None):
        self.answer = 'relivré'


@tagged('post_install', '-at_install', 'zkteco_echec')
class TestMessageEnEchec(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.device = cls.env['zkteco.device'].create({'serial_number': SN, 'state': 'approved', 'device_kind': 'ta'})
        cls.yasmine, cls.karim = cls.env['hr.employee'].create([
            {'name': name, 'zkteco_pin': pin, 'date_version': '2026-01-01', 'contract_date_start': '2026-01-01'}
            for name, pin in (('Yasmine', '9101'), ('Karim', '9102'))])
        for employee in (cls.yasmine, cls.karim):
            employee._zkteco_set_authorized(cls.device)
        # Hier : la tâche de rattrapage ne regarde que les jours récents.
        cls.day = fields.Date.today() - timedelta(days=1)

    def setUp(self):
        super().setUp()
        self.registry_enter_test_mode()
        self.failure = None         # (erreur, employés) : le calcul des heures sup. d'une sortie échoue
        Attendance = type(self.env['hr.attendance'])
        original = Attendance._update_overtime

        def update(records, *args, **kwargs):
            if self.failure and any(att.check_out and att.employee_id.id in self.failure[1] for att in records):
                raise self.failure[0]
            return original(records, *args, **kwargs)
        self.patch(Attendance, '_update_overtime', update)
        self.service = NatsService('nats://test', self.registry)
        # Dans les tests, une seule connexion : pas d'autre fil d'exécution.
        async def run(func, *args):
            return func(*args)
        self.service._run = run
        self.service._stat_last_sync = dict.fromkeys(
            ('zkteco.ta.attendance.>', 'zkteco.ta.operlog.>', 'zkteco.ta.licresult.>', 'zkteco.ta.bridge.online',
             'zkteco.ta.device.>', 'zkteco.ac.device.>'),
            float('inf'))

    def _send(self, kind, payload, handler='zkteco.ta.handler', pattern=None):
        subject = 'zkteco.ta.%s.%s' % (kind, SN)
        pattern = pattern or 'zkteco.ta.%s.>' % kind
        self.service._handlers = {pattern: [handler]}
        msg = _Msg(subject, dict(payload, SerialNumber=SN))
        asyncio.run(self.service._handle_js_msg(pattern, msg))
        self.env.invalidate_all()
        return msg.answer

    def _punch(self, employee, hour, status=255):
        return self._send('attendance', {
            'UserID': employee.zkteco_pin, 'Status': status, 'VerifyMode': '1',
            'Timestamp': '%sT%02d:00:00+01:00' % (self.day, hour)})

    def _attendances(self, employee):
        return [(att.check_in.hour, att.check_out and att.check_out.hour)
                for att in self.env['hr.attendance'].search([('employee_id', '=', employee.id)], order='check_in')]

    def _raw(self, employee):
        return self.env['zkteco.device.attlog'].search(
            [('employee_id', '=', employee.id)], order='timestamp').mapped('state')

    def _letters(self):
        return self.env['nats.dead.letter'].search([('subject', '=like', 'zkteco.%.' + SN), ('state', '=', 'new')])

    def test_une_entree_puis_une_sortie(self):
        """La V5L envoie 0, puis 255 une fois les touches coupées."""
        self.assertEqual((self._punch(self.yasmine, 8, 0), self._punch(self.yasmine, 16)), ('acquitté', 'acquitté'))
        self.assertEqual(self._attendances(self.yasmine), [(7, 15)])
        self.assertEqual(self._raw(self.yasmine), ['imported', 'imported'])
        self.assertFalse(self._letters())

    def _fails_then_replayed(self, error):
        self._punch(self.yasmine, 8)
        before = self._attendances(self.yasmine)
        self.assertEqual(before, [(7, False)])
        self.failure = (error, self.yasmine.ids)
        with mute_logger(*JOURNAUX):
            self.assertEqual(self._punch(self.yasmine, 16), 'acquitté')
            self.assertEqual(self._attendances(self.yasmine), before, "rien d'à moitié écrit")
            self.assertEqual(self._raw(self.yasmine), ['imported', 'pending'], 'le pointage brut est gardé')
            [letter] = self._letters()
            self.assertIn(str(error), letter.reason)
            # La pointeuse le renvoie, l'administrateur le relance trop tôt : rien ne s'empile.
            self.assertEqual(self._punch(self.yasmine, 16), 'acquitté')
            self.assertEqual(self._letters(), letter)
            letter.action_replay()
            self.assertEqual((letter.state, self._letters()), ('new', letter))
            self.assertIn(str(error), letter.last_error)
            self.assertEqual(self._attendances(self.yasmine), before)
        self.failure = None
        letter.action_replay()
        self.assertEqual((letter.state, letter.last_error), ('replayed', False))
        self.assertEqual(self._attendances(self.yasmine), [(7, 15)])
        self.assertEqual(self._raw(self.yasmine), ['imported', 'imported'])

    def test_les_heures_sup_echouent_en_plein_pointage(self):
        self._fails_then_replayed(TypeError('relation inconnue'))

    def test_une_regle_refuse_la_sortie(self):
        self._fails_then_replayed(UserError('période fermée'))

    def test_une_erreur_imprevue(self):
        self._fails_then_replayed(RuntimeError('imprévu'))

    def test_le_rattrapage_continue_pour_les_autres(self):
        """Toutes les 15 min : la journée en erreur de l'une n'empêche plus celle des autres."""
        both = self.yasmine | self.karim
        for employee in both:
            self._punch(employee, 8)
        with mute_logger(*JOURNAUX):
            self.failure = (ValueError('données illisibles'), both.ids)
            for employee in both:
                self._punch(employee, 16)
            self.failure = (ValueError('données illisibles'), self.yasmine.ids)
            self.env['zkteco.device.attlog']._cron_resolve_recent()
        self.assertEqual([self._attendances(employee) for employee in both], [[(7, False)], [(7, 15)]])
        self.assertEqual([self._raw(employee) for employee in both], [['imported', 'pending'], ['imported', 'imported']])
        self.failure = None
        self.env['zkteco.device.attlog']._cron_resolve_recent()
        self.assertEqual(self._attendances(self.yasmine), [(7, 15)])

    def test_une_empreinte_a_moitie_enregistree(self):
        def fail(*args):
            raise ValueError('doigt inconnu')
        self.patch(type(self.env['zkteco.ta.handler']), '_push_enroll_result', fail)
        with mute_logger(*JOURNAUX):
            self.assertEqual(self._send('operlog', {'Type': 'FP', 'Fields': {
                'pin': '9101', 'fid': '6', 'tmp': 'QUJD', 'valid': '1'}}), 'acquitté')
        self.assertFalse(self.env['zkteco.device.biodata'].search([('device_user_id.pin', '=', '9101')]))
        self.assertIn('doigt inconnu', self._letters().reason)

    def test_un_verdict_de_licence_ne_se_perd_pas(self):
        """L'erreur était écrite au journal, le message acquitté : la pointeuse restait « en attente »."""
        Device, original, tries = type(self.device), type(self.device).write, []

        def write(records, vals):
            if 'license_reason' in vals:
                tries.append(vals)
                if len(tries) == 1:
                    raise ConcurrencyError('un battement arrive au même moment')
            return original(records, vals)
        self.patch(Device, 'write', write)
        verdict = {'sn': SN, 'granted': True, 'used': 1, 'max': 5, 'reason': 'ok'}
        self.assertEqual(self._send('licresult', verdict, 'zkteco.license.handler'), 'acquitté')
        self.assertEqual((len(tries), self.device.license_max), (2, 5), 'repris tout de suite')
        with mute_logger(*JOURNAUX):
            self.assertEqual(self._send('licresult', dict(verdict, max='cinq'), 'zkteco.license.handler'), 'acquitté')
        self.assertEqual(self.device.license_max, 5)
        self.assertTrue(self._letters())

    def test_un_battement_en_echec_ne_remplit_pas_l_ecran(self):
        """Un message toutes les 30 s et par pointeuse : le dernier remplace le précédent."""
        def fail(*args, **kwargs):
            raise ValueError('adresse illisible')
        self.patch(type(self.device), '_upsert_device', fail)
        with mute_logger(*JOURNAUX):
            for kind, handler in (('ta', 'zkteco.ta.handler'), ('ac', 'zkteco.ac.handler')):
                subject = 'zkteco.%s.device.%s' % (kind, SN)
                self.service._handlers = {'zkteco.%s.device.>' % kind: [handler]}
                for second in (1, 2, 3):
                    msg = _Msg(subject, {'SerialNumber': SN, 'At': second})
                    asyncio.run(self.service._handle_js_msg('zkteco.%s.device.>' % kind, msg))
                    self.assertEqual(msg.answer, 'acquitté')
                letter = self.env['nats.dead.letter'].search([('subject', '=', subject)])
                self.assertEqual((len(letter), letter.deliveries, json.loads(letter.payload)['At']), (1, 3, 3))

    def test_le_retour_du_bridge_est_repris(self):
        def fail(*args):
            raise RuntimeError('imprévu')
        self.patch(type(self.device), '_republish_pending_commands', fail)
        with mute_logger(*JOURNAUX):
            self.assertEqual(self._send('bridge', {}, 'zkteco.bridge.handler', 'zkteco.ta.bridge.online'), 'relivré')
