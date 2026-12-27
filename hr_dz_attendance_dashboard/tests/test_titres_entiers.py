"""D25 : à 1280 points, les titres des colonnes et les noms se lisent en entier."""
from odoo import fields
from odoo.tests import HttpCase, tagged

ACTIONS = [
    'hr_attendance.hr_attendance_action',
    'hr_dz_attendance_anomaly.action_attendance_to_fix',
    'hr_dz_work_entry.hr_attendance_policy_action',
    'hr_dz_work_entry.hr_dz_recovery_action',
    'zkteco_connector.action_zkteco_device_user_pending',
]


@tagged('post_install', '-at_install', 'dz_textes')
class TestTitresEntiers(HttpCase):
    browser_size = '1280x720'

    def test_titres_et_noms(self):
        employee = self.env['hr.employee'].create({'name': 'Rachid Benabderrahmane'})
        self.env['hr.dz.recovery'].create({
            'employee_id': employee.id, 'date': '2026-10-02', 'kind': 'rest_day', 'treatment': 'recovered',
            'worked_hours': 8, 'hours': 8})
        actions = [name for name in ACTIONS if self.env.ref(name, raise_if_not_found=False)]
        self.browser_js('/odoo/action-%s' % actions[0], """(async () => {
            const until = async (find, what) => {
                for (const t0 = Date.now(); Date.now() - t0 < 20000;) {
                    const found = find();
                    if (found) return found;
                    await new Promise((resolve) => setTimeout(resolve, 100));
                }
                throw new Error('introuvable : ' + what);
            };
            const cut = (cell) => [cell, ...cell.querySelectorAll('span, div')]
                .some((el) => el.offsetParent && el.scrollWidth > el.clientWidth + 1);
            const wrong = [];
            for (const action of %s) {
                document.querySelector('.o_list_view')?.classList.add('o_ancienne');
                await odoo.__WOWL_DEBUG__.root.env.services.action.doAction(action,
                    {clearBreadcrumbs: true, additionalContext: {search_default_group_employee: 0}});
                const list = await until(() => document.querySelector('.o_list_view:not(.o_ancienne)'), action);
                await new Promise((resolve) => setTimeout(resolve, 400));
                for (const th of list.querySelectorAll('thead th')) {
                    if (th.textContent.trim() && cut(th)) wrong.push(action + ' : ' + th.textContent.trim());
                }
                for (const td of list.querySelectorAll('td[name=employee_id], td[name=kind]')) {
                    if (td.textContent.includes('Rachid') && cut(td)) wrong.push(action + ' : ' + td.textContent.trim());
                }
            }
            if (wrong.length) throw new Error('coupés : ' + wrong.join(' | '));
            console.log('test successful');
        })().catch((e) => console.error(e.message));""" % actions,
                        ready="!!(window.odoo && odoo.__WOWL_DEBUG__ && document.querySelector('.o_list_view'))",
                        login='admin', timeout=90)

    def test_date_du_titre(self):
        """« Absents du jour — 2026-12-26 » : la date se lit comme partout ailleurs."""
        # Un présent, pas un absent : le test doit passer aussi le week-end.
        employee = self.env['hr.employee'].create({
            'name': 'Présent du jour', 'contract_date_start': '2026-01-01'})
        self.env['hr.attendance'].create({'employee_id': employee.id, 'check_in': fields.Datetime.now()})
        self.browser_js('/odoo/action-hr_attendance.hr_attendance_action', """(async () => {
            const until = async (find, what) => {
                for (const t0 = Date.now(); Date.now() - t0 < 20000;) {
                    const found = find();
                    if (found) return found;
                    await new Promise((resolve) => setTimeout(resolve, 100));
                }
                throw new Error('introuvable : ' + what);
            };
            const card = await until(() => [...document.querySelectorAll('.o_biodoo_stat_card')]
                .find((el) => /Présents|Absents/.test(el.textContent) && /[1-9]/.test(el.textContent)), 'une carte non vide');
            card.click();
            const title = (await until(() => [...document.querySelectorAll('.o_breadcrumb .active, .o_last_breadcrumb_item')]
                .find((el) => el.textContent.includes('du jour')), 'la liste')).textContent;
            if (!/ — \\d\\d\\/\\d\\d\\/\\d{4}/.test(title)) throw new Error('titre : ' + title);
            console.log('test successful');
        })().catch((e) => console.error(e.message));""",
                        ready="!!document.querySelector('.o_list_view')", login='admin', timeout=60)
