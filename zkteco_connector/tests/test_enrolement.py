"""Enrôler, autoriser, effacer : la fiche employé dit ce que les pointeuses ont
vraiment (défauts D9, D10, D12, D13 et D14 du 26/12/2026)."""
from unittest.mock import patch

from odoo.tests import Form, HttpCase, TransactionCase, tagged

from ..models.zkteco_device import ZktecoDevice


@tagged('post_install', '-at_install', 'zkteco_enrolement')
class TestEnrolement(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['zkteco.device'].search([]).write({'state': 'rejected'})    # que les nôtres
        cls.a, cls.b, cls.c = cls.env['zkteco.device'].create([
            {'serial_number': 'ENROL000%s' % n, 'custom_name': 'Pointeuse %s' % n, 'state': 'approved',
             'device_kind': 'ta'} for n in 'ABC'])
        cls.employee = cls.env['hr.employee'].create({'name': 'Samia Kaci', 'zkteco_pin': '9101'})

    def setUp(self):
        super().setUp()
        self.sent = []
        self.startPatcher(patch.object(
            ZktecoDevice, '_send_command',
            lambda device, cmd, soft=False: self.sent.append((device.custom_name[-1], cmd))))
        # L'assistant refuse de partir sans service NATS.
        self.startPatcher(patch('odoo.addons.core_nats.services.nats_service.get_service', lambda: True))

    def _deleted(self):
        return sorted((name, cmd) for name, cmd in self.sent if cmd.startswith('DELETE_USER'))

    def _wizard(self, **vals):
        return self.env['zkteco.enroll.wizard'].create({'employee_id': self.employee.id, **vals})

    def _finger(self, device, valid=True):
        """La pointeuse renvoie une empreinte, comme après un enrôlement réussi."""
        self.env['zkteco.device.biodata']._upsert(device.serial_number, '9101', 1, 6, 'QUJD', valid, 0)

    def _registered(self, device):
        """Enregistrée sur l'appareil lui-même, puis rattachée par le RH."""
        Users = self.env['zkteco.device.user']
        Users._upsert(device.serial_number, '9101', 'Samia', 0, '')
        Users.search([('device_id', '=', device.id), ('pin', '=', '9101')])._do_map(self.employee)

    def _confirm_deletion(self, device):
        self.env['zkteco.ta.handler']._reflect_user_deletion(
            device.serial_number, 'DATA DELETE USERINFO PIN=9101')

    # ── D10 : enrôler autorise ───────────────────────────────────────

    def test_enroler_autorise_la_pointeuse(self):
        self._wizard(enroll_type='fp', device_id=self.a.id).action_confirm()
        self.assertEqual(self.employee.zkteco_authorized_device_ids, self.a)
        verbs = [(name, cmd.split()[0]) for name, cmd in self.sent]
        self.assertEqual(verbs, [('A', 'ENROLL_USER'), ('A', 'ENROLL_FP')], 'rien envoyé deux fois')

    def test_enroler_garde_les_autorisations_existantes(self):
        self.employee.zkteco_authorized_device_ids = self.b
        self._wizard(enroll_type='sync', all_devices=False, device_ids=[(6, 0, self.a.ids)]).action_confirm()
        self.assertEqual(self.employee.zkteco_authorized_device_ids, self.a + self.b)

    def test_enroler_tout_le_monde_autorise(self):
        self.a.action_enroll_all_employees()
        self.assertIn(self.a, self.employee.zkteco_authorized_device_ids)
        self.assertEqual({cmd.split()[0] for _name, cmd in self.sent}, {'ENROLL_USER'})

    def test_supprimer_par_l_assistant_retire_l_autorisation(self):
        self.employee.zkteco_authorized_device_ids = self.a + self.b
        self.sent.clear()
        self._wizard(enroll_type='remove', all_devices=False, device_ids=[(6, 0, self.a.ids)]).action_confirm()
        self.assertEqual(self.employee.zkteco_authorized_device_ids, self.b)
        self.assertEqual(self._deleted(), [('A', 'DELETE_USER PIN=9101')], 'une seule commande')

    def test_enregistre_sans_autorisation_la_fiche_le_dit(self):
        """Enrôlé sur l'appareil lui-même : il peut pointer, l'écran ne dit plus le contraire."""
        self.assertFalse(self.employee.zkteco_unlisted_devices)
        self._registered(self.b)
        self.assertIn('Pointeuse B', self.employee.zkteco_unlisted_devices)
        self.employee.zkteco_authorized_device_ids = self.b
        self.assertFalse(self.employee.zkteco_unlisted_devices)

    # ── D10 : supprimer efface partout ───────────────────────────────

    def test_supprimer_efface_partout_ou_il_est(self):
        """Autorisé sur A, enrôlé aussi sur B : il restait sur B."""
        self.employee.zkteco_authorized_device_ids = self.a
        self._registered(self.b)
        self.sent.clear()
        self.employee.action_zkteco_remove()
        self.assertEqual(self._deleted(), [('A', 'DELETE_USER PIN=9101'), ('B', 'DELETE_USER PIN=9101')])
        self.assertFalse(self.employee.zkteco_authorized_device_ids)

    def test_supprimer_efface_aussi_l_ancien_numero(self):
        """Encore connu de B sous un ancien numéro local : c'est ce numéro qu'il faut effacer."""
        self.env['zkteco.device.user'].create({
            'device_id': self.b.id, 'pin': '77', 'employee_id': self.employee.id, 'state': 'mapped'})
        self.employee.action_zkteco_remove()
        self.assertEqual(self._deleted(), [('B', 'DELETE_USER PIN=77')])

    def test_reenrole_apres_effacement(self):
        """Effacé de B puis réenrôlé sur B : la suppression suivante ne l'oublie pas."""
        Users = self.env['zkteco.device.user']
        self._registered(self.b)
        self._confirm_deletion(self.b)
        user = self.employee.zkteco_device_user_ids
        self.assertEqual(user.state, 'deleted')
        Users._upsert(self.b.serial_number, '9101', '', 0, '', on_device=False)
        self.assertEqual(user.state, 'deleted', "un vieux pointage renvoyé n'est pas un enrôlement")
        Users._upsert(self.b.serial_number, '9101', 'Samia', 0, '')
        self.assertEqual(user.state, 'mapped')
        self.employee.action_zkteco_remove()
        self.assertEqual(self._deleted(), [('B', 'DELETE_USER PIN=9101')])

    # ── D9 : « Enrôlé » veut dire une empreinte, un visage ou une paume ─

    def test_statut_suit_ce_que_la_pointeuse_a(self):
        self.assertEqual(self.employee.zkteco_enrollment, 'none', "un numéro ne suffit pas")
        self.employee.zkteco_authorized_device_ids = self.a
        self.assertEqual(self.employee.zkteco_enrollment, 'registered')
        self._finger(self.a, valid=False)
        self.assertEqual(self.employee.zkteco_enrollment, 'registered', 'gabarit refusé')
        self._finger(self.a)
        self.assertEqual(self.employee.zkteco_enrollment, 'enrolled')
        self.assertIn('valide', self.employee.biometric_matrix_html)
        self._confirm_deletion(self.a)
        self.assertEqual(self.employee.zkteco_enrollment, 'none')
        self.assertIn('Aucune biométrie', self.employee.biometric_matrix_html)

    def test_le_nom_de_la_pointeuse_reste_du_texte(self):
        """D83 : « Atelier <Nord> » perdait sa fin dans le tableau de la fiche."""
        self.a.custom_name = 'Atelier <Nord> & Sud'
        self.employee.zkteco_authorized_device_ids = self.a
        self._finger(self.a)
        self.assertIn('Atelier &lt;Nord&gt; &amp; Sud', self.employee.biometric_matrix_html)

    # ── D12, D13 : l'assistant ───────────────────────────────────────

    def test_assistant_montre_l_employe_et_propose_l_index_droit(self):
        action = self.employee.action_zkteco_enroll()
        form = Form(self.env['zkteco.enroll.wizard'].with_context(**action['context']))
        self.assertEqual((form.employee_name, form.employee_pin), ('Samia Kaci', '9101'))
        self.assertEqual(dict(self.env['zkteco.enroll.wizard']._fields['finger_index'].selection)[form.finger_index],
                         'Index droit')


@tagged('post_install', '-at_install', 'zkteco_enrolement')
class TestFichePointeuses(HttpCase):
    browser_size = '1280x720'

    def test_autoriser_puis_retirer_reste_sur_l_onglet(self):
        """D14 : la fiche se rouvrait sur l'onglet Travail, une fois de plus dans le fil d'Ariane."""
        self.env['zkteco.device'].search([]).write({'state': 'rejected'})
        self.env['zkteco.device'].create({
            'serial_number': 'ENROL000D', 'custom_name': 'Pointeuse D', 'state': 'approved', 'device_kind': 'ta'})
        employee = self.env['hr.employee'].create({'name': 'Samia Kaci', 'zkteco_pin': '9102'})
        self.browser_js('/odoo/employees/%d' % employee.id, """(async () => {
            const until = (find, what) => new Promise((resolve, reject) => {
                const t0 = Date.now();
                (function poll() {
                    const found = find();
                    if (found) return resolve(found);
                    if (Date.now() - t0 > 15000) return reject(new Error('introuvable : ' + what));
                    setTimeout(poll, 100);
                })();
            });
            const list = (name) => document.querySelector(`.o_field_widget[name=${name}]`);
            const row = (name) => list(name)?.querySelector('.o_data_row');
            const crumbs = () => document.querySelectorAll('.o_breadcrumb .breadcrumb-item, .o_breadcrumb .o_last_breadcrumb_item').length;
            const inPlace = (when) => {
                const tab = document.querySelector('.o_notebook .nav-link.active').textContent.trim();
                if (tab !== 'ZKTeco') throw new Error(`${when} : onglet ${tab}`);
                if (crumbs() !== before) throw new Error(`${when} : ${crumbs()} niveaux au lieu de ${before}`);
            };
            (await until(() => document.querySelector('.o_notebook .nav-link[name=zkteco]'), 'onglet ZKTeco')).click();
            const before = crumbs();
            (await until(() => row('zkteco_available_device_ids')?.querySelector('button[name=action_add_to_authorized]'),
                         'Autoriser')).click();
            await until(() => row('zkteco_authorized_device_ids'), 'la pointeuse autorisée');
            inPlace('Autoriser');
            row('zkteco_authorized_device_ids').querySelector('button[name=action_remove_from_authorized]').click();
            (await until(() => document.querySelector('.modal .btn-primary'), 'la confirmation')).click();
            await until(() => list('zkteco_authorized_device_ids') && !row('zkteco_authorized_device_ids'), 'le retrait');
            inPlace('Retirer');
            console.log('test successful');
        })().catch((e) => console.error(e.message));""",
                        ready="!!document.querySelector('.o_form_view .o_notebook')", login='admin', timeout=60)
        self.assertFalse(employee.zkteco_authorized_device_ids)

    def test_assistant_affiche_nom_et_numero(self):
        """D12 : le bandeau de l'assistant ne montrait que « PIN : »."""
        employee = self.env['hr.employee'].create({'name': 'Samia Kaci', 'zkteco_pin': '9103'})
        self.browser_js('/odoo/employees/%d' % employee.id, """(async () => {
            const until = async (find, what) => {
                for (const t0 = Date.now(); Date.now() - t0 < 15000;) {
                    const found = find();
                    if (found) return found;
                    await new Promise((resolve) => setTimeout(resolve, 100));
                }
                throw new Error('introuvable : ' + what);
            };
            (await until(() => document.querySelector('.o_notebook .nav-link[name=zkteco]'), 'onglet ZKTeco')).click();
            (await until(() => document.querySelector('.tab-pane.active button[name=action_zkteco_enroll]'), 'Enrôler')).click();
            const banner = await until(() => document.querySelector('.modal .o_form_view .alert-info'), "l'assistant");
            const text = banner.textContent.replace(/\\s+/g, ' ').trim();
            if (!text.includes('Samia Kaci') || !text.includes('9103')) throw new Error('bandeau : ' + text);
            console.log('test successful');
        })().catch((e) => console.error(e.message));""",
                        ready="!!document.querySelector('.o_form_view .o_notebook')", login='admin', timeout=60)
