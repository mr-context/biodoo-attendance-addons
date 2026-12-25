# -*- coding: utf-8 -*-
"""Effacer les pointages d'une pointeuse est irréversible : il faut les avoir
relus dans Odoo juste avant, et taper le numéro de série."""
from datetime import timedelta
from unittest import mock

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from .test_rattrapage_redemarrage import GET_SERVICE, _Bus

SN = 'EFFACE0001'


@tagged('post_install', '-at_install', 'effacer_pointages')
class TestEffacerPointages(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.device = cls.env['zkteco.device'].create({
            'serial_number': SN, 'state': 'approved', 'device_timezone': 'Africa/Algiers'})

    def _assistant(self, confirmation=SN):
        action = self.device.action_clear_logs()
        self.assertEqual(action['res_model'], 'zkteco.wipe.wizard')
        return self.env['zkteco.wipe.wizard'].with_context(**action['context']).create(
            {'confirmation': confirmation})

    def _relecture(self, etat='ok', code=0, jours=30, **age):
        return self.env['zkteco.device.cmd.log'].create({
            'device_id': self.device.id, 'state': etat, 'return_code': code,
            'cmd': self.device._cmd_query_attlog(jours),
            'result_at': fields.Datetime.now() - timedelta(**(age or {'minutes': 5}))})

    def _commandes(self, appel):
        bus = _Bus()
        with mock.patch(GET_SERVICE, return_value=bus):
            appel()
        return [c['cmd'] for _s, c in bus.publies]

    def test_le_bouton_n_efface_rien(self):
        """Le bouton de la fiche ouvre l'assistant ; aucune commande ne part."""
        self.assertEqual(self._commandes(self.device.action_clear_logs), [])

    def test_efface_apres_relecture_et_confirmation(self):
        self._relecture()
        self.assertEqual(self._commandes(self._assistant().action_effacer_pointages), ['CLEAR LOG'])

    def test_code_de_retour_positif(self):
        """Certains firmwares rendent le nombre d'enregistrements, pas 0."""
        self._relecture(etat='error', code=412)
        self.assertEqual(self._commandes(self._assistant().action_effacer_pointages), ['CLEAR LOG'])

    def test_refuse_sans_relecture(self):
        with self.assertRaises(UserError):
            self._commandes(self._assistant().action_effacer_pointages)

    def test_refuse_relecture_ratee_ou_ancienne(self):
        self._relecture(etat='error', code=-1)
        self._relecture(etat='published')
        self._relecture(hours=2)
        self._relecture(jours=3)  # rattrapage automatique : trop court pour effacer
        with self.assertRaises(UserError):
            self._commandes(self._assistant().action_effacer_pointages)

    def test_refuse_mauvais_numero(self):
        self._relecture()
        for saisie in ('', 'EFFACE0002', False):
            with self.assertRaises(UserError):
                self._commandes(self._assistant(saisie).action_effacer_pointages)

    def test_refuse_pointeuse_hors_ligne(self):
        """Hors ligne, la commande partirait bien plus tard : elle effacerait des
        pointages faits après la relecture."""
        self._relecture()
        self.device.state = 'offline'
        with self.assertRaises(UserError):
            self._commandes(self._assistant().action_effacer_pointages)

    def test_relire_depuis_l_assistant(self):
        commandes = self._commandes(self._assistant('').action_relire_pointages)
        self.assertEqual(len(commandes), 1)
        self.assertTrue(commandes[0].startswith('QUERY_ATTLOG START='))
