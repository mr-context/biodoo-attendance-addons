"""« Tableau des absences » et « Rapport présence » : boutons, titre (D19), journée en cours (D26),
impression du tableau (D33)."""
from datetime import datetime

from freezegun import freeze_time

from odoo.tests import HttpCase, TransactionCase, tagged


@tagged('post_install', '-at_install', 'dz_rapports')
class TestJourneeEnCours(TransactionCase):

    def _report(self, now, *spans):
        employee = self.env['hr.employee'].create({
            'name': 'Encore au travail', 'tz': 'Africa/Algiers', 'contract_date_start': '2026-01-01',
            'resource_calendar_id': self.env['resource.calendar'].create({
                'name': '8 h - 16 h', 'tz': 'Africa/Algiers', 'attendance_ids': [(5, 0, 0)] + [
                    (0, 0, {'name': 'Jour', 'dayofweek': str(day), 'hour_from': 8, 'hour_to': 16,
                            'day_period': 'morning'}) for day in range(5)]}).id})
        employee.version_id.work_entry_source = 'attendance'
        with freeze_time(now):
            self.env['hr.attendance'].create([
                {'employee_id': employee.id, 'check_in': start, 'check_out': stop} for start, stop in spans])
            report = self.env['attendance.anomaly.report'].create({
                'employee_id': employee.id, 'date_from': '2026-10-05', 'date_to': '2026-10-06'})
            report.action_analyze()
        return report

    HIER = (datetime(2026, 10, 5, 7, 0), datetime(2026, 10, 5, 15, 0))

    def test_la_journee_en_cours_ne_compte_pas(self):
        """D26 : imprimée à 10 h, la feuille annonçait un déficit d'une journée."""
        report = self._report('2026-10-06 09:00:00', self.HIER, (datetime(2026, 10, 6, 7, 0), False))
        self.assertEqual((report.total_scheduled_hours, report.total_worked_hours, report.delta_hours), (8, 8, 0))
        self.assertEqual(report.line_ids.mapped('in_progress'), [False, True])
        self.assertEqual(report.total_present, 2)
        html = self.env['ir.actions.report']._render_qweb_html(
            'hr_dz_attendance_anomaly.report_attendance_sheet_document', report.ids)[0].decode()
        self.assertIn('Journée en cours', html)

    def test_sorti_dejeuner_puis_journee_finie(self):
        matin = (datetime(2026, 10, 6, 7, 0), datetime(2026, 10, 6, 11, 0))
        self.assertEqual(self._report('2026-10-06 11:30:00', self.HIER, matin).delta_hours, 0)
        # La journée prévue est passée : les 4 heures manquantes comptent.
        self.assertEqual(self._report('2026-10-06 15:30:00', self.HIER, matin).delta_hours, -4)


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
            await new Promise((resolve) => setTimeout(resolve, 400));
            const textWidth = (th) => {
                const copy = document.createElement('span');
                copy.style.cssText = 'position:absolute;white-space:nowrap;font:' + getComputedStyle(th).font;
                copy.textContent = th.textContent.trim();
                document.body.append(copy);
                const width = copy.offsetWidth;
                copy.remove();
                return width;
            };
            same([...document.querySelectorAll('.modal thead th')].filter((th) => th.textContent.trim()
                && textWidth(th) > th.clientWidth - 8).map((th) => th.textContent.trim()), [], 'titres coupés (D25)');
            same([...document.querySelectorAll('.modal .o_data_row td[name=employee_id]')].filter((td) =>
                textWidth(td) > td.clientWidth - 8).map((td) => td.textContent.trim()), [], 'noms coupés');
            const table = document.querySelector('.modal .o_list_renderer');
            if (table.scrollWidth > table.clientWidth + 1) throw new Error('la liste défile en largeur');
            console.log('test successful');
        })().catch((e) => console.error(e.message));""" % (action, self.employee.id, before, after, title),
                        ready="!!(window.odoo && odoo.__WOWL_DEBUG__ && document.querySelector('.o_list_view'))",
                        login='admin', timeout=90)

    def setUp(self):
        super().setUp()
        self.employee = self.env['hr.employee'].create({
            'name': 'Rachid Benabderrahmane', 'contract_date_start': '2026-01-01',
            'resource_calendar_id': self.env.company.resource_calendar_id.id})

    def test_tableau_des_absences(self):
        self._check('hr_dz_attendance_anomaly.action_absence_report', 'Tableau des absences',
                    ['Générer le tableau', 'Annuler'], ['Nouvelle analyse', 'Imprimer (PDF)', 'Fermer'])

    def test_rapport_presence(self):
        self._check('hr_dz_attendance_anomaly.action_anomaly_report_employee', 'Rapport présence',
                    ['Analyser', 'Annuler'], ['Nouvelle analyse', 'Voir les pointages', 'Imprimer (PDF)', 'Fermer'])


@tagged('post_install', '-at_install', 'dz_rapports')
class TestImpressionDesAbsences(TransactionCase):
    """D33 : le tableau des absences s'imprime, comme la feuille de présence."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env['res.company'].create({'name': 'Briqueterie du Sahel'})
        cls.env.user.write({'company_ids': [(4, cls.company.id)]})
        calendar = cls.env['resource.calendar'].create({
            'name': '8 h - 16 h', 'tz': 'Africa/Algiers', 'company_id': cls.company.id,
            'attendance_ids': [(5, 0, 0)] + [
                (0, 0, {'name': 'Jour', 'dayofweek': str(day), 'hour_from': 8, 'hour_to': 16,
                        'day_period': 'morning'}) for day in range(5)]})
        cls.employees = cls.env['hr.employee']
        for name in ('Zohra Aït-Ouali', 'Abdelkader Benabderrahmane'):
            employee = cls.env['hr.employee'].create({
                'name': name, 'tz': 'Africa/Algiers', 'company_id': cls.company.id,
                'resource_calendar_id': calendar.id})
            employee.version_id.write({
                'contract_date_start': '2026-01-01', 'resource_calendar_id': calendar.id,
                'work_entry_source': 'attendance'})
            cls.employees |= employee
        # Du 5 au 7 octobre : la première absente un jour, le second absent trois jours.
        cls.env['hr.attendance'].create([
            {'employee_id': cls.employees[0].id, 'check_in': datetime(2026, 10, day, 7),
             'check_out': datetime(2026, 10, day, 15)} for day in (5, 6)])

    def _analysed(self, employees=None):
        with freeze_time('2026-10-20 12:00:00'):
            report = self.env['attendance.absence.report'].with_company(self.company).create({
                'date_from': '2026-10-05', 'date_to': '2026-10-07',
                'employee_ids': [(6, 0, (employees or self.employees).ids)]})
            report.action_analyze()
        return report

    def _html(self, report):
        return self.env['ir.actions.report']._render_qweb_html(
            'hr_dz_attendance_anomaly.report_absence_table_document', report.ids)[0].decode()

    def test_tableau_imprime(self):
        html = self._html(self._analysed())
        for text in ('Tableau des absences', 'Briqueterie du Sahel', '05/10/2026', '07/10/2026',
                     'Zohra Aït-Ouali', 'Abdelkader Benabderrahmane', '100,0', '33,3'):
            self.assertIn(text, html)
        for title in ('Employé', 'Département', 'Jours ouvrés', 'Présences', 'Absences', 'Congés', 'Retards',
                      'Départs anticipés', "Taux d'absence"):
            self.assertRegex(html, r'<th[^>]*>\s*%s' % title)
        self.assertLess(html.index('Abdelkader'), html.index('Zohra'), "le plus absent d'abord")

    def test_jours_d_absence_cites(self):
        html = self._html(self._analysed(self.employees[0]))
        self.assertIn('Mer.\u00a007/10', html)
        self.assertNotIn('Mar.\u00a006/10', html)

    def test_une_ligne_par_employe_et_par_motif(self):
        """Un mois d'absences d'une équipe tient sur une page ou deux, pas vingt."""
        report = self._analysed(self.employees[1])
        self.assertEqual(report.summary_ids._printed_days(),
                         [('Absent (injustifié)', 3, 'Lun.\u00a005/10, Mar.\u00a006/10, Mer.\u00a007/10')])
        report.summary_ids.day_ids[1].write({'status': 'leave', 'leave_name': 'Maladie'})
        self.assertEqual(report.summary_ids._printed_days(), [
            ('Absent (injustifié)', 2, 'Lun.\u00a005/10, Mer.\u00a007/10'), ('Congé (justifié) — Maladie', 1, 'Mar.\u00a006/10')])

    def test_bouton_imprimer(self):
        action = self.env.ref('hr_dz_attendance_anomaly.action_report_absence_table').report_action(
            self._analysed(), config=False)
        self.assertEqual((action['type'], action['report_type']), ('ir.actions.report', 'qweb-pdf'))
