"""D11 : le doigt se pose sur une seule pointeuse, Odoo copie l'empreinte vers les
autres pointeuses autorisées, et la fiche dit où il faut le reposer."""
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import Form, TransactionCase, tagged

from ..models.zkteco_device import ZktecoDevice

ALGO_10, ALGO_12 = '0:10:0:7:0:0:0:0:0:0', '0:12.0:0:7:0:0:0:0:0:0'     # lecteurs d'empreintes
TEMPLATE = 'QUJDREVG' * 100     # plus long que la commande gardée dans le journal


@tagged('post_install', '-at_install', 'zkteco_enrolement')
class TestEmpreinteCopiee(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['zkteco.device'].search([]).write({'state': 'rejected'})    # que les nôtres
        cls.a, cls.b, cls.c = cls.env['zkteco.device'].create([
            {'serial_number': 'COPIE000%s' % n, 'custom_name': 'Pointeuse %s' % n, 'state': 'approved',
             'device_kind': 'ta', 'multi_bio_version': algo}
            for n, algo in (('A', ALGO_10), ('B', ALGO_10), ('C', ALGO_12))])
        cls.employee = cls.env['hr.employee'].create({'name': 'Samia Kaci', 'zkteco_pin': '9201'})
        cls.handler = cls.env['zkteco.ta.handler']

    def setUp(self):
        super().setUp()
        self.sent, self.bus = [], []
        send = ZktecoDevice._send_command

        def spy(device, cmd, soft=False):
            self.sent.append((device.custom_name[-1], cmd))
            return send(device, cmd, soft=True)     # journalisée, rien ne part (pas de bridge)
        self.startPatcher(patch.object(ZktecoDevice, '_send_command', spy))
        self.startPatcher(patch('odoo.addons.core_nats.services.nats_service.get_service', lambda: None))
        self.startPatcher(patch.object(
            type(self.env['bus.bus']), '_sendone', lambda bus, channel, kind, payload: self.bus.append(payload)))

    def _verbs(self, *verbs):
        return [(name, cmd.split()[0]) for name, cmd in self.sent if cmd.split()[0] in verbs]

    def _enroll(self, device):
        with patch('odoo.addons.core_nats.services.nats_service.get_service', lambda: True), \
             patch.object(ZktecoDevice, '_send_command',
                          lambda dev, cmd, soft=False: self.sent.append((dev.custom_name[-1], cmd))):
            return self.env['zkteco.enroll.wizard'].create({
                'employee_id': self.employee.id, 'enroll_type': 'fp', 'device_id': device.id}).action_confirm()

    def _receive(self, device, finger=6, valid=True):
        self.handler._process_biodata('biodata', {
            'SerialNumber': device.serial_number, 'PIN': '9201', 'Type': 1, 'No': finger,
            'Template': TEMPLATE, 'Valid': valid, 'Format': 0})

    def _status(self, device):
        self.env.invalidate_all()       # comme un nouvel appel du navigateur
        return device.with_context(employee_id=self.employee.id).employee_enrollment

    # ── L'assistant ──────────────────────────────────────────────────

    def test_une_seule_pointeuse_pour_un_doigt(self):
        """Avant : l'ordre partait à toutes les pointeuses, chacune attendait le doigt."""
        self.employee.zkteco_authorized_device_ids = self.a + self.b
        self.sent.clear()
        action = self._enroll(self.a)
        self.assertEqual(self._verbs('ENROLL_USER', 'ENROLL_FP'), [('A', 'ENROLL_USER'), ('A', 'ENROLL_FP')])
        self.assertEqual(action['params']['deviceNames'], [self.a.display_name])

    def test_choisie_d_avance_s_il_n_y_en_a_qu_une(self):
        def proposed():
            context = self.employee.action_zkteco_enroll()['context']
            return Form(self.env['zkteco.enroll.wizard'].with_context(**context)).device_id
        self.assertFalse(proposed(), 'trois pointeuses : à la personne de dire laquelle')
        self.employee.zkteco_authorized_device_ids = self.b
        self.assertEqual(proposed(), self.b, 'la seule autorisée')
        self.employee.zkteco_authorized_device_ids = False
        (self.b + self.c).state = 'rejected'
        self.assertEqual(proposed(), self.a, 'la seule approuvée')

    def test_sans_pointeuse_choisie(self):
        wizard = self.env['zkteco.enroll.wizard'].create({'employee_id': self.employee.id, 'enroll_type': 'fp'})
        wizard.device_id = False
        with self.assertRaises(UserError):
            wizard.action_confirm()

    def test_l_assistant_annonce_la_suite(self):
        self.employee.zkteco_authorized_device_ids = self.a + self.b + self.c
        form = Form(self.env['zkteco.enroll.wizard'].with_context(
            default_employee_id=self.employee.id, default_enroll_type='fp'))
        form.device_id = self.a
        self.assertEqual((form.copy_names, form.finger_names), (self.b.display_name, self.c.display_name))

    # ── La copie ─────────────────────────────────────────────────────

    def test_empreinte_copiee_vers_les_autorisees_compatibles(self):
        self.employee.zkteco_authorized_device_ids = self.a + self.b + self.c
        self._enroll(self.a)
        self.sent.clear()
        self._receive(self.a)
        copies = [(name, cmd) for name, cmd in self.sent if cmd.startswith('SYNC_BIODATA')]
        self.assertEqual([name for name, _cmd in copies], ['B'], 'C a un autre lecteur')
        self.assertIn('PIN=9201 TYPE=1 NO=6 ', copies[0][1])
        self.assertIn('TMP=' + TEMPLATE, copies[0][1])
        self.assertEqual(self._verbs('QUERY_BIODATA'), [('B', 'QUERY_BIODATA')], 'B doit confirmer')
        result = self.bus[-1]
        self.assertEqual((result['copied'], result['refinger']), ([self.b.display_name], [self.c.display_name]))

    def test_la_confirmation_ne_relance_pas_la_copie(self):
        """B renvoie l'empreinte reçue : elle ne repart pas vers A, sinon sans fin."""
        self.employee.zkteco_authorized_device_ids = self.a + self.b
        self._enroll(self.a)
        self._receive(self.a)
        self.sent.clear()
        self._receive(self.b)
        self._receive(self.a)
        self.assertFalse(self.sent)

    def test_doigt_refuse_ou_autre_doigt_rien_n_est_copie(self):
        self.employee.zkteco_authorized_device_ids = self.a + self.b
        self._enroll(self.a)
        self.sent.clear()
        self._receive(self.a, valid=False)
        self._receive(self.a, finger=2)
        self.assertFalse(self._verbs('SYNC_BIODATA'))
        self._receive(self.a)
        self.assertEqual(self._verbs('SYNC_BIODATA'), [('B', 'SYNC_BIODATA')], 'le second essai est le bon')

    def test_empreinte_entiere_apres_une_coupure_du_bus(self):
        """Bus coupé : la commande gardée pour plus tard était coupée à 512 caractères."""
        self.employee.zkteco_authorized_device_ids = self.a + self.b
        self._enroll(self.a)
        self._receive(self.a)
        log = self.env['zkteco.device.cmd.log'].search(
            [('device_id', '=', self.b.id), ('cmd', '=like', 'SYNC_BIODATA%')], limit=1)
        self.assertEqual(log.state, 'pending_publish')
        published = []

        class Service:
            is_running = True

            def publish_js_sync(self, subject, payload):
                published.append(payload['cmd'])
                return True
        with patch('odoo.addons.core_nats.services.nats_service.get_service', lambda: Service()):
            self.env['zkteco.device']._republish_pending_commands()
        self.assertTrue(any(cmd.endswith('TMP=' + TEMPLATE) for cmd in published))
        self.assertEqual((log.state, len(log.cmd)), ('published', 512), "l'empreinte ne reste pas dans le journal")

    # ── Ce que dit la fiche ──────────────────────────────────────────

    def test_enrole_seulement_ou_l_empreinte_est_confirmee(self):
        employee = self.employee
        employee.zkteco_authorized_device_ids = self.a + self.b + self.c
        self.assertEqual([self._status(d) for d in (self.a, self.b, self.c)], ['none'] * 3)
        self._enroll(self.a)
        self._receive(self.a)
        self.assertEqual([self._status(d) for d in (self.a, self.b, self.c)], ['enrolled', 'pending', 'finger'])
        self.assertEqual(employee.zkteco_enrollment, 'partial')
        self.assertEqual(employee.zkteco_finger_devices, self.c.display_name)
        self._receive(self.b)
        self.assertEqual(self._status(self.b), 'enrolled')
        self.assertEqual(employee.zkteco_enrollment, 'partial', 'C attend encore le doigt')
        self._receive(self.c)
        self.assertEqual(employee.zkteco_enrollment, 'enrolled')
        self.assertFalse(employee.zkteco_finger_devices)

    def test_la_liste_des_pointeuses_dit_l_etat(self):
        """Au premier chargement, le navigateur ne transmet pas l'employé à la liste."""
        self.employee.zkteco_authorized_device_ids = self.a + self.c
        self._receive(self.a)
        self.env.invalidate_all()
        [data] = self.employee.web_read({'zkteco_authorized_device_ids': {
            'fields': {'employee_enrollment': {}}, 'limit': 40}})
        self.assertEqual({d['id']: d['employee_enrollment'] for d in data['zkteco_authorized_device_ids']},
                         {self.a.id: 'enrolled', self.c.id: 'finger'})

    def _copy_log(self):
        return self.env['zkteco.device.cmd.log'].search(
            [('device_id', '=', self.b.id), ('cmd', '=like', 'SYNC_BIODATA%')], limit=1)

    def test_copie_refusee_ou_non_gardee(self):
        """B refuse la copie, ou l'accepte sans la garder : il faut y poser le doigt."""
        self.employee.zkteco_authorized_device_ids = self.a + self.b
        self._enroll(self.a)
        self._receive(self.a)
        self._copy_log().write({'state': 'error', 'return_code': -1002})
        self.assertEqual(self._status(self.b), 'finger')
        self._copy_log().write({'state': 'ok', 'return_code': 0, 'result_at': fields.Datetime.now()})
        self.assertEqual(self._status(self.b), 'pending')
        self._copy_log().write({'result_at': fields.Datetime.now() - timedelta(hours=1)})
        self.assertEqual(self._status(self.b), 'finger')

    def test_empreinte_d_avant_a_copier(self):
        """Enrôlé sur A avant cette version : « Sync données » copie l'empreinte sur B."""
        self._receive(self.a)
        self.env['zkteco.device.user'].search([('device_id', '=', self.a.id), ('pin', '=', '9201')])._do_map(self.employee)
        self.employee.with_context(zkteco_commands_sent=True).zkteco_authorized_device_ids = self.a + self.b + self.c
        self.assertEqual([self._status(d) for d in (self.a, self.b, self.c)], ['enrolled', 'copy', 'finger'])
        self.sent.clear()
        self.employee.action_zkteco_sync()
        self.assertEqual(self._verbs('SYNC_BIODATA'), [('B', 'SYNC_BIODATA')], 'A a déjà la sienne, C ne la lirait pas')
        self.assertEqual(self._verbs('ENROLL_USER'), [(n, 'ENROLL_USER') for n in 'ABC'])
        self.assertEqual(self._status(self.b), 'pending')

    def test_echec_annonce_avec_son_motif(self):
        """L'échec renvoyé par la pointeuse n'arrivait jamais dans la fenêtre."""
        self.handler._push_enroll_cmd_failure(self.a.serial_number, 'ENROLL_FP PIN=9201 FID=6', 6)
        self.assertEqual((self.bus[-1]['bio_type'], self.bus[-1]['valid']), (1, False))
        self.assertTrue(self.bus[-1]['reason'])
