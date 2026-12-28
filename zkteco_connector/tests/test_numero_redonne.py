"""D55 : un numéro redonné à une autre personne. Ni empreinte, ni visage, ni badge, ni pointage de
l'ancienne ne passe à la nouvelle."""
from importlib import util
from pathlib import Path

from odoo import fields
from odoo.tests import TransactionCase, tagged

from .pointeuse_simulee import AvecPointeuses

INDEX = (1, 6, 0)
ALI, SARA, KARIM, NOUVEAU = 'QUxJQUxJ', 'U0FSQVNB', 'S0FSSU1L', 'Tk9VVkVB'
AVANT, APRES = '2026-11-03T07:00:00Z', '2026-11-20T07:00:00Z'


@tagged('post_install', '-at_install', 'zkteco_numero')
class TestNumeroRedonne(AvecPointeuses, TransactionCase):

    def setUp(self):
        super().setUp()
        self.a = self.machine('REDONNE00A', custom_name='Entrée')
        self.b = self.machine('REDONNE00B', custom_name='Atelier')

    def _user(self, machine, pin):
        return self.env['zkteco.device.user'].search([('device_id', '=', machine.device.id), ('pin', '=', pin)])

    def _employee(self, name, pin):
        return self.env['hr.employee'].create({'name': name, 'zkteco_pin': pin})

    def _presences(self, employee):
        return self.env['hr.attendance'].search_count([('employee_id', '=', employee.id)])

    def _freed_on(self, when):
        """Le numéro a été libéré ce jour-là, pas à l'instant."""
        self.env['zkteco.device.old.pin'].search([]).until = when

    def _karim_left(self):
        """Karim (950) a une empreinte, un visage et un badge sur A. Il part, il est archivé sans numéro."""
        self.karim = self._employee('Karim Slimani', '950')
        self.karim.zkteco_authorized_device_ids = self.a.device
        self.a.run()
        self.a.people['950'].update(bio={INDEX: KARIM}, card='00112233')
        self.a.connect()
        self.env['zkteco.device.biophoto']._upsert(self.a.serial, '950', '950.jpg', KARIM)
        self.a.punch('950', AVANT)
        self.karim.zkteco_authorized_device_ids = False
        self.a.run()
        self.assertNotIn('950', self.a.people)
        self.karim.write({'zkteco_pin': False, 'active': False})
        self.env.flush_all()
        self._freed_on('2026-11-10 12:00:00')

    # ── Le numéro d'un salarié parti ─────────────────────────────────

    def test_salarie_parti(self):
        self._karim_left()
        new = self._employee('Nouveau Salarié', '950')
        new.zkteco_authorized_device_ids = self.a.device
        self.a.run()
        user = self._user(self.a, '950')
        self.assertEqual((user.employee_id, user.state, user.name_on_device), (new, 'mapped', 'Nouveau Salarié'))
        self.assertFalse(user.biodata_ids, "l'empreinte de Karim")
        self.assertFalse(user.biophoto_ids, 'la photo de Karim')
        self.assertFalse(user.card, 'le badge de Karim')
        new.zkteco_authorized_device_ids += self.b.device
        self.b.run()
        self.assertEqual(self.b.people['950']['name'], 'Nouveau Salarié')
        self.assertEqual((self.b.people['950']['bio'], self.b.people['950']['card']), ({}, ''))
        self.assertFalse(self.orders('SYNC_BIODATA', 'SYNC_BIOPHOTO'))

    def test_salarie_parti_ses_vieux_pointages(self):
        """La pointeuse les renvoie après coup : ils restent à Karim."""
        self._karim_left()
        self.assertEqual(self._presences(self.karim), 1)
        new = self._employee('Nouveau Salarié', '950')
        new.zkteco_authorized_device_ids = self.a.device
        self.a.run()
        self.a.punch('950', AVANT)
        self.a.punch('950', '2026-11-04T07:00:00Z')
        self.assertEqual((self._presences(self.karim), self._presences(new)), (2, 0))
        self.a.punch('950', APRES)
        self.assertEqual((self._presences(self.karim), self._presences(new)), (2, 1))

    def test_fiche_de_l_ancien_supprimee(self):
        """La fiche de Karim est supprimée d'Odoo : ses vieux pointages ne sont pas au nouveau pour autant."""
        self._karim_left()
        self.env['hr.attendance'].search([('employee_id', '=', self.karim.id)]).unlink()
        self.karim.unlink()
        new = self._employee('Nouveau Salarié', '950')
        new.zkteco_authorized_device_ids = self.a.device
        self.a.run()
        self.a.punch('950', '2026-11-04T07:00:00Z')
        self.assertEqual(self._presences(new), 0)

    def test_gabarit_en_retard(self):
        """Un gabarit envoyé juste avant l'effacement et lu après : la pointeuse ne l'a plus."""
        karim = self._employee('Karim Slimani', '950')
        karim.zkteco_authorized_device_ids = self.a.device
        self.a.run()
        self.a.people['950']['bio'] = {INDEX: KARIM}
        late = dict(self.a.people)
        karim.zkteco_authorized_device_ids = False
        self.a.run()
        self.a.people, now = late, self.a.people
        self.a.send_bio('950')
        self.a.people = now
        karim.zkteco_authorized_device_ids = self.a.device
        self.a.run()
        self.assertEqual(self.a.people['950']['bio'], {INDEX: KARIM})

    def test_empreinte_du_nouveau_est_la_sienne(self):
        self._karim_left()
        new = self._employee('Nouveau Salarié', '950')
        new.zkteco_authorized_device_ids = self.a.device
        self.a.run()
        self.a.people['950']['bio'][INDEX] = NOUVEAU
        self.a.send_bio('950')
        new.zkteco_authorized_device_ids += self.b.device
        self.b.run()
        self.assertEqual(self.b.people['950']['bio'], {INDEX: NOUVEAU})

    def test_la_meme_personne_revient(self):
        """Retiré puis remis sur la pointeuse : Karim retrouve son empreinte et son badge."""
        karim = self._employee('Karim Slimani', '950')
        karim.zkteco_authorized_device_ids = self.a.device
        self.a.run()
        self.a.people['950'].update(bio={INDEX: KARIM}, card='00112233')
        self.a.connect()
        karim.zkteco_authorized_device_ids = False
        self.a.run()
        self.assertEqual(karim.zkteco_enrollment, 'none')
        karim.zkteco_authorized_device_ids = self.a.device
        self.assertEqual(karim.zkteco_enrollment, 'registered', "elle ne l'a pas encore confirmée")
        self.a.run()
        self.assertEqual(karim.zkteco_enrollment, 'enrolled')
        self.assertEqual(self.a.people['950']['bio'], {INDEX: KARIM})
        self.assertEqual(self._user(self.a, '950').card, '00112233')
        self.a.punch('950', AVANT)
        self.assertEqual(self._presences(karim), 1)

    # ── Deux personnes qui échangent leurs numéros ───────────────────

    def test_numeros_croises(self):
        """Ali est au 901 et Sara au 902 sur la pointeuse ; c'est l'inverse dans Odoo."""
        ali, sara = self._employee('Ali Kaci', '902'), self._employee('Sara Mansour', '901')
        self.a.people.update({
            '901': {'name': 'Ali Kaci', 'card': '', 'bio': {INDEX: ALI}, 'photo': ''},
            '902': {'name': 'Sara Mansour', 'card': '', 'bio': {INDEX: SARA}, 'photo': ''}})
        self.a.connect()
        self._user(self.a, '901')._do_map(ali)
        self.a.run()
        self._user(self.a, '902')._do_map(sara)
        self.a.run()
        self.assertEqual({(p['name'], p['bio'].get(INDEX)) for p in self.a.people.values()},
                         {('Ali Kaci', ALI), ('Sara Mansour', SARA)})
        sara.zkteco_authorized_device_ids = self.b.device
        self.b.run()
        self.assertEqual(self.b.people['901']['bio'], {INDEX: SARA})

    # ── Une personne jamais rattachée ────────────────────────────────

    def test_pointages_d_un_inconnu(self):
        """Personne n'a dit qui était le 960. Il est effacé, un salarié reçoit le 960 : les pointages
        de l'inconnu ne deviennent pas les siens, même renvoyés par la pointeuse."""
        self.a.people['960'] = {'name': 'INCONNU', 'card': '', 'bio': {INDEX: KARIM}, 'photo': ''}
        self.a.connect()
        self.a.punch('960', AVANT)
        self._user(self.a, '960').action_delete_from_device()
        self.a.run()
        self._freed_on('2026-11-10 12:00:00')
        new = self._employee('Nouveau Salarié', '960')
        new.zkteco_authorized_device_ids = self.a.device
        self.a.run()
        self.a.punch('960', AVANT)
        self.a.punch('960', '2026-11-04T07:00:00Z')
        self._user(self.a, '960')._zkteco_import_pending()
        self.assertEqual((self._presences(new), self._user(self.a, '960').pending_attlog_count), (0, 0))
        self.assertFalse(self._user(self.a, '960').biodata_ids)
        self.a.punch('960', APRES)
        self.assertEqual(self._presences(new), 1)
        # Le nouveau part à son tour, puis revient : les pointages de l'inconnu ne sont toujours pas à lui.
        new.zkteco_authorized_device_ids = False
        self.a.run()
        self.a.punch('960', '2026-11-05T07:00:00Z')
        new.zkteco_authorized_device_ids = self.a.device
        self.a.run()
        self.a.punch('960', '2026-11-06T07:00:00Z')
        self.assertEqual(self._presences(new), 1)

    def test_l_inconnu_revient(self):
        """Effacé puis réenregistré sous le même nom : ses pointages l'attendent toujours."""
        self.a.people['960'] = {'name': 'LYES AMRANE', 'card': '', 'bio': {}, 'photo': ''}
        self.a.connect()
        self.a.punch('960', AVANT)
        self._user(self.a, '960').action_delete_from_device()
        self.a.run()
        self.a.people['960'] = {'name': 'Lyes Amrane', 'card': '', 'bio': {}, 'photo': ''}
        self.a.send_users()
        lyes = self._employee('Lyes Amrane', '961')
        self._user(self.a, '960')._do_map(lyes)
        self.assertEqual(self._presences(lyes), 1)

    def test_numero_libre_repris_sur_l_ecran(self):
        """Karim (950) quitte A mais travaille toujours. Quelqu'un est enregistré à la main sur A, et la
        pointeuse propose le 950 : ce n'est pas Karim."""
        karim = self._employee('Karim Slimani', '950')
        karim.zkteco_authorized_device_ids = self.a.device
        self.a.run()
        self.a.people['950']['bio'] = {INDEX: KARIM}
        self.a.connect()
        karim.zkteco_authorized_device_ids = False
        self.a.run()
        self.a.people['950'] = {'name': 'OMAR TOUATI', 'card': '', 'bio': {INDEX: NOUVEAU}, 'photo': ''}
        self.a.connect()
        user = self._user(self.a, '950')
        self.assertEqual((user.state, user.employee_id.id, user.name_on_device), ('new', False, 'OMAR TOUATI'))
        self.assertEqual(user.sudo().biodata_ids.mapped('template'), [NOUVEAU.encode()])
        self.a.punch('950', fields.Datetime.now().strftime('%Y-%m-%dT23:59:00Z'))
        self.assertEqual((self._presences(karim), user.pending_attlog_count), (0, 1))

    # ── Mise à jour d'un client en place ─────────────────────────────

    def test_mise_a_jour(self):
        """Les numéros déjà libérés avant la mise à jour sont protégés aussi."""
        karim = self._employee('Karim Slimani', '950')
        self.env['zkteco.device.user'].create([
            {'device_id': self.a.device.id, 'pin': '950', 'name_on_device': 'Karim Slimani',
             'employee_id': karim.id, 'state': 'deleted'},
            {'device_id': self.a.device.id, 'pin': '960', 'name_on_device': 'INCONNU', 'state': 'deleted'}])
        self.env['zkteco.device.biodata'].create({
            'device_user_id': self._user(self.a, '950').id, 'bio_type': '1', 'finger_id': 6, 'valid': True})
        self.env.flush_all()
        path = Path(__file__).parents[1] / 'migrations' / '19.0.3.13.0' / 'post-migrate.py'
        spec = util.spec_from_file_location('migration_redonne', path)
        module = util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for _twice in range(2):
            module.migrate(self.env.cr, '19.0.3.12.2')
        self.env.invalidate_all()
        memory = self.env['zkteco.device.old.pin'].search([('device_id', '=', self.a.device.id)], order='pin')
        self.assertEqual([(row.pin, row.employee_id.id, bool(row.until)) for row in memory],
                         [('950', karim.id, True), ('960', False, True)])
        self.assertFalse(self._user(self.a, '950').biodata_ids.on_device)
