"""D32 : seul un vrai oubli de sortie est en rouge. Un employé au travail est « en cours »."""
from datetime import date, datetime, timedelta

from freezegun import freeze_time

from odoo import fields
from odoo.tests import HttpCase, TransactionCase, tagged


@tagged('post_install', '-at_install', 'dz_gantt')
class TestSortieOubliee(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.jour = cls._employee('De jour', [(8, 16, 'morning')])
        cls.nuit = cls._employee('De nuit', [(22, 24, 'afternoon'), (0, 6, 'morning')])

    @classmethod
    def _employee(cls, name, slots):
        calendar = cls.env['resource.calendar'].create({
            'name': name, 'tz': 'Africa/Algiers', 'attendance_ids': [(5, 0, 0)] + [
                (0, 0, {'name': name, 'dayofweek': str(day), 'hour_from': start, 'hour_to': stop, 'day_period': period})
                for day in range(7) for start, stop, period in slots]})
        employee = cls.env['hr.employee'].create({
            'name': name, 'tz': 'Africa/Algiers', 'resource_calendar_id': calendar.id})
        employee.version_id.write({'contract_date_start': date(2026, 1, 1), 'resource_calendar_id': calendar.id})
        return employee

    def _enter(self, employee, day, hour, stop=False):
        """Heure d'Alger."""
        return self.env['hr.attendance'].create({
            'employee_id': employee.id, 'check_in': datetime(2026, 10, day) + timedelta(hours=hour - 1),
            'check_out': stop and datetime(2026, 10, day) + timedelta(hours=stop - 1)})

    def _marks(self, attendances):
        """(marque rouge, couleur de la barre), comme le Gantt les lit."""
        self.env.invalidate_all()
        rows = attendances.read(['checkout_forgotten', 'color'])
        return [(row['checkout_forgotten'], row['color']) for row in rows]

    def test_au_travail_ce_matin(self):
        with freeze_time('2026-10-14 10:00:00'):
            self.assertEqual(self._marks(self._enter(self.jour, 14, 8)), [(False, 10)])

    def test_oubli_de_la_veille(self):
        """Moins de 24 h après l'entrée, Odoo gardait encore la couleur « en cours »."""
        with freeze_time('2026-10-14 06:00:00'):
            self.assertEqual(self._marks(self._enter(self.jour, 13, 8)), [(True, 1)])

    def test_entree_suivie_d_une_autre(self):
        """Repassé à 13 h : la sortie de 12 h ne viendra plus, même si la journée continue."""
        with freeze_time('2026-10-14 13:30:00'):
            first = self._enter(self.jour, 14, 8)
            second = self._enter(self.jour, 14, 13, 14)
            self.assertEqual(self._marks(first | second), [(True, 1), (False, 0)])

    def test_equipe_de_nuit_encore_au_poste(self):
        with freeze_time('2026-10-14 02:00:00'):
            self.assertEqual(self._marks(self._enter(self.nuit, 13, 22)), [(False, 10)])

    def test_sortie_pointee(self):
        with freeze_time('2026-10-14 18:00:00'):
            self.assertEqual(self._marks(self._enter(self.jour, 14, 8, 16)), [(False, 0)])

    def test_la_vue_suit_la_meme_regle(self):
        arch = self.env.ref('hr_dz_attendance_gantt.hr_attendance_view_gantt').arch
        self.assertIn('decoration-danger="checkout_forgotten"', arch)


@tagged('post_install', '-at_install', 'dz_gantt')
class TestGanttNavigateur(HttpCase):
    browser_size = '1280x720'

    def test_bulle_et_coin_rouge(self):
        now = fields.Datetime.now()
        # L'oubli est du jour (repassé depuis) : un oubli de la veille sortirait de la
        # semaine affichée si le test tourne un dimanche.
        for name, spans in (('Au travail', [(10, False)]), ('Sortie oubliée', [(10, False), (5, 1)])):
            employee = self.env['hr.employee'].create({
                'name': name, 'tz': 'Africa/Algiers', 'company_id': self.env.ref('base.user_admin').company_id.id})
            for start, stop in spans:
                self.env['hr.attendance'].create({
                    'employee_id': employee.id, 'check_in': now - timedelta(minutes=start),
                    'check_out': stop and now - timedelta(minutes=stop)})
        self.browser_js('/odoo/action-hr_attendance.hr_attendance_action?view_type=gantt', """(async () => {
            const until = async (find, what) => {
                for (const t0 = Date.now(); Date.now() - t0 < 20000;) {
                    const found = find();
                    if (found) return found;
                    await new Promise((resolve) => setTimeout(resolve, 100));
                }
                throw new Error('introuvable : ' + what);
            };
            const pill = (title) => [...document.querySelectorAll('.o_dz_gantt_pill')].find((el) => el.title.includes(title));
            const working = await until(() => pill('en cours'), 'la barre de l’employé au travail');
            if (working.classList.contains('decoration-danger')) throw new Error('coin rouge sur un employé au travail');
            const forgotten = await until(() => pill('sortie non pointée'), 'la barre de l’oubli');
            if (!forgotten.classList.contains('decoration-danger')) throw new Error('oubli sans coin rouge');
            working.click();
            const bubble = await until(() => document.querySelector('.o_dz_gantt_popover'), 'la bulle');
            if (!bubble.textContent.includes('en cours')) throw new Error('bulle : ' + bubble.textContent);
            if (bubble.textContent.includes('non pointée') || bubble.querySelector('.text-danger')) throw new Error('bulle en rouge');
            console.log('test successful');
        })().catch((e) => console.error(e.message));""",
                        ready="!!(window.odoo && odoo.isReady && document.querySelector('.o_action_manager'))",
                        login='admin', timeout=90)
