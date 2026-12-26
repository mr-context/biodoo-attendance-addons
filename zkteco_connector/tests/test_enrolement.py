"""Enrôler, autoriser, effacer : la fiche employé dit ce que les pointeuses ont
vraiment (défauts D9 et D10 du 26/12/2026)."""
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged

from ..models.zkteco_device import ZktecoDevice


@tagged('post_install', '-at_install', 'zkteco_enrolement')
class TestEnrolement(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['zkteco.device'].search([]).write({'state': 'rejected'})    # que les nôtres
        cls.a, cls.b, cls.c = cls.env['zkteco.device'].create([
            {'serial_number': 'ENROL000%s' % n, 'custom_name': 'Pointeuse %s' % n, 'state': 'approved',
             'device_kind': 'ta'} for n in 'ABC'])
        cls.employee = cls.env['hr.employee'].create({'name': 'Samia Kaci', 'zkteco_pin': '9101'})

    def setUp(self):
        super().setUp()
        self.sent = []
        self.startPatcher(patch.object(
            ZktecoDevice, '_send_command',
            lambda device, cmd, soft=False: self.sent.append((device.custom_name[-1], cmd))))
        # L'assistant refuse de partir sans service NATS.
        self.startPatcher(patch('odoo.addons.core_nats.services.nats_service.get_service', lambda: True))

    def _deleted(self):
        return sorted((name, cmd) for name, cmd in self.sent if cmd.startswith('DELETE_USER'))

    def _wizard(self, **vals):
        return self.env['zkteco.enroll.wizard'].create({'employee_id': self.employee.id, **vals})

    def _finger(self, device, valid=True):
        """La pointeuse renvoie une empreinte, comme après un enrôlement réussi."""
        self.env['zkteco.device.biodata']._upsert(device.serial_number, '9101', 1, 6, 'QUJD', valid, 0)

    def _confirm_deletion(self, device):
        self.env['zkteco.ta.handler']._reflect_user_deletion(
            device.serial_number, 'DATA DELETE USERINFO PIN=9101')

    # ── D10 : enrôler autorise ───────────────────────────────────────

    def test_enroler_autorise_la_pointeuse(self):
        self._wizard(enroll_type='fp', all_devices=False, device_ids=[(6, 0, self.a.ids)]).action_confirm()
        self.assertEqual(self.employee.zkteco_authorized_device_ids, self.a)
        verbs = [(name, cmd.split()[0]) for name, cmd in self.sent]
        self.assertEqual(verbs, [('A', 'ENROLL_USER'), ('A', 'ENROLL_FP')], 'rien envoyé deux fois')

    def test_enroler_garde_les_autorisations_existantes(self):
        self.employee.zkteco_authorized_device_ids = self.b
        self._wizard(enroll_type='sync', all_devices=False, device_ids=[(6, 0, self.a.ids)]).action_confirm()
        self.assertEqual(self.employee.zkteco_authorized_device_ids, self.a + self.b)

    def test_enroler_tout_le_monde_autorise(self):
        self.a.action_enroll_all_employees()
        self.assertIn(self.a, self.employee.zkteco_authorized_device_ids)
        self.assertEqual({cmd.split()[0] for _name, cmd in self.sent}, {'ENROLL_USER'})

    def test_supprimer_par_l_assistant_retire_l_autorisation(self):
        self.employee.zkteco_authorized_device_ids = self.a + self.b
        self.sent.clear()
        self._wizard(enroll_type='remove', all_devices=False, device_ids=[(6, 0, self.a.ids)]).action_confirm()
        self.assertEqual(self.employee.zkteco_authorized_device_ids, self.b)
        self.assertEqual(self._deleted(), [('A', 'DELETE_USER PIN=9101')], 'une seule commande')

    def test_enregistre_sans_autorisation_la_fiche_le_dit(self):
        """Enrôlé sur l'appareil lui-même : il peut pointer, l'écran ne dit plus le contraire."""
        self.assertFalse(self.employee.zkteco_unlisted_devices)
        self.env['zkteco.device.user']._upsert(self.b.serial_number, '9101', 'Samia', 0, '')
        self.assertIn('Pointeuse B', self.employee.zkteco_unlisted_devices)
        self.employee.zkteco_authorized_device_ids = self.b
        self.assertFalse(self.employee.zkteco_unlisted_devices)

    # ── D10 : supprimer efface partout ───────────────────────────────

    def test_supprimer_efface_partout_ou_il_est(self):
        """Autorisé sur A, enrôlé aussi sur B : il restait sur B."""
        self.employee.zkteco_authorized_device_ids = self.a
        self.env['zkteco.device.user']._upsert(self.b.serial_number, '9101', 'Samia', 0, '')
        self.sent.clear()
        self.employee.action_zkteco_remove()
        self.assertEqual(self._deleted(), [('A', 'DELETE_USER PIN=9101'), ('B', 'DELETE_USER PIN=9101')])
        self.assertFalse(self.employee.zkteco_authorized_device_ids)

    def test_supprimer_efface_aussi_l_ancien_numero(self):
        """Encore connu de B sous un ancien numéro local : c'est ce numéro qu'il faut effacer."""
        self.env['zkteco.device.user'].create({
            'device_id': self.b.id, 'pin': '77', 'employee_id': self.employee.id, 'state': 'mapped'})
        self.employee.action_zkteco_remove()
        self.assertEqual(self._deleted(), [('B', 'DELETE_USER PIN=77')])

    def test_reenrole_apres_effacement(self):
        """Effacé de B puis réenrôlé sur B : la suppression suivante ne l'oublie pas."""
        Users = self.env['zkteco.device.user']
        Users._upsert(self.b.serial_number, '9101', 'Samia', 0, '')
        self._confirm_deletion(self.b)
        user = self.employee.zkteco_device_user_ids
        self.assertEqual(user.state, 'deleted')
        Users._upsert(self.b.serial_number, '9101', '', 0, '', on_device=False)
        self.assertEqual(user.state, 'deleted', "un vieux pointage renvoyé n'est pas un enrôlement")
        Users._upsert(self.b.serial_number, '9101', 'Samia', 0, '')
        self.assertEqual(user.state, 'mapped')
        self.employee.action_zkteco_remove()
        self.assertEqual(self._deleted(), [('B', 'DELETE_USER PIN=9101')])

    # ── D9 : « Enrôlé » veut dire une empreinte, un visage ou une paume ─

    def test_statut_suit_ce_que_la_pointeuse_a(self):
        self.assertEqual(self.employee.zkteco_enrollment, 'none', "un numéro ne suffit pas")
        self.employee.zkteco_authorized_device_ids = self.a
        self.assertEqual(self.employee.zkteco_enrollment, 'registered')
        self._finger(self.a, valid=False)
        self.assertEqual(self.employee.zkteco_enrollment, 'registered', 'gabarit refusé')
        self._finger(self.a)
        self.assertEqual(self.employee.zkteco_enrollment, 'enrolled')
        self.assertIn('valide', self.employee.biometric_matrix_html)
        self._confirm_deletion(self.a)
        self.assertEqual(self.employee.zkteco_enrollment, 'none')
        self.assertIn('Aucune biométrie', self.employee.biometric_matrix_html)
