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


class _BusLu(_Bus):
    """Odoo a lu tous les pointages du bus, sauf mention contraire."""

    def __init__(self, non_lus=0, **statut):
        super().__init__(**statut)
        self.reste = non_lus

    def non_lus(self, sujet, timeout=None):
        return self.reste if sujet == 'zkteco.ta.attendance.>' else None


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

    def _relecture(self, etat='ok', code=0, jours=None, **age):
        return self._commande(self.device._cmd_query_attlog(jours), etat, code, **age)

    def _sans_relecture(self):
        self.env['zkteco.device.cmd.log'].search([('cmd', '=like', 'QUERY_ATTLOG%')]).unlink()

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
        bus = _BusLu(**{'alertes': [], **statut})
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
        self._sans_relecture()
        self._relecture(etat='error', code=412)
        self._commande('INFO')      # après la relecture, même si l'horloge a changé de seconde
        self.assertEqual(self._efface(), ['CLEAR LOG'])

    # ── relecture ──

    def test_refuse_sans_relecture(self):
        self._pret()
        self._sans_relecture()
        self._refuse("Relisez d'abord")
        self._refuse("Relisez d'abord", self._assistant(accepte_perte=True))

    def test_refuse_relecture_ratee_incomplete_ou_ancienne(self):
        self._pret()
        self._sans_relecture()
        self._relecture(etat='error', code=-1)
        self._relecture(etat='error', code=-9998)  # le bridge en a refusé une partie
        self._relecture(etat='published')
        self._relecture(minutes=20)
        self._relecture(jours=3)  # rattrapage automatique : trop court pour effacer
        self._relecture(jours=30)  # une absence de plus d'un mois n'y serait pas
        # « Récupérer une période » : tout, mais seulement jusqu'à la veille.
        self._commande('QUERY_ATTLOG START=2000-01-01T00:00:00 END=%s' % (
            fields.Datetime.now() - timedelta(days=1)).strftime('%Y-%m-%dT%H:%M:%S'))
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
        for code in ('disque_plein', 'bus_bloque', 'mis_de_cote', 'lecture_arretee'):
            for accepte in (False, True):
                self._refuse('motif du bridge', self._assistant(accepte_perte=accepte),
                             alertes=[{'code': code, 'message': 'motif du bridge'}])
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

    def test_lignes_illisibles_a_accepter(self):
        """Elles restent dans la pointeuse, donc reviennent à chaque relecture : les
        refuser sans recours interdirait l'effacement pour toujours."""
        self._pret()
        alertes = [{'code': 'pointage_illisible', 'sn': SN, 'message': '3 lignes illisibles'}]
        self._refuse('3 lignes illisibles', alertes=alertes)
        self.assertEqual(self._efface(self._assistant(accepte_perte=True), alertes=alertes), ['CLEAR LOG'])

    # ── bus ──

    def test_refuse_si_odoo_n_a_pas_tout_lu(self):
        """Les pointages relus sont encore sur le bus : pas encore dans Odoo."""
        self._pret()
        for reste in (12, None):  # None : impossible de le savoir
            self._refuse("Odoo n'a pas", non_lus=reste)
            self._refuse("Odoo n'a pas", self._assistant(accepte_perte=True), non_lus=reste)

    def test_messages_en_echec_a_accepter(self):
        """Reçus mais pas enregistrés : ils ne sont pas encore des pointages."""
        self._pret()
        echec = self.env['nats.dead.letter'].create({'subject': 'zkteco.ta.attendance.%s' % SN, 'payload': '{}'})
        self._refuse('en échec')
        self.assertEqual(self._efface(self._assistant(accepte_perte=True)), ['CLEAR LOG'])
        echec.state = 'replayed'
        self.assertEqual(self._efface(), ['CLEAR LOG'])

    # ── compte ──

    def test_refuse_s_il_en_manque(self):
        """L'essai du contre-audit : 50 000 dans la pointeuse, 0 dans Odoo."""
        self._pret(dans_la_pointeuse=50000, dans_odoo=0)
        assistant = self._assistant()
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
        """Tout l'historique, puis le compte de la pointeuse."""
        commandes = self._commandes(self._assistant('').action_relire_pointages)
        self.assertEqual([c.split(' ')[0] for c in commandes], ['QUERY_ATTLOG', 'INFO'])
        self.assertTrue(commandes[0].startswith('QUERY_ATTLOG START=2000-01-01T00:00:00 END='), commandes[0])

    def test_redemander_le_compte(self):
        self.assertEqual(self._commandes(self._assistant('').action_demander_compte), ['INFO'])

    def test_l_assistant_dit_ce_qui_manque(self):
        """La case « Effacer quand même » n'apparaît que s'il y a quelque chose à accepter."""
        self._pret()
        for statut, attendu in (({}, False), ({'alertes': [
                {'code': 'pointage_illisible', 'sn': SN, 'message': '3 lignes illisibles'}]}, '3 lignes illisibles')):
            with mock.patch(GET_SERVICE, return_value=_BusLu(**{'alertes': [], **statut})):
                self.assertEqual(self._assistant('').reserves, attendu)
        self.device.attlog_count = 9
        with mock.patch(GET_SERVICE, return_value=_BusLu(alertes=[])):
            self.assertIn('6', self._assistant('').reserves)

    # ── fuseau ──

    def test_fuseau_absent(self):
        self.device.device_timezone = False
        with self.assertRaisesRegex(UserError, "Choisissez d'abord le fuseau"):
            self._commandes(self._assistant('').action_relire_pointages)

    def _changer_fuseau(self, **age):
        """Le fuseau de la pointeuse a changé il y a `age`."""
        self.device.device_timezone = 'Europe/Paris'
        self.env.flush_all()
        self.env.cr.execute("UPDATE zkteco_device_cmd_log SET create_date = %s WHERE device_id = %s AND cmd LIKE 'SET_TZ %%'",
                            [fields.Datetime.now() - timedelta(**age), self.device.id])
        self.env.invalidate_all()

    def test_ne_relit_pas_avant_un_changement_de_fuseau(self):
        """Relus dans le nouveau fuseau, les pointages déjà reçus seraient décalés,
        donc en double. L'ancien reste à accepter : il n'est pas vérifiable."""
        self._pointages(3, days=90)
        self.env.flush_all()
        self.env.cr.execute("UPDATE zkteco_device_attlog SET create_date = timestamp WHERE device_id = %s", [self.device.id])
        self._changer_fuseau(days=40)
        [relecture, _info] = self._commandes(self._assistant('').action_relire_pointages)
        debut = self.device._heure_locale(fields.Datetime.now() - timedelta(days=39)).strftime(
            'QUERY_ATTLOG START=%Y-%m-%dT')
        self.assertTrue(relecture.startswith(debut), relecture)
        self._pret()
        self._refuse('fuseau')
        self.assertEqual(self._efface(self._assistant(accepte_perte=True)), ['CLEAR LOG'])

    def test_fuseau_regle_avant_le_premier_pointage(self):
        """La mise en service : aucun pointage n'a été lu dans un autre fuseau."""
        self._changer_fuseau(days=40)
        [relecture, _info] = self._commandes(self._assistant('').action_relire_pointages)
        self.assertTrue(relecture.startswith('QUERY_ATTLOG START=2000-01-01'), relecture)

    def test_fuseau_modifie_aujourd_hui(self):
        self._pointages(1, days=3)
        self.env.flush_all()
        self.env.cr.execute("UPDATE zkteco_device_attlog SET create_date = timestamp WHERE device_id = %s", [self.device.id])
        self._changer_fuseau(hours=2)
        with self.assertRaisesRegex(UserError, 'fuseau'):
            self._commandes(self._assistant('').action_relire_pointages)


@tagged('post_install', '-at_install', 'effacer_pointages')
class TestPointageInexploitable(TransactionCase):
    """Un pointage qu'Odoo ne sait pas enregistrer va dans « Messages en échec » :
    l'acquitter sans rien dire le ferait disparaître."""

    def test_validation(self):
        def raison(sujet='zkteco.ta.attendance.X1', **valeurs):
            return self.env['zkteco.ta.handler']._nats_validate(sujet, {
                'SerialNumber': 'X1', 'UserID': '7', 'Timestamp': '2026-12-25T08:00:00+01:00', **valeurs})
        for bon in ({}, {'UserID': 7}, {'Timestamp': '2000-01-01T00:00:00+01:00'}, {'Timestamp': '2026-12-25T08:00:00Z'}):
            self.assertFalse(raison(**bon), bon)
        for mauvais in ({'Timestamp': 'hier'}, {'Timestamp': '0001-01-01T00:00:00+01:00'},
                        {'Timestamp': '2101-01-01T00:00:00Z'}, {'UserID': '7\x00'}, {'UserID': '  '}, {'UserID': ''}):
            self.assertTrue(raison(**mauvais), mauvais)
        self.assertFalse(raison('zkteco.ta.device.X1', Timestamp='hier'), "les autres sujets ne sont pas concernés")
