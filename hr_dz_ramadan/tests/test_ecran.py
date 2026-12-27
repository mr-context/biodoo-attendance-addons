"""Ce que l'écran montre aux RH, et qui a le droit d'y toucher."""
from datetime import date

from freezegun import freeze_time
from lxml import html

from odoo.exceptions import AccessError
from odoo.tests import Form, HttpCase, new_test_user, tagged

from .common import DEBUT, FIN, RamadanCase

JOUR = date(2026, 11, 10)


@tagged('post_install', '-at_install', 'dz_ramadan')
class TestEcran(RamadanCase):

    def test_apercu_avant_d_enregistrer(self):
        """L'horaire obtenu, jour par jour, se lit avant l'enregistrement."""
        matin = [(0, 0, {'name': 'M', 'dayofweek': '3', 'hour_from': 8, 'hour_to': 12, 'day_period': 'morning'})]
        cal = self._calendar('Cinq jours et demi', self._day_lines(('6', '0', '1', '2')) + matin)
        self._employee('Un', 'male', cal)
        with Form(self.Period) as form:
            form.date_from, form.date_to = DEBUT, FIN
            form.mode = 'by_sex'
            form.hour_from, form.hour_to = 9, 16
            form.hour_from_female, form.hour_to_female = 9, 15
            form.calendar_ids.clear()
            form.calendar_ids.add(cal)
            preview = str(form.preview_html)
        self.assertIn('Cinq jours et demi', preview)
        for text in ('Hommes', 'Femmes', '09:00 – 16:00', '09:00 – 15:00', '09:00 – 13:00', 'Repos'):
            self.assertIn(text, preview)

    def test_apercu_d_un_planning_sur_deux_semaines(self):
        """Semaine 1 : lundi et dimanche travaillés. Semaine 2 : mardi seulement."""
        cal = self._calendar('Deux semaines', [], two_weeks_calendar=True)
        cal.attendance_ids = [(0, 0, {'name': 'Jour', 'dayofweek': day, 'week_type': week, 'hour_from': 8,
                                      'hour_to': 17, 'day_period': 'morning'})
                              for day, week in (('0', '0'), ('6', '0'), ('1', '1'))]
        period = self._period(calendars=cal, mode='same')
        rows = html.fromstring(period.preview_html).xpath('//tbody/tr')
        worked = [[n for n, cell in enumerate(row.xpath('td')[1:]) if '09:00' in cell.text_content()] for row in rows]
        self.assertEqual(worked, [[0, 1], [2]], "colonnes : dimanche = 0, lundi = 1, mardi = 2")

    def test_plannings_de_jour_coches_d_office(self):
        nuit = self._calendar('Nuit', self._night_lines())
        soir = self._calendar('Équipe du soir', [
            (0, 0, {'name': 'S', 'dayofweek': '1', 'hour_from': 14, 'hour_to': 22, 'day_period': 'afternoon'})])
        self._employee('Veilleur', 'male', nuit)
        self._employee('Équipier', 'male', soir)
        with Form(self.Period) as form:
            form.date_from, form.date_to = DEBUT, FIN
            chosen = form.calendar_ids[:]
            self.assertIn(self.calendar, chosen)
            self.assertNotIn(nuit, chosen)
            self.assertNotIn(soir, chosen)
            self.assertIn('Nuit', form.uncovered_info)
            self.assertIn('Équipe du soir', form.uncovered_info)

    def test_sexe_non_renseigne_signale(self):
        inconnu = self._employee('Employé sans sexe', False)
        period = self._period()
        self.assertEqual(period.missing_sex_count, 1)
        self.assertIn(inconnu.name, period.missing_sex_info)
        period.write({'hour_to_female': 16})
        self.assertFalse(period.missing_sex_count, "mêmes heures pour tous : rien à signaler")
        self.assertFalse(self._period(date(2025, 11, 9), date(2025, 12, 1), mode='same').missing_sex_count)

    def test_rappel_sur_le_planning(self):
        period = self._period()
        with freeze_time('2026-11-01 08:00:00'):
            self.calendar.invalidate_recordset()
            self.assertIn('À venir', self.calendar.dz_ramadan_notice)
            self.assertIn('09/11/2026', self.calendar.dz_ramadan_notice)
            self.assertEqual(period.phase, 'coming')
        with freeze_time('2026-11-15 08:00:00'):
            self.env.invalidate_all()
            self.assertIn('En cours', self.calendar.dz_ramadan_notice)
            self.assertEqual(period.phase, 'running')
        with freeze_time('2026-12-05 08:00:00'):
            self.env.invalidate_all()
            self.assertFalse(self.calendar.dz_ramadan_notice)
            self.assertEqual(period.phase, 'over')

    def test_nom_et_duplication(self):
        period = self._period()
        self.assertEqual(period.name, 'Ramadan 2026')
        period.write({'date_from': date(2025, 11, 9), 'date_to': date(2025, 12, 8)})
        self.assertEqual(period.name, 'Ramadan 2025', "le nom automatique suit la date")
        period.name = 'Ramadan (dépôt)'
        period.write({'date_from': DEBUT, 'date_to': FIN})
        self.assertEqual(period.name, 'Ramadan (dépôt)', "un nom choisi reste")
        suivante = period.copy()
        self.assertEqual((suivante.date_from, suivante.name), (date(2027, 10, 29), 'Ramadan 2027'))
        self.assertEqual(suivante.state, 'to_check', "dates estimées : à vérifier")
        self.assertEqual(suivante.calendar_ids, period.calendar_ids)

    def test_droits(self):
        period = self._period()
        lecteur = new_test_user(self.env, 'lecteur_ramadan', groups='base.group_user,hr_attendance.group_hr_attendance_officer',
                                company_id=self.company.id)
        admin = new_test_user(self.env, 'admin_ramadan', groups='base.group_user,hr_attendance.group_hr_attendance_manager',
                              company_id=self.company.id)
        employe = new_test_user(self.env, 'employe_ramadan', groups='base.group_user', company_id=self.company.id)
        self.env.invalidate_all()
        self.assertTrue(period.with_user(lecteur).read(['name', 'preview_html', 'missing_sex_info']))
        with self.assertRaises(AccessError):
            period.with_user(lecteur).write({'date_to': FIN})
        period.with_user(admin).write({'date_to': date(2026, 11, 28)})
        with self.assertRaises(AccessError):
            period.with_user(employe).read(['name'])
        # L'employé peut lire son planning sans erreur.
        self.calendar.with_user(employe).read(['name', 'dz_ramadan_notice'])

    def test_une_societe_ne_voit_pas_les_periodes_d_une_autre(self):
        period = self._period()
        autre = self.env['res.company'].create({'name': 'Autre'})
        admin = new_test_user(self.env, 'admin_autre', groups='base.group_user,hr_attendance.group_hr_attendance_manager',
                              company_id=autre.id, company_ids=[(6, 0, autre.ids)])
        Period = self.Period.with_user(admin).with_context(allowed_company_ids=autre.ids)
        self.assertNotIn(period, Period.search([]))


@tagged('post_install', '-at_install', 'dz_ramadan', 'dz_ramadan_ui')
class TestNavigateur(HttpCase):

    def test_menu_et_enregistrement(self):
        """Présences → Configuration → Horaires de Ramadan, à 1280 points de large :
        l'aperçu tient dans l'écran et la période s'enregistre."""
        company = self.env.ref('base.main_company')
        admin = self.env.ref('base.user_admin')
        admin.write({'company_id': company.id, 'group_ids': [
            (4, self.env.ref('hr_attendance.group_hr_attendance_manager').id)]})
        cal = self.env['resource.calendar'].create({
            'name': 'Planning Ramadan navigateur', 'tz': 'Africa/Algiers', 'company_id': company.id,
            'attendance_ids': [(5, 0, 0)] + RamadanCase._day_lines()})
        period = self.env['hr.dz.ramadan.period'].create({
            'date_from': date(2031, 11, 9), 'date_to': date(2031, 12, 7), 'company_id': company.id,
            'calendar_ids': [(6, 0, cal.ids)], 'mode': 'by_sex', 'hour_from': 9, 'hour_to': 16,
            'hour_from_female': 9, 'hour_to_female': 15})
        action = self.env.ref('hr_dz_ramadan.action_ramadan_period')
        self.browser_size = '1280x720'
        self.browser_js(f'/odoo/action-{action.id}/{period.id}', """(async () => {
            const wait = async (test, label) => {
                for (let i = 0; i < 100; i++) { const r = test(); if (r) return r; await new Promise(r => setTimeout(r, 100)); }
                throw new Error("attendu : " + label);
            };
            const table = await wait(() => document.querySelector(".o_dz_ramadan_preview"), "aperçu");
            if (!table.textContent.includes("09:00 – 15:00")) throw new Error("horaire des femmes absent");
            const sheet = document.querySelector(".o_form_sheet").getBoundingClientRect();
            if (table.getBoundingClientRect().right > sheet.right + 1) throw new Error("aperçu coupé à droite");
            // Nouvelle période : une date tapée au clavier reste affichée.
            document.querySelector(".o_form_button_create").click();
            const input = await wait(() => document.querySelector(".o_field_widget[name=date_from] input"), "date vide");
            input.focus();
            await wait(() => document.querySelector(".o_datetime_picker"), "calendrier");
            input.value = "20/02/2028";
            input.dispatchEvent(new Event("input", { bubbles: true }));
            input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
            await wait(() => document.querySelector(".o_field_widget[name=date_from] button")?.dataset.tooltip?.includes("2028"), "date affichée");
            // Quitter la saisie sans l'enregistrer.
            document.querySelector(".o_form_button_cancel").click();
            await wait(() => !document.querySelector(".o_form_button_cancel")?.offsetParent, "saisie annulée");
            console.log("test successful");
        })().catch((e) => console.error(e.message));""", login='admin', ready='odoo.isReady === true')
