"""D54 : une personne change de numéro sur la pointeuse. Ses empreintes et son visage passent
sous le nouveau numéro, et l'ancien n'est effacé que si la pointeuse l'a confirmé."""
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests import TransactionCase, tagged

from .pointeuse_simulee import AvecPointeuses

INDEX_D, POUCE_D = (1, 6, 0), (1, 5, 0)
DOIGT, AUTRE, VISAGE, SUITE = 'QUJDREVG', 'R0hJSktM', 'TU5PUFFS', 'U1RVVldY'


@tagged('post_install', '-at_install', 'zkteco_numero')
class TestChangementNumero(AvecPointeuses, TransactionCase):

    def setUp(self):
        super().setUp()
        self.karim = self.env['hr.employee'].create({'name': 'Karim Haddad', 'zkteco_pin': '100055'})

    def _entry(self, bio, card='', like_v5l=False, **vals):
        """Une pointeuse remplie avant biodoo : Karim y est sous le 55."""
        machine = self.machine('NUMERO0001', [('55', 'KARIM HADDAD', bio)], custom_name='Entrée', **vals)
        machine.like_v5l = like_v5l
        machine.people['55']['card'] = card
        machine.connect()
        self.old = self.env['zkteco.device.user'].search([
            ('device_id', '=', machine.device.id), ('pin', '=', '55')])
        return machine

    def _later(self):
        """Une heure après les réponses de la pointeuse."""
        self.env['zkteco.device.cmd.log'].search([('result_at', '!=', False)]).result_at = (
            fields.Datetime.now() - timedelta(hours=1))
        self.env.invalidate_all()

    def _task(self):
        """La tâche des 15 minutes, une fois les réponses arrivées."""
        self._later()
        self.env['zkteco.device.user']._zkteco_follow_all_numbers()

    def _map(self):
        self.old._do_map(self.karim)

    # ── La copie, puis l'effacement ──────────────────────────────────

    def test_empreintes_sous_le_nouveau_numero(self):
        """Avant : le 55 était effacé, et le doigt de Karim avec."""
        entry = self._entry({INDEX_D: DOIGT, POUCE_D: AUTRE})
        self._map()
        self.assertFalse(self.orders('DELETE_USER'), "rien n'est effacé avant la confirmation")
        entry.run()
        self.assertEqual(entry.people.get('100055', {}).get('bio'), {INDEX_D: DOIGT, POUCE_D: AUTRE})
        self.assertNotIn('55', entry.people, "l'ancien numéro est effacé ensuite")
        self.assertEqual(self.orders('DELETE_USER'), ['DELETE_USER PIN=55'])
        self.assertEqual(self.old.state, 'deleted')
        self.assertEqual(self.karim.zkteco_enrollment, 'enrolled')
        self.assertFalse(self.karim.zkteco_old_numbers)

    def test_visage_en_plusieurs_gabarits(self):
        """Un visage infrarouge ou une paume compte plusieurs gabarits : Odoo n'en gardait qu'un."""
        face = {(2, 0, 0): VISAGE, (2, 0, 1): SUITE, (8, 0, 0): DOIGT, (8, 0, 1): AUTRE}
        entry = self._entry(face)
        self.assertEqual(self.old.biodata_count, 2, 'un visage et une paume')
        self._map()
        entry.run()
        self.assertEqual(entry.people.get('100055', {}).get('bio'), face)
        self.assertNotIn('55', entry.people)

    def test_lecteur_qui_n_annonce_pas_sa_version(self):
        """Sur la même pointeuse, le gabarit lui convient forcément."""
        entry = self._entry({INDEX_D: DOIGT}, algo=False)
        self._map()
        entry.run()
        self.assertEqual(entry.fingers('100055'), [INDEX_D])
        self.assertNotIn('55', entry.people)

    def test_empreinte_inconnue_d_odoo(self):
        """Doigt posé sur l'appareil sans qu'Odoo l'ait reçu : relu avant d'effacer."""
        entry = self._entry({INDEX_D: DOIGT})
        entry.people['55']['bio'][POUCE_D] = AUTRE
        self._map()
        entry.run()
        self.assertEqual(entry.fingers('100055'), [POUCE_D, INDEX_D])
        self.assertNotIn('55', entry.people)

    def test_badge_seul(self):
        entry = self._entry({}, card='0012345')
        self._map()
        self.assertFalse(self.orders('DELETE_USER'))
        entry.run()
        self.assertEqual(entry.people['100055']['card'], '0012345')
        self.assertIn('55', entry.people, "« OK » sans rien envoyer : une empreinte est peut-être encore en route")
        self._task()
        entry.run()
        self.assertNotIn('55', entry.people)

    # ── La pointeuse qui ne donne les empreintes qu'avec la personne (D87) ──

    def test_empreintes_donnees_avec_la_personne(self):
        """Vu sur la SpeedFace-V5L : « OK » à QUERY_BIODATA, et rien. Le changement ne finissait pas."""
        entry = self._entry({INDEX_D: DOIGT}, like_v5l=True)
        self._map()
        entry.run()
        self.assertEqual(entry.fingers('100055'), [INDEX_D])
        self.assertNotIn('55', entry.people, "l'ancien numéro est effacé tout seul")
        self.assertEqual(self.karim.zkteco_enrollment, 'enrolled')

    def test_empreinte_gardee_mais_pas_reconnue(self):
        """Vu sur la SpeedFace-V5L (D88) : l'empreinte copiée en BIODATA revient à la relecture,
        mais le doigt est refusé. L'ancien numéro effacé, la personne ne pouvait plus pointer."""
        entry = self._entry({INDEX_D: DOIGT}, like_v5l=True)
        entry.old_bridge = True
        self._map()
        entry.run()
        entry.connect()
        self._task()
        entry.run()
        self.assertFalse(entry.fingers('100055'))
        self.assertEqual(entry.fingers('55'), [INDEX_D], 'Karim peut toujours pointer')
        self.assertIn('Pas confirmé sous le 100055 : Index D', self.old.renumber_note)

    def test_preuve_gardee_si_elle_revient_aussi_en_biodata(self):
        """La même empreinte peut revenir des deux façons, dans n'importe quel ordre."""
        entry = self._entry({INDEX_D: DOIGT}, like_v5l=True)
        self._map()
        entry.run(steps=3)
        entry.send_bio('100055')
        entry.run()
        self.assertNotIn('55', entry.people)

    def test_message_ecarte_par_le_bus(self):
        """Relue dans les deux minutes, une empreinte identique n'arrive pas à Odoo."""
        entry = self._entry({INDEX_D: DOIGT}, like_v5l=True)
        entry.dedup = True
        entry.delivered.clear()
        entry.connect()
        self._map()
        entry.run()
        self.assertIn('55', entry.people)
        self._task()
        entry.run()
        self.assertNotIn('55', entry.people)
        self.assertEqual(entry.fingers('100055'), [INDEX_D])

    def test_reponse_lue_avant_les_donnees(self):
        """Odoo lit chaque sujet à part : le doigt qu'il ne connaît pas peut arriver après le « OK »."""
        entry = self._entry({}, card='0012345', like_v5l=True)
        entry.answer_first = True
        entry.people['55']['bio'][POUCE_D] = AUTRE
        self._map()
        entry.run()
        self.assertEqual(entry.fingers('100055'), [POUCE_D], 'le doigt inconnu a suivi')
        self.assertNotIn('55', entry.people)

    def test_ok_sans_donnee_ne_prouve_rien(self):
        entry = self._entry({INDEX_D: DOIGT}, like_v5l=True)
        entry.forget = True
        self._map()
        entry.run()
        self._task()
        entry.run()
        self.assertEqual(entry.fingers('55'), [INDEX_D], 'Karim peut toujours pointer')
        self.assertIn('Pas confirmé sous le 100055 : Index D', self.old.renumber_note)

    def test_relire_les_empreintes(self):
        entry = self._entry({INDEX_D: DOIGT}, like_v5l=True)
        entry.people['55']['bio'][POUCE_D] = AUTRE
        self.old.action_refresh_biodata()
        entry.run()
        self.assertEqual(self.old.biodata_count, 2)

    # ── Ce qui ne passe pas est signalé ──────────────────────────────

    def test_copie_refusee_l_ancien_reste(self):
        entry = self._entry({INDEX_D: DOIGT})
        entry.refuse = True
        self._map()
        entry.run()
        self.assertEqual(entry.fingers('55'), [INDEX_D], 'Karim peut toujours pointer')
        self.assertFalse(self.orders('DELETE_USER'))
        self.assertIn('Index D', self.old.renumber_note)
        self.assertIn('Entrée', self.karim.zkteco_old_numbers)
        self.assertIn('55', self.karim.zkteco_old_numbers)

    def test_copie_acceptee_mais_pas_gardee(self):
        """« OK » ne prouve rien : seule la pointeuse qui renvoie l'empreinte confirme."""
        entry = self._entry({INDEX_D: DOIGT, POUCE_D: AUTRE})
        entry.forget = True
        self._map()
        entry.run()
        self.assertFalse(self.orders('DELETE_USER'))
        self.assertIn('en cours', self.old.renumber_note)
        self._later()
        self.assertIn('Index D', self.old.renumber_note)

    def test_une_seule_empreinte_sur_deux(self):
        entry = self._entry({INDEX_D: DOIGT, POUCE_D: AUTRE})
        self._map()
        entry.queue = [(cmd, log) for cmd, log in entry.queue if ' NO=5 ' not in cmd]
        entry.run()
        self._later()
        self.assertFalse(self.orders('DELETE_USER'))
        self.assertIn('Pouce D', self.old.renumber_note)
        self.assertNotIn('Index D', self.old.renumber_note)

    def test_recopier(self):
        entry = self._entry({INDEX_D: DOIGT})
        entry.refuse = True
        self._map()
        entry.run()
        entry.refuse = False
        self.old.action_retry_number()
        entry.run()
        self.assertEqual(entry.fingers('100055'), [INDEX_D])
        self.assertNotIn('55', entry.people)

    def test_rien_a_copier(self):
        """Ni empreinte, ni visage, ni badge : peut-être un code, qu'Odoo ne connaît pas."""
        entry = self._entry({})
        self._map()
        entry.run()
        self.assertIn('55', entry.people)
        self._later()
        self.assertIn('code', self.old.renumber_note)
        self.old.action_drop_old_number()
        entry.run()
        self.assertNotIn('55', entry.people)
        self.assertEqual(self.old.state, 'deleted')

    def test_ordre_d_effacer_une_seule_fois(self):
        entry = self._entry({INDEX_D: DOIGT})
        self._map()
        entry.run(steps=4)
        entry.send_bio('100055')
        entry.send_bio('100055')
        entry.run()
        self.assertEqual(self.orders('DELETE_USER'), ['DELETE_USER PIN=55'])

    # ── Le numéro changé depuis la fiche employé ─────────────────────

    def test_numero_change_sur_la_fiche(self):
        """Avant : les pointeuses gardaient l'ancien numéro, inconnu d'Odoo."""
        entry = self._entry({INDEX_D: DOIGT})
        self._map()
        entry.run()
        self.sent.clear()
        self.karim.zkteco_pin = '100077'
        entry.run()
        self.assertEqual(sorted(entry.people), ['100077'])
        self.assertEqual(entry.fingers('100077'), [INDEX_D])

    def test_deux_changements_de_suite(self):
        entry = self._entry({INDEX_D: DOIGT})
        self._map()
        self.karim.zkteco_pin = '100077'
        entry.run()
        self.assertEqual(sorted(entry.people), ['100077'])
        self.assertEqual(entry.fingers('100077'), [INDEX_D])

    def test_numero_change_puis_remis(self):
        """Revenu à son premier numéro : la pointeuse a effacé ce qu'elle avait dessous, il faut recopier."""
        machine = self._entry({INDEX_D: DOIGT})
        self._map()
        machine.run()
        for pin in ('100077', '100055'):
            self.karim.zkteco_pin = pin
            machine.run()
        self.assertEqual({pin: machine.fingers(pin) for pin in machine.people}, {'100055': [INDEX_D]})

    def test_numero_remis_mais_copie_refusee(self):
        machine = self._entry({INDEX_D: DOIGT})
        self._map()
        machine.run()
        self.karim.zkteco_pin = '100077'
        machine.run()
        machine.refuse = True
        self.karim.zkteco_pin = '100055'
        machine.run()
        self.assertEqual(machine.fingers('100077'), [INDEX_D], "l'ancien numéro reste")

    def test_retire_pendant_le_changement(self):
        """Autorisation retirée avant la confirmation : aucun des deux numéros ne reste."""
        entry = self._entry({INDEX_D: DOIGT})
        entry.refuse = True
        self._map()
        entry.run()
        self.karim.zkteco_authorized_device_ids = entry.device
        self.karim.zkteco_authorized_device_ids = False
        entry.run()
        self.assertFalse(entry.people)

    def test_le_filet_finit_un_changement(self):
        """Deux réponses traitées au même instant ne se voient pas : la tâche les rattrape."""
        entry = self._entry({INDEX_D: DOIGT})
        Users = type(self.env['zkteco.device.user'])
        self._map()
        with patch.object(Users, '_zkteco_follow_number', lambda users: None):
            entry.run()
        self.assertFalse(self.orders('DELETE_USER'))
        self.env['zkteco.device.attlog']._cron_resolve_recent()
        entry.run()
        self.assertEqual(sorted(entry.people), ['100055'])

    # ── Les autres pointeuses ────────────────────────────────────────

    def test_un_gabarit_par_doigt(self):
        """Deux pointeuses connaissent le même doigt : la troisième n'en reçoit qu'un."""
        for serial in ('NUMERO0002', 'NUMERO0003'):
            self.machine(serial, custom_name=serial)
            self.env['zkteco.device.user']._upsert(serial, '100055', 'Karim', employee=self.karim)
            self.env['zkteco.device.biodata']._upsert(serial, '100055', 1, 6, DOIGT, True, 0)
        third = self.machine('NUMERO0004', custom_name='Sortie')
        self.karim.zkteco_authorized_device_ids = third.device
        self.assertEqual(len(self.orders('SYNC_BIODATA')), 1)
        third.run()
        self.assertEqual(third.fingers('100055'), [INDEX_D])
