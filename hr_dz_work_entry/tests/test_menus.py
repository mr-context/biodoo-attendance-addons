"""Menu Présences : « Récupérations » est sous « Gestion » (défaut D6 du 26/12/2026)."""
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install', 'dz_work_entry')
class TestMenus(TransactionCase):

    def _menus(self, login, groups):
        user = new_test_user(self.env, login, groups='base.group_user,' + groups)
        return self.env['ir.ui.menu'].with_user(user).load_menus(False)

    def _check_overtime_reachable(self, menus):
        """Odoo n'ouvre plus la page d'un menu dès qu'il a des sous-menus."""
        action = self.env.ref('hr_attendance.hr_attendance_management_action')
        pages = [menu for key, menu in menus.items() if key != 'root'
                 and (menu['action_model'], menu['action_id']) == (action._name, action.id)
                 and not menu['children']]
        self.assertTrue(pages, "les heures supplémentaires à valider ne s'ouvrent plus")

    def test_recuperations_sous_gestion(self):
        menus = self._menus('menus_rh', 'hr.group_hr_user,hr_attendance.group_hr_attendance_manager')
        recovery = self.env.ref('hr_dz_work_entry.menu_hr_dz_recovery').id
        root = self.env.ref('hr_attendance.menu_hr_attendance_root').id
        management = self.env.ref('hr_attendance.menu_hr_attendance_view_attendances_management').id
        self.assertNotIn(recovery, menus[root]['children'])
        self.assertIn(recovery, menus[management]['children'])
        self._check_overtime_reachable(menus)

    def test_heures_a_valider_sans_droit_rh(self):
        self._check_overtime_reachable(self._menus('menus_presences', 'hr_attendance.group_hr_attendance_officer'))
