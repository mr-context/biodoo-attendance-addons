# -*- coding: utf-8 -*-
"""Effacer les pointages d'une pointeuse est irréversible. L'ordre ne part que si
rien n'indique qu'il en manque dans Odoo : pointages relus, bridge en état de les
recevoir, compte de la pointeuse comparé à celui d'Odoo."""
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

    def _assistant(self, confirmation=SN, **valeurs):
        action = self.device.action_clear_logs()
        self.assertEqual(action['res_model'], 'zkteco.wipe.wizard')
        return self.env['zkteco.wipe.wizard'].with_context(**action['context']).create(
            {'confirmation': confirmation, **valeurs})

    def _commande(self, cmd, etat='ok', code=0, **age):
        quand = fields.Datetime.now() - timedelta(**(age or {'minutes': 5}))
        return self.env['zkteco.device.cmd.log'].create({
            'device_id': self.device.id, 'state': etat, 'return_code': code, 'cmd': cmd,
            'requested_at': quand - timedelta(seconds=30), 'result_at': quand})

    def _relecture(self, etat='ok', code=0, jours=30, **age):
        return self._commande(self.device._cmd_query_attlog(jours), etat, code, **age)

    def _pointages(self, nb, **age):
        base = fields.Datetime.now() - timedelta(**(age or {'days': 2}))
        return self.env['zkteco.device.attlog'].create([{
            'device_id': self.device.id, 'pin': '99%03d' % i, 'timestamp': base + timedelta(seconds=i),
            'status': 0, 'source': 'device'} for i in range(nb)])

    def _pret(self, dans_la_pointeuse=3, dans_odoo=3):
        """Relecture réussie, compteur de la pointeuse à jour."""
        self._relecture()
        self._commande('INFO')
        self.device.attlog_count = dans_la_pointeuse
        self._pointages(dans_odoo)

    def _commandes(self, appel, **statut):
        bus = _Bus(**{'alertes': [], **statut})
        with mock.patch(GET_SERVICE, return_value=bus):
            appel()
        return [c['cmd'] for _s, c in bus.publies]

    def _efface(self, assistant=None, **statut):
        return self._commandes((assistant or self._assistant()).action_effacer_pointages, **statut)

    def _refuse(self, motif, assistant=None, **statut):
        with self.assertRaisesRegex(UserError, motif):
            self._efface(assistant, **statut)

    def test_le_bouton_n_efface_rien(self):
        """Le bouton de la fiche ouvre l'assistant ; aucune commande ne part."""
        self.assertEqual(self._commandes(self.device.action_clear_logs), [])

    def test_efface_quand_tout_est_verifie(self):
        self._pret()
        self.assertEqual(self._efface(), ['CLEAR LOG'])

    def test_code_de_retour_positif(self):
        """Certains firmwares rendent le nombre d'enregistrements, pas 0."""
        self._pret()
        self.env['zkteco.device.cmd.log'].search([('cmd', '=like', 'QUERY_ATTLOG%')]).unlink()
        self._relecture(etat='error', code=412)
        self.assertEqual(self._efface(), ['CLEAR LOG'])

    # ── relecture ──

    def test_refuse_sans_relecture(self):
        self._pret()
        self.env['zkteco.device.cmd.log'].search([('cmd', '=like', 'QUERY_ATTLOG%')]).unlink()
        self._refuse("Relisez d'abord")
        self._refuse("Relisez d'abord", self._assistant(accepte_perte=True))

    def test_refuse_relecture_ratee_incomplete_ou_ancienne(self):
        self._pret()
        self.env['zkteco.device.cmd.log'].search([('cmd', '=like', 'QUERY_ATTLOG%')]).unlink()
        self._relecture(etat='error', code=-1)
        self._relecture(etat='error', code=-9998)  # le bridge en a refusé une partie
        self._relecture(etat='published')
        self._relecture(hours=2)
        self._relecture(jours=3)  # rattrapage automatique : trop court pour effacer
        self._refuse("Relisez d'abord")
        self._refuse("Relisez d'abord", self._assistant(accepte_perte=True))

    def test_refuse_mauvais_numero(self):
        self._pret()
        for saisie in ('', 'EFFACE0002', False):
            self._refuse('N° Série', self._assistant(saisie))

    def test_refuse_pointeuse_hors_ligne(self):
        """Hors ligne, la commande partirait bien plus tard : elle effacerait des
        pointages faits après la relecture."""
        self._pret()
        self.device.state = 'offline'
        self._refuse('en ligne')

    # ── bridge ──

    def test_refuse_si_le_bridge_ne_recoit_pas(self):
        """La pointeuse répond « OK » même quand le bridge refuse ses pointages."""
        self._pret()
        self._refuse('licence', active=False)
        for code in ('disque_plein', 'bus_bloque', 'mis_de_cote'):
            self._refuse('motif du bridge', alertes=[{'code': code, 'message': 'motif du bridge'}])
        self._refuse('motif du bridge', alertes=[
            {'code': 'pointage_illisible', 'sn': SN, 'message': 'motif du bridge'}])
        self._refuse('à jour', alertes=None)  # bridge antérieur : il ne sait pas le dire

    def test_refuse_si_le_bridge_ne_repond_pas(self):
        self._pret()
        for muet in (mock.Mock(is_running=False), None):
            with mock.patch(GET_SERVICE, return_value=muet), self.assertRaisesRegex(UserError, 'bridge'):
                self._assistant().action_effacer_pointages()

    def test_alertes_sans_rapport(self):
        """Une autre pointeuse, ou une alerte qui ne dit pas qu'il manque quelque chose."""
        self._pret()
        self.assertEqual(self._efface(alertes=[
            {'code': 'pointage_illisible', 'sn': 'AUTRE', 'message': 'x'},
            {'code': 'disque_bas', 'message': 'x'}, 'illisible']), ['CLEAR LOG'])

    # ── compte ──

    def test_refuse_s_il_en_manque(self):
        """L'essai du contre-audit : 50 000 dans la pointeuse, 0 dans Odoo."""
        self._pret(dans_la_pointeuse=50000, dans_odoo=0)
        assistant = self._assistant()
        self.assertEqual(assistant.manquants, 50000)
        self._refuse('50000', assistant)

    def test_perte_acceptee_explicitement(self):
        self._pret(dans_la_pointeuse=5, dans_odoo=3)
        self._refuse('2')
        self.assertEqual(self._efface(self._assistant(accepte_perte=True)), ['CLEAR LOG'])

    def test_accepter_la_perte_ne_leve_que_le_compte(self):
        self._pret(dans_la_pointeuse=5, dans_odoo=3)
        self._refuse('licence', self._assistant(accepte_perte=True), active=False)

    def test_les_pointages_d_avant_le_dernier_effacement_ne_comptent_pas(self):
        """Sinon les anciens masquent ceux qui manquent."""
        self._pret(dans_la_pointeuse=4, dans_odoo=0)
        self._pointages(10, days=20)
        self._commande('CLEAR LOG', days=10)
        self._refuse('4')

    def test_les_pointages_saisis_a_la_main_ne_comptent_pas(self):
        self._pret(dans_la_pointeuse=3, dans_odoo=0)
        self._pointages(3).source = 'manual'
        self._refuse('3')

    def test_compteur_transactions(self):
        """Selon le firmware, le compte est dans AttLogCount ou TransactionCount."""
        self._pret(dans_la_pointeuse=0, dans_odoo=0)
        self.device.transaction_count = 7
        self._refuse('7')

    def test_refuse_compteur_perime_ou_absent(self):
        self._pret()
        self.env['zkteco.device.cmd.log'].search([('cmd', '=', 'INFO')]).unlink()
        self._commande('INFO', hours=3)  # avant la relecture
        self._refuse('compte')
        self._commande('INFO')
        self.device.attlog_count = 0  # la pointeuse ne le dit pas
        self._refuse('compte')
        self.assertEqual(self._efface(self._assistant(accepte_perte=True)), ['CLEAR LOG'])

    # ── relire depuis l'assistant ──

    def test_relire_depuis_l_assistant(self):
        commandes = self._commandes(self._assistant('').action_relire_pointages)
        self.assertEqual([c.split(' ')[0] for c in commandes], ['QUERY_ATTLOG', 'INFO'])

    def test_relire_tout_l_historique(self):
        commandes = self._commandes(self._assistant('').action_relire_tout)
        self.assertEqual([c.split(' ')[0] for c in commandes], ['QUERY_ATTLOG', 'INFO'])
        self.assertLess(commandes[0], 'QUERY_ATTLOG START=2015')
