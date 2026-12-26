"""« Tableau des absences » et « Rapport présence » : boutons et titre (D19)."""
from odoo.tests import HttpCase, tagged


@tagged('post_install', '-at_install', 'dz_rapports')
class TestBoutonsDesRapports(HttpCase):
    browser_size = '1280x720'

    def _check(self, action, title, before, after):
        self.browser_js('/odoo/action-hr_dz_attendance_anomaly.action_attendance_to_fix', """(async () => {
            const until = async (find, what) => {
                for (const t0 = Date.now(); Date.now() - t0 < 20000;) {
                    const found = find();
                    if (found) return found;
                    await new Promise((resolve) => setTimeout(resolve, 100));
                }
                throw new Error('introuvable : ' + what);
            };
            const buttons = () => [...document.querySelectorAll('.modal footer button')]
                .filter((b) => b.offsetParent).map((b) => b.textContent.trim());
            const same = (found, wanted, when) => {
                if (JSON.stringify(found) !== JSON.stringify(wanted)) throw new Error(when + ' : ' + found.join(' | '));
            };
            odoo.__WOWL_DEBUG__.root.env.services.action.doAction(%r, {additionalContext: {active_id: %d}});
            const start = await until(() => document.querySelector('.modal footer button[name=action_analyze]'), 'la fenêtre');
            same(buttons(), %s, 'avant');
            start.click();
            await until(() => document.querySelector('.modal .o_data_row'), 'le résultat');
            same(buttons(), %s, 'après');
            same([document.querySelector('.modal .modal-title').textContent.trim()], [%r], 'titre');
            console.log('test successful');
        })().catch((e) => console.error(e.message));""" % (action, self.employee.id, before, after, title),
                        ready="!!(window.odoo && odoo.__WOWL_DEBUG__ && document.querySelector('.o_list_view'))",
                        login='admin', timeout=90)

    def setUp(self):
        super().setUp()
        self.employee = self.env['hr.employee'].create({
            'name': 'Rapport à l’écran', 'contract_date_start': '2026-01-01',
            'resource_calendar_id': self.env.company.resource_calendar_id.id})

    def test_tableau_des_absences(self):
        self._check('hr_dz_attendance_anomaly.action_absence_report', 'Tableau des absences',
                    ['Générer le tableau', 'Annuler'], ['Nouvelle analyse', 'Fermer'])

    def test_rapport_presence(self):
        self._check('hr_dz_attendance_anomaly.action_anomaly_report_employee', 'Rapport présence',
                    ['Analyser', 'Annuler'], ['Nouvelle analyse', 'Voir les pointages', 'Imprimer (PDF)', 'Fermer'])
