"""L'assistant « Rattacher » : les suggestions se choisissent (D29)."""
from odoo.tests import TransactionCase, tagged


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
