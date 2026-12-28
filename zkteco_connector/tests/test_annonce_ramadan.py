"""L'annonce du Ramadan lue dans le statut du bridge arrive aux périodes de Ramadan."""
from datetime import date
from unittest import mock

from freezegun import freeze_time

from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger

from .test_rattrapage_redemarrage import GET_SERVICE, _Bus

ANNONCE = {'first_day': '2027-02-08', 'eid_day': '2027-03-10', 'eid_days': 2}


@tagged('post_install', '-at_install', 'alertes_bridge')
class TestAnnonceRamadan(TransactionCase):

    def setUp(self):
        super().setUp()
        if 'hr.dz.ramadan.announcement' not in self.env:
            self.skipTest("module des horaires de Ramadan absent")

    def _statut(self, **statut):
        with mock.patch(GET_SERVICE, return_value=_Bus(**statut)), freeze_time('2027-02-07 20:00:00'):
            self.env['zkteco.device']._cron_cache_bridge_license()

    def _annonces(self):
        return [(a.first_day, a.eid_day, a.eid_days) for a in self.env['hr.dz.ramadan.announcement'].search([])]

    def test_annonce_transmise(self):
        self._statut(ramadan=ANNONCE)
        self.assertEqual(self._annonces(), [(date(2027, 2, 8), date(2027, 3, 10), 2)])

    def test_transmise_meme_sans_licence_active(self):
        self._statut(ramadan=ANNONCE, active=False, expires_at=None)
        self.assertTrue(self._annonces())

    def test_bridge_qui_n_envoie_rien(self):
        self._statut()
        self.assertFalse(self._annonces())

    @mute_logger('odoo.addons.zkteco_connector.models.zkteco_device')
    def test_une_erreur_n_empeche_pas_la_suite(self):
        self.env['ir.config_parameter'].set_param('biodoo.license_expiration', '')
        with mock.patch.object(type(self.env['hr.dz.ramadan.announcement']), '_receive', side_effect=ValueError('panne')):
            self._statut(ramadan=ANNONCE)
        self.assertTrue(self.env['ir.config_parameter'].get_param('biodoo.license_expiration'))
