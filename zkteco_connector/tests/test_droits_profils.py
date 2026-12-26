"""Droits des profils RH sur ce que le module ajoute (simulation RH du 01/10/2026).

Chaque test rejoue un blocage réellement subi : un profil ouvre son écran et
lit chaque champ affiché ; aucune erreur d'accès ne doit survenir.
"""
from unittest.mock import patch

from lxml import etree

from odoo.tests import TransactionCase, tagged

from ..models.zkteco_device import ZktecoDevice


@tagged('post_install', '-at_install', 'droits_profils')
class TestDroitsProfils(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # PIN explicite : le PIN automatique (max des badges connus + 1) dépend
        # des données de la base et pouvait tomber sur « 36 », réservé plus bas
        # par test_rattachement_sans_bridge.
        cls.employee = cls.env['hr.employee'].create({'name': 'Salarié droits', 'zkteco_pin': '9036'})
        device = cls.env['zkteco.device'].create({'serial_number': 'DROITS0001'})
        cls.env['zkteco.device.user'].create({'device_id': device.id, 'pin': '1036', 'name_on_device': 'BADGE 1036'})
        cls.env['zkteco.device.attlog'].create({
            'device_id': device.id, 'pin': '1036', 'timestamp': '2026-10-05 07:58:19', 'status': 0,
            'verify_mode': '4'})

    def _user(self, *groups):
        return self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Profil %s' % len(groups), 'login': 'profil_%s' % '_'.join(g.split('.')[-1] for g in groups),
            'group_ids': [(6, 0, [self.env.ref(g).id for g in ('base.group_user',) + groups])]})

    def _open(self, model, kind, user, record=None):
        """Comme le navigateur : la vue, puis chaque champ du modèle lu (les champs
        des sous-listes imbriquées appartiennent à un autre modèle : ignorés)."""
        M = self.env[model].with_user(user)
        arch = etree.fromstring(M.get_views([(False, kind)])['views'][kind]['arch'])
        names = set()
        for node in arch.iter('field'):
            if any(a.tag in ('list', 'form', 'kanban') for a in list(node.iterancestors())[:-1]):
                continue
            if node.get('name') in M._fields:
                names.add(node.get('name'))
        recs = (record or M.search([], limit=3)).with_user(user)
        recs.read(sorted(names))

    def test_rh_sans_droit_pointeuses_ouvre_la_fiche_employe(self):
        """T03 : la fiche employé plantait (zkteco_device_user_ids) pour un RH."""
        for groups in (('hr.group_hr_user',),):
            user = self._user(*groups)
            self._open('hr.employee', 'form', user, self.employee)

    def test_consultation_pointeuses_ouvre_les_utilisateurs_de_pointeuses(self):
        """Les compteurs biométriques plantaient pour le profil Consultation."""
        user = self._user('zkteco_connector.group_zkteco_user')
        self._open('zkteco.device.user', 'list', user)
        self._open('zkteco.device.user', 'form', user)
        rec = self.env['zkteco.device.user'].with_user(user).search([], limit=1)
        self.assertEqual(rec.biodata_count, 0)

    def test_pointages_bruts_lisibles_mode_et_nom(self):
        """Le chargé de pointage voit le mode en clair et le nom du badge."""
        user = self._user('zkteco_connector.group_zkteco_user')
        log = self.env['zkteco.device.attlog'].with_user(user).search([('pin', '=', '1036')])
        self._open('zkteco.device.attlog', 'list', user)
        self.assertEqual(log.verify_label, 'Carte')
        self.assertEqual(log.device_user_name, 'BADGE 1036')

    def test_import_ne_reserve_pas_de_pin(self):
        """À l'import d'un fichier client, aucun PIN arbitraire n'est réservé."""
        emp = self.env['hr.employee'].with_context(import_file=True).create({'name': 'Importé'})
        self.assertFalse(emp.zkteco_pin)
        created = self.env['hr.employee'].create({'name': 'Créé à la main'})
        self.assertTrue(created.zkteco_pin)

    def test_rattachement_sans_bridge(self):
        """Bridge injoignable : le rattachement d'un badge s'enregistre, ses
        pointages sont importés, l'ordre à la pointeuse part en outbox (09/10)."""
        emp = self.env['hr.employee'].create({'name': 'Badge 1036', 'zkteco_pin': '36'})
        du = self.env['zkteco.device.user'].search([('pin', '=', '1036')])
        du._do_map(emp)          # aucun service NATS dans les tests
        self.assertEqual(du.employee_id, emp)
        self.assertEqual(
            self.env['zkteco.device.attlog'].search([('pin', '=', '1036')]).mapped('state'), ['imported'])
        self.assertIn('pending_publish', self.env['zkteco.device.cmd.log'].search(
            [('device_id', '=', du.device_id.id)]).mapped('state'))

    def test_fiche_employe_avec_empreintes_badge(self):
        """T49 : un RH du groupe Pointeuses ouvre la fiche d'un salarié dont le
        badge porte des empreintes (gabarits réservés à l'administrateur)."""
        emp = self.env['hr.employee'].create({'name': 'Avec empreintes', 'zkteco_pin': '1037'})
        du = self.env['zkteco.device.user'].create({
            'device_id': self.env['zkteco.device'].search([('serial_number', '=', 'DROITS0001')]).id,
            'pin': '1037', 'employee_id': emp.id, 'state': 'mapped'})
        self.env['zkteco.device.biodata'].create({
            'device_user_id': du.id, 'employee_id': emp.id, 'bio_type': '1', 'finger_id': 6, 'valid': True})
        user = self._user('hr.group_hr_user', 'zkteco_connector.group_zkteco_user')
        self._open('hr.employee', 'form', user, emp)
        self.assertTrue(emp.with_user(user).biometric_matrix_html, "le tableau s'affiche, sans erreur d'accès")

    def _presence_d_un_salarie_gere(self, user):
        """Une présence avec une pause et une photo, d'un salarié dont `user` est responsable."""
        self.employee.attendance_manager_id = user
        attendance = self.env['hr.attendance'].create({
            'employee_id': self.employee.id, 'check_in': '2026-10-05 08:00:00', 'check_out': '2026-10-05 16:00:00'})
        self.env['zkteco.attendance.break'].create({
            'employee_id': self.employee.id, 'attendance_id': attendance.id, 'source': 'manual',
            'break_start': '2026-10-05 12:00:00', 'break_end': '2026-10-05 12:30:00'})
        self.env['zkteco.attphoto'].create({
            'employee_pin': '9036', 'device_sn': 'DROITS0001', 'captured_at': '2026-10-05 08:00:00',
            'file_name': 'photo.jpg', 'attendance_id': attendance.id})
        self.env.invalidate_all()       # comme un nouvel appel du navigateur : rien en mémoire
        return attendance

    def test_responsable_des_presences_sans_droit_pointeuses(self):
        """D15 : « Erreur d'accès » dès qu'il dépliait un mois ou ouvrait une présence."""
        user = self._user('hr_attendance.group_hr_attendance_officer')
        attendance = self._presence_d_un_salarie_gere(user)
        for kind in ('list', 'form', 'kanban'):
            with self.subTest(vue=kind):
                self._open('hr.attendance', kind, user, attendance)
        arch = self.env['hr.attendance'].with_user(user).get_views([(False, 'form')])['views']['form']['arch']
        self.assertNotIn('Photos de vérification', arch, 'photos réservées au droit Pointeuses')
        self.assertNotIn('string="Pauses"', arch, "pas de titre au-dessus d'une liste absente")

    def test_consultation_pointeuses_voit_pauses_et_photos(self):
        """Le droit Pointeuses garde ses deux listes sur la présence."""
        user = self._user('hr_attendance.group_hr_attendance_officer', 'zkteco_connector.group_zkteco_user')
        attendance = self._presence_d_un_salarie_gere(user)
        self._open('hr.attendance', 'form', user, attendance)
        arch = self.env['hr.attendance'].with_user(user).get_views([(False, 'form')])['views']['form']['arch']
        self.assertIn('name="break_ids"', arch)
        self.assertIn('name="attphoto_ids"', arch)
        self.assertEqual(attendance.with_user(user).attphoto_count, 1)

    def test_enroler_montre_seulement_a_qui_peut_enroler(self):
        """Un RH voyait « Enrôler » et recevait un refus d'accès en cliquant."""
        wizards = {'action_zkteco_enroll': 'zkteco.enroll.wizard',
                   'action_zkteco_enroll_face': 'zkteco.enroll.face.wizard'}
        for groups in (('hr.group_hr_user',), ('hr.group_hr_user', 'zkteco_connector.group_zkteco_manager'),
                       ('hr.group_hr_user', 'base.group_system')):
            user = self._user(*groups)
            arch = etree.fromstring(
                self.env['hr.employee'].with_user(user).get_views([(False, 'form')])['views']['form']['arch'])
            for action, wizard in wizards.items():
                with self.subTest(groupes=groups, bouton=action):
                    self.assertEqual(bool(arch.xpath("//button[@name='%s']" % action)),
                                     self.env[wizard].with_user(user).has_access('create'))

    def test_responsable_des_presences_lit_les_pauses_de_ses_salaries(self):
        """« Pauses non conformes » du bandeau répondait « Erreur d'accès »."""
        user = self._user('hr_attendance.group_hr_attendance_officer')
        attendance = self._presence_d_un_salarie_gere(user)
        other = self.env['hr.employee'].create({'name': "Salarié d'un autre responsable"})
        Break = self.env['zkteco.attendance.break']
        mine = Break.search([('attendance_id', '=', attendance.id)])
        theirs = Break.create({'employee_id': other.id, 'source': 'manual',
                               'break_start': '2026-10-05 12:00:00', 'break_end': '2026-10-05 12:30:00'})
        for kind in ('list', 'form'):
            self._open('zkteco.attendance.break', kind, user, mine)
        self.assertEqual(Break.with_user(user).search([('id', 'in', (mine + theirs).ids)]), mine)
        self.assertFalse(Break.with_user(user).has_access('write'))
        for groups in (('hr_attendance.group_hr_attendance_user',),
                       ('hr_attendance.group_hr_attendance_officer', 'zkteco_connector.group_zkteco_user')):
            wide = self._user(*groups)
            self.assertEqual(len(Break.with_user(wide).search([('id', 'in', (mine + theirs).ids)])), 2, groups)

    def test_fiche_employe_avec_pointeuse_d_une_autre_societe(self):
        """Une pointeuse approuvée dans une autre société bloquait la fiche employé
        (« Erreur d'accès ») pour tout RH limité à sa société."""
        other = self.env['res.company'].create({'name': 'Autre société'})
        here, elsewhere = self.env['zkteco.device'].create([
            {'serial_number': 'SOCIETE01', 'state': 'approved', 'device_kind': 'ta'},
            {'serial_number': 'SOCIETE02', 'state': 'approved', 'device_kind': 'ta', 'company_id': other.id}])
        user = self._user('hr.group_hr_manager', 'zkteco_connector.group_zkteco_manager')
        self.env.flush_all()
        self.env.invalidate_all()
        self._open('hr.employee', 'form', user, self.employee)
        available = self.employee.with_user(user).zkteco_available_device_ids
        self.assertIn(here, available)
        self.assertNotIn(elsewhere, available)
        # Avec les deux sociétés cochées en haut de l'écran, les deux pointeuses.
        user.company_ids += other
        available = self.employee.with_user(user).with_context(
            allowed_company_ids=(self.env.company + other).ids).zkteco_available_device_ids
        self.assertIn(elsewhere, available)

    def test_employe_autorise_dans_une_autre_societe(self):
        """Autorisé aussi sur la pointeuse d'une autre société : la fiche s'ouvre, et les
        ordres « à toutes les pointeuses » ne partent pas chez les autres sociétés."""
        other = self.env['res.company'].create({'name': 'Autre société'})
        elsewhere = self.env['zkteco.device'].create({
            'serial_number': 'SOCIETE03', 'state': 'approved', 'device_kind': 'ta', 'company_id': other.id})
        user = self._user('hr.group_hr_manager', 'zkteco_connector.group_zkteco_manager')
        sent = []
        with patch.object(ZktecoDevice, '_send_command',
                          lambda device, cmd, soft=False: sent.append(device.serial_number)):
            self.employee.with_user(user).action_zkteco_sync()
            self.assertNotIn('SOCIETE03', sent)
            self.employee.zkteco_authorized_device_ids = elsewhere
            self.env.flush_all()
            self.env.invalidate_all()
            self._open('hr.employee', 'form', user, self.employee)
            self.assertFalse(self.employee.with_user(user).zkteco_authorized_device_ids & elsewhere)
            # Supprimer l'employé l'efface partout où il est, autorisations comprises.
            sent.clear()
            self.employee.with_user(user).action_zkteco_remove()
        self.assertEqual(sent, ['SOCIETE03'])
        self.assertFalse(self.employee.zkteco_authorized_device_ids)
