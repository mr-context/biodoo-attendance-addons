# -*- coding: utf-8 -*-
"""Après un redémarrage du bridge, Odoo redemande les derniers pointages.

Un arrêt brutal (coupure de courant) peut faire perdre au bridge des pointages
déjà acquittés : la pointeuse les a encore, il suffit de les redemander. Une
seule demande par démarrage ; les doublons sont écartés par le sas.
"""
from datetime import timedelta
from unittest import mock

from odoo import fields
from odoo.tests import TransactionCase, tagged

GET_SERVICE = 'odoo.addons.core_nats.services.nats_service.get_service'


class _Bus:
    """Le bus simulé : note les commandes, répond au statut du bridge."""
    is_running = True

    def __init__(self, started_at='2026-12-25T06:00:00.1Z', **statut):
        self.statut = {'active': True, 'expires_at': '2027-12-31T00:00:00Z', **statut}
        if started_at:
            self.statut['started_at'] = started_at
        self.publies = []

    def publish_js_sync(self, sujet, contenu):
        self.publies.append((sujet, contenu))
        return True

    def request_sync(self, sujet, data=b'', timeout=None):
        return self.statut if sujet == 'zkteco.ta.bridge.status' else None

    def demandes(self):
        """{n° de série: commande} des pointages redemandés."""
        return {s.rsplit('.', 1)[-1]: c['cmd'] for s, c in self.publies
                if s.startswith('zkteco.ta.cmd.') and c['cmd'].startswith('QUERY_ATTLOG ')}


@tagged('post_install', '-at_install', 'dz_catchup')
class TestRattrapageRedemarrage(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Device = cls.env['zkteco.device']
        cls.Device.search([]).write({'state': 'rejected'})  # seules les pointeuses du test comptent
        cls.ta = cls._pointeuse('RATTA0001')

    @classmethod
    def _pointeuse(cls, sn, **vals):
        return cls.Device.create({'serial_number': sn, 'state': 'approved',
                                  'device_timezone': 'Africa/Algiers', **vals})

    def _reconcilier(self, bus):
        with mock.patch(GET_SERVICE, return_value=bus):
            self.Device._license_reconcile_all()
        return bus.demandes()

    def _demarrage_connu(self):
        """Le bridge est déjà connu d'Odoo (premier passage de la tâche)."""
        self.assertEqual(self._reconcilier(_Bus('2026-12-25T06:00:00.1Z')), {})

    def test_premier_contact_rien_n_est_redemande(self):
        """Mise à jour du produit ou installation neuve : on note seulement."""
        self._demarrage_connu()

    def test_redemarrage_redemande_les_trois_derniers_jours(self):
        self._demarrage_connu()
        maintenant = fields.Datetime.now()
        cmd = self._reconcilier(_Bus('2026-12-25T09:30:00.2Z'))['RATTA0001']
        debut, fin = (fields.Datetime.to_datetime(p.split('=')[1].replace('T', ' ')) for p in cmd.split()[1:])
        self.assertAlmostEqual(fin, maintenant + timedelta(hours=1), delta=timedelta(minutes=1),
                               msg="heure locale de la pointeuse (Alger, UTC+1)")
        self.assertEqual(fin - debut, timedelta(days=3))

    def test_une_seule_demande_par_demarrage(self):
        self._demarrage_connu()
        self.assertIn('RATTA0001', self._reconcilier(_Bus('2026-12-25T09:30:00.2Z')))
        self.assertEqual(self._reconcilier(_Bus('2026-12-25T09:30:00.2Z')), {})

    def test_annonce_de_retour_declenche_aussitot(self):
        self._demarrage_connu()
        bus = _Bus('2026-12-25T09:30:00.2Z')
        with mock.patch(GET_SERVICE, return_value=bus):
            self.env['zkteco.bridge.handler'].handle_nats_event('zkteco.ta.bridge.online', {'fingerprint': 'x'})
        self.assertIn('RATTA0001', bus.demandes())

    def test_bridge_anterieur_ou_licence_inactive(self):
        """Sans heure de démarrage : rien. Licence inactive : rien pour l'instant
        (les pointages seraient refusés), la demande part à la réactivation."""
        self._demarrage_connu()
        self.assertEqual(self._reconcilier(_Bus(None)), {})
        self.assertEqual(self._reconcilier(_Bus('2026-12-25T09:30:00.2Z', active=False)), {})
        self.assertIn('RATTA0001', self._reconcilier(_Bus('2026-12-25T09:30:00.2Z')))

    def test_seules_les_pointeuses_approuvees(self):
        self._pointeuse('RATOFF001', state='offline')
        self._pointeuse('RATHELD01', state='held')
        self._pointeuse('RATPEND01', state='pending')
        self._pointeuse('RATACC001', device_kind='ac')
        self._demarrage_connu()
        self.assertEqual(set(self._reconcilier(_Bus('2026-12-25T09:30:00.2Z'))), {'RATTA0001', 'RATOFF001'})

    def test_fuseau_modifie_recemment_ou_absent(self):
        """Fuseau changé : les pointages relus reviendraient décalés, donc en
        double. La pointeuse est laissée au rattrapage manuel."""
        self._pointeuse('RATTZ0001').device_timezone = 'Europe/Paris'
        self._pointeuse('RATTZ0002').device_timezone = 'Africa/Algiers'  # même valeur : pas un changement
        self._pointeuse('RATTZ0003', device_timezone=False)
        self._demarrage_connu()
        self.assertEqual(set(self._reconcilier(_Bus('2026-12-25T09:30:00.2Z'))), {'RATTA0001', 'RATTZ0002'})

    def test_fuseau_modifie_il_y_a_longtemps(self):
        self.ta.device_timezone = 'Europe/Paris'
        self.env.flush_all()
        self.env.cr.execute("UPDATE zkteco_device_cmd_log SET create_date = create_date - interval '10 days' "
                            "WHERE device_id = %s", (self.ta.id,))
        self._demarrage_connu()
        self.assertIn('RATTA0001', self._reconcilier(_Bus('2026-12-25T09:30:00.2Z')))

    def test_une_panne_du_rattrapage_n_arrete_pas_la_reconciliation(self):
        self._demarrage_connu()
        bus = _Bus('2026-12-25T09:30:00.2Z')
        with mock.patch.object(type(self.Device), '_send_command', side_effect=RuntimeError('panne')), \
                self.assertLogs('odoo.addons.zkteco_connector.models.zkteco_device', 'ERROR'):
            self._reconcilier(bus)
        self.assertEqual(self.env['ir.config_parameter'].sudo().get_param('biodoo.license_expiration'),
                         '2027-12-31 00:00:00')
        self.assertIn('RATTA0001', self._reconcilier(_Bus('2026-12-25T09:30:00.2Z')), "retentée au passage suivant")


@tagged('post_install', '-at_install', 'dz_catchup')
class TestDoublonsDuRattrapage(TransactionCase):
    """Un rattrapage relit des milliers de pointages déjà traités : ils ne
    doivent ni changer les présences, ni retarder les pointages en direct."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Attlog = cls.env['zkteco.device.attlog']
        device = cls.env['zkteco.device'].create({'serial_number': 'DOUBLON01', 'state': 'approved'})
        cls.employe = cls.env['hr.employee'].create({
            'name': 'Doublon', 'zkteco_pin': '700901', 'tz': 'UTC', 'zkteco_authorized_device_ids': device.ids})

    def _pointer(self, *instants, pin='700901'):
        """Reçoit les pointages ; retourne le nombre de journées recalculées."""
        with mock.patch.object(type(self.Attlog), '_resolve_one_day', autospec=True,
                               side_effect=type(self.Attlog)._resolve_one_day) as calcul:
            for ts in instants:
                self.Attlog._store_or_process('DOUBLON01', pin, ts, 255, '1')
        return calcul.call_count

    def _presences(self):
        return [(a.id, a.check_in, a.check_out)
                for a in self.env['hr.attendance'].search([('employee_id', '=', self.employe.id)])]

    @staticmethod
    def _journee(jours):
        midi = (fields.Datetime.now() - timedelta(days=jours)).replace(hour=12, minute=0, second=0, microsecond=0)
        return midi - timedelta(hours=4), midi + timedelta(hours=4)

    def test_doublon_recent_deja_traite_sans_recalcul(self):
        journee = self._journee(1)
        self.assertGreater(self._pointer(*journee), 0)
        avant = self._presences()
        self.assertEqual([(a[1], a[2]) for a in avant], [journee])
        self.assertEqual(self._pointer(*journee), 0)
        self.assertEqual(self._presences(), avant)

    def test_pointage_manquant_est_bien_ajoute(self):
        """Le but du rattrapage : la sortie perdue revient et ferme la présence."""
        entree, sortie = self._journee(1)
        self._pointer(entree)
        self._pointer(entree, sortie)
        self.assertEqual([(a[1], a[2]) for a in self._presences()], [(entree, sortie)])

    def test_doublon_jamais_traite_est_recalcule(self):
        """Rattaché après coup : le pointage en attente est traité au renvoi."""
        entree, _sortie = self._journee(1)
        self._pointer(entree, pin='700902')
        self.env['zkteco.device.user'].search([('pin', '=', '700902')])._do_map(self.employe)
        log = self.Attlog.search([('pin', '=', '700902')])
        log.write({'state': 'pending', 'employee_id': False})
        self.assertGreater(self._pointer(entree, pin='700902'), 0)
        self.assertEqual(log.state, 'imported')

    def test_doublon_ancien_toujours_recalcule(self):
        """Hors de la fenêtre de la tâche planifiée, rien ne change : la
        récupération manuelle d'une période recalcule ses journées."""
        journee = self._journee(20)
        self._pointer(*journee)
        self.assertGreater(self._pointer(*journee), 0)
