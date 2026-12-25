# -*- coding: utf-8 -*-
"""Les alertes du bridge (disque plein, numéro de série utilisé à deux
adresses…) deviennent des activités : une par problème, close quand il cesse."""
from unittest import mock

from odoo.tests import TransactionCase, tagged

from .test_rattrapage_redemarrage import GET_SERVICE, _Bus

DISQUE = {'code': 'disque_plein', 'message': 'Plus de place.', 'depuis': '2026-12-25T06:00:00Z'}


def _double(sn):
    return {'code': 'adresse_double', 'sn': sn, 'message': '192.168.1.20 et 192.168.1.66',
            'depuis': '2026-12-25T06:00:00Z'}


@tagged('post_install', '-at_install', 'alertes_bridge')
class TestAlertesBridge(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Device = cls.env['zkteco.device']
        cls.Device.search([]).write({'state': 'rejected'})
        cls.a = cls.Device.create({'serial_number': 'ALERTE0001', 'state': 'approved'})
        cls.b = cls.Device.create({'serial_number': 'ALERTE0002', 'state': 'approved'})

    def _statut(self, **statut):
        with mock.patch(GET_SERVICE, return_value=_Bus(**statut)):
            self.Device._cron_cache_bridge_license()

    def test_adresse_double_sur_la_pointeuse_concernee(self):
        self._statut(alertes=[_double('ALERTE0002')])
        self.assertFalse(self.a.activity_ids)
        self.assertEqual(len(self.b.activity_ids), 1)
        self.assertIn('192.168.1.66', self.b.activity_ids.note)

    def test_une_seule_activite_par_probleme(self):
        for _i in range(3):
            self._statut(alertes=[_double('ALERTE0002')])
        self.assertEqual(len(self.b.activity_ids), 1)

    def test_pas_recreee_apres_avoir_ete_traitee(self):
        """Le bridge signale le conflit pendant 24 h : une activité marquée comme
        faite ne doit pas revenir toutes les 15 minutes."""
        self._statut(alertes=[_double('ALERTE0002')])
        self.b.activity_ids.action_feedback(feedback='vu')
        self._statut(alertes=[_double('ALERTE0002')])
        self.assertFalse(self.b.activity_ids)

    def test_close_quand_le_probleme_cesse_puis_revient(self):
        self._statut(alertes=[DISQUE])
        self.assertEqual(len((self.a | self.b).activity_ids), 1)
        self._statut(alertes=[])
        self.assertFalse((self.a | self.b).activity_ids)
        self._statut(alertes=[DISQUE])
        self.assertEqual(len((self.a | self.b).activity_ids), 1, "un nouveau problème est signalé")

    def test_signalee_meme_licence_inactive(self):
        self._statut(active=False, alertes=[DISQUE])
        self.assertEqual(len((self.a | self.b).activity_ids), 1)

    def test_bridge_ancien_ou_muet_ne_ferme_rien(self):
        self._statut(alertes=[DISQUE])
        self._statut()  # bridge antérieur : pas de clé « alertes »
        self.assertEqual(len((self.a | self.b).activity_ids), 1)
        bus = _Bus()
        bus.statut = None  # aucune réponse
        with mock.patch(GET_SERVICE, return_value=bus):
            self.Device._cron_cache_bridge_license()
        self.assertEqual(len((self.a | self.b).activity_ids), 1)

    def test_contenu_inattendu(self):
        """Pointeuse inconnue, code inconnu, entrée mal formée : jamais d'erreur,
        et le message n'est pas interprété comme du HTML."""
        self._statut(alertes=[_double('INCONNUE01'), 'x', {}, {
            'code': 'nouveau_code', 'sn': 'ALERTE0001', 'message': '<b>gras</b>'}])
        self.assertEqual(len(self.a.activity_ids), 1)
        self.assertIn('&lt;b&gt;', str(self.a.activity_ids.note))
