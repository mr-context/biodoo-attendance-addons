# -*- coding: utf-8 -*-
"""Colonne des méthodes : fusion des fournisseurs, méthodes du pointage."""
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from ..models.methodes import fusionner


@tagged('post_install', '-at_install')
class TestFusion(TransactionCase):

    def test_un_seul_domaine(self):
        col = fusionner([{'cle': 'face', 'domaine': 'pointage', 'state': 'grey', 'detail': 'Aucun visage',
                          'actions': [{'id': 'x', 'label': 'Photo'}]}])
        self.assertEqual(col, [{'cle': 'face', 'label': 'Visage', 'icon': 'fa-user-circle-o', 'state': 'grey',
                                'detail': 'Aucun visage', 'actions': [{'id': 'x', 'label': 'Photo'}]}])

    def test_deux_domaines_meilleur_etat_et_detail_par_domaine(self):
        col = fusionner([
            {'cle': 'card', 'domaine': 'acces', 'state': 'orange', 'detail': 'En cours', 'actions': []},
            {'cle': 'face', 'domaine': 'acces', 'state': 'grey', 'detail': 'Aucun', 'actions': []},
            {'cle': 'face', 'domaine': 'pointage', 'state': 'green', 'detail': 'Sur Pointeuse',
             'actions': [{'id': 'p', 'label': 'Photo'}]},
        ])
        self.assertEqual([m['cle'] for m in col], ['face', 'card'])  # ordre fixe, méthodes fournies seulement
        visage = col[0]
        self.assertEqual(visage['state'], 'green')
        self.assertEqual(visage['detail'], 'Accès : Aucun\nPointage : Sur Pointeuse')
        self.assertEqual(visage['actions'], [{'id': 'p', 'label': 'Pointage — Photo'}])


@tagged('post_install', '-at_install')
class TestPointage(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.emp = cls.env['hr.employee'].create({'name': 'Pointe Visage'})


    def test_sans_pointeuse_rien_du_pointage(self):
        self.env['zkteco.device'].search([('device_kind', '=', 'ta')]).write({'state': 'pending'})
        self.assertFalse([e for e in self.emp._biodoo_methodes_sources() if e['domaine'] == 'pointage'])

    def test_avec_pointeuse(self):
        dev = self.env['zkteco.device'].create({'serial_number': 'TAMETH0001', 'device_kind': 'ta',
                                                'state': 'approved'})
        entrees = {e['cle']: e for e in self.emp._biodoo_methodes_sources() if e['domaine'] == 'pointage'}
        self.assertEqual(set(entrees), {'finger', 'face', 'card'})
        self.assertEqual(entrees['face']['state'], 'grey')
        act = self.emp.action_biodoo_methode('face', 'pointage_face')
        self.assertEqual(act['res_model'], 'zkteco.enroll.face.wizard')
        self.assertEqual(act['views'], [(False, 'form')])  # appel direct : le client exige les vues
        act = self.emp.action_biodoo_methode('card', 'pointage_card')
        self.assertEqual(act['context']['default_enroll_type'], 'card')
        # Un gabarit de visage renvoyé par la pointeuse : vert.
        badge = self.env['zkteco.device.user'].create({'device_id': dev.id, 'pin': '77', 'employee_id': self.emp.id,
                                                       'card': '445566'})
        self.env['zkteco.device.biodata'].create({'device_user_id': badge.id, 'bio_type': '9', 'valid': True})
        entrees = {e['cle']: e for e in self.emp._biodoo_methodes_sources() if e['domaine'] == 'pointage'}
        self.assertEqual((entrees['face']['state'], entrees['card']['state']), ('green', 'green'))
        self.assertIn('445566', entrees['card']['detail'])

    def test_action_inconnue_refusee(self):
        with self.assertRaises(UserError):
            self.emp.action_biodoo_methode('face', 'nimporte')
