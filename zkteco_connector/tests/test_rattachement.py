"""L'assistant « Rattacher » : les suggestions se choisissent (D29)."""
from odoo.tests import Form, HttpCase, TransactionCase, tagged


@tagged('post_install', '-at_install', 'zkteco_rattachement')
class TestRattachement(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.device = cls.env['zkteco.device'].create({'serial_number': 'RATTACHE01', 'custom_name': 'Entrée'})
        cls.employee = cls.env['hr.employee'].create({'name': 'Zoubida Benkhelifa', 'zkteco_pin': '977001'})
        cls.badge = cls.env['zkteco.device.user'].create({
            'device_id': cls.device.id, 'pin': '977002', 'name_on_device': 'ZOUBIDA BENKHELIF'})

    def _open(self, user=None):
        """Ce que fait le navigateur en cliquant « Rattacher »."""
        action = self.badge.with_user(user or self.env.user).action_open_mapping_wizard()
        return self.env[action['res_model']].with_user(user or self.env.user).browse(action.get('res_id'))

    def test_choisir_une_suggestion(self):
        """« Choisir » répondait « Veuillez d'abord enregistrer vos changements »."""
        wizard = self._open()
        self.assertTrue(wizard.exists(), "l'assistant et ses suggestions existent avant d'être affichés")
        self.assertEqual((wizard.pin, wizard.new_emp_name), ('977002', 'ZOUBIDA BENKHELIF'))
        line = wizard.suggestion_line_ids[0]
        self.assertEqual(line.employee_id, self.employee)
        # Le bouton rouvre le même assistant : sans action, Odoo fermerait la fenêtre.
        action = line.action_select()
        self.assertEqual((action['res_model'], action['res_id'], action['target']), (wizard._name, wizard.id, 'new'))
        self.assertEqual(wizard.employee_id, self.employee)
        wizard.action_map()
        self.assertEqual(self.badge.employee_id, self.employee)

    def test_suggestions_de_ses_societes(self):
        """Jamais un salarié d'une société que l'utilisateur ne voit pas."""
        other = self.env['res.company'].create({'name': 'Autre société'})
        self.env['hr.employee'].create({
            'name': 'Zoubida Benkhelif', 'zkteco_pin': '977003', 'company_id': other.id})
        user = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Pointeuses', 'login': 'gest_rattachement', 'group_ids': [
                (6, 0, [self.env.ref('zkteco_connector.group_zkteco_manager').id])]})
        self.assertEqual(self._open(user).suggestion_line_ids[0].employee_id.id, self.employee.id)

    def test_nom_du_nouvel_employe(self):
        """D28 : l'invite de saisie ne prenait rien, l'employé s'appelait « N.SAADI »."""
        action = self.badge.action_open_mapping_wizard()
        with Form(self.env[action['res_model']].browse(action['res_id'])) as form:
            self.assertEqual(form.new_emp_name, 'ZOUBIDA BENKHELIF')
            form.new_emp_name = 'Zoubida Benkhelif'
        form.record.action_create_employee()
        self.assertEqual((self.badge.employee_id.name, self.badge.employee_id.zkteco_pin),
                         ('Zoubida Benkhelif', '977002'))


@tagged('post_install', '-at_install', 'zkteco_rattachement')
class TestRattachementEcran(HttpCase):
    browser_size = '1280x720'

    def test_fenetre_lisible(self):
        """D20 : ouverte déjà défilée, noms proposés coupés, note écrasée dans une colonne."""
        device = self.env['zkteco.device'].create({'serial_number': 'RATTACHE02', 'custom_name': 'Entrée'})
        self.env['hr.employee'].create({'name': 'Abderrahmane Benmohammed Kheireddine', 'zkteco_pin': '977011'})
        badge = self.env['zkteco.device.user'].create({
            'device_id': device.id, 'pin': '977012', 'name_on_device': 'ABDERRAHMANE BENMOHAMMED'})
        self.browser_js('/odoo/zkteco.device.user/%d' % badge.id, """(async () => {
            const until = async (find, what) => {
                for (const t0 = Date.now(); Date.now() - t0 < 15000;) {
                    const found = find();
                    if (found) return found;
                    await new Promise((resolve) => setTimeout(resolve, 100));
                }
                throw new Error('introuvable : ' + what);
            };
            (await until(() => document.querySelector('.o_form_view button[name=action_open_mapping_wizard]'), 'Rattacher')).click();
            const name = await until(() => [...document.querySelectorAll('.modal .o_data_cell[name=emp_name]')]
                .find((cell) => cell.textContent.includes('Kheireddine')), 'la suggestion');
            await new Promise((resolve) => setTimeout(resolve, 500));
            const body = document.querySelector('.modal .modal-body').getBoundingClientRect();
            const seen = (el, what) => {
                const box = el.getBoundingClientRect();
                if (box.top < body.top || box.bottom > body.bottom) throw new Error(what + ' hors de vue');
            };
            seen(document.querySelector('.modal .alert-secondary'), 'la personne');
            seen(name, 'la première suggestion');
            seen(document.querySelector('.modal .o_field_widget[name=employee_id]'), "le choix de l'employé");
            if (name.scrollWidth > name.clientWidth) throw new Error('nom proposé coupé');
            const note = document.querySelector('.modal .o_biodoo_pin_note');
            if (note.getBoundingClientRect().height > 45) throw new Error('note écrasée dans une colonne');
            console.log('test successful');
        })().catch((e) => console.error(e.message));""",
                        ready="!!document.querySelector('.o_form_view button[name=action_open_mapping_wizard]')",
                        login='admin', timeout=60)
