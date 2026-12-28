"""Groupes à horaire séparé : quelques employés suivent un autre horaire pendant le
Ramadan, quel que soit leur planning ou leur sexe."""
from datetime import date

from freezegun import freeze_time
from lxml import html
from psycopg2 import IntegrityError

from odoo.exceptions import AccessError, ValidationError
from odoo.fields import Command
from odoo.tests import Form, new_test_user, tagged
from odoo.tools import mute_logger

from .common import DEBUT, FIN, LENDEMAIN, RamadanCase

JOUR = date(2026, 11, 10)


@tagged('post_install', '-at_install', 'dz_ramadan', 'dz_ramadan_groupe')
class TestGroupe(RamadanCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Group = cls.env['hr.dz.ramadan.group']
        cls.gardien = cls._employee('Gardien', 'male')

    def _group(self, period, employees, start=10, stop=15, name='Gardiens'):
        return self.Group.create({
            'period_id': period.id, 'name': name, 'employee_ids': [Command.set(employees.ids)],
            'hour_from': start, 'hour_to': stop})

    # ── L'horaire ────────────────────────────────────────────────────────────

    def test_le_groupe_l_emporte(self):
        period = self._period()
        self._group(period, self.gardien | self.femme)
        self.assertEqual(self._planned(self.gardien, JOUR), [(10.0, 15.0)])
        self.assertEqual(self._planned(self.femme, JOUR), [(10.0, 15.0)], "le même pour les femmes du groupe")
        self.assertEqual(self._planned(self.homme, JOUR), [(9.0, 16.0)], "les autres suivent la période")
        self.assertEqual(self._planned(self.gardien, LENDEMAIN), [(8.0, 12.0), (13.0, 17.0)])

    def test_planning_laisse_a_son_horaire_normal(self):
        autre = self._calendar('Dépôt', self._day_lines())
        magasinier = self._employee('Magasinier', 'male', autre)
        collegue = self._employee('Collègue', 'male', autre)
        self._group(self._period(), magasinier)
        self.assertEqual(self._planned(magasinier, JOUR), [(10.0, 15.0)])
        self.assertEqual(self._planned(collegue, JOUR), [(8.0, 12.0), (13.0, 17.0)])

    def test_groupe_du_soir(self):
        """20 h - 2 h pour une équipe, le reste de la société en journée."""
        nuit = self._calendar('Nuit', self._night_lines())
        veilleur = self._employee('Veilleur', 'male', nuit)
        self._group(self._period(), veilleur, 20, 2)
        self.assertEqual(self._planned(veilleur, JOUR), [(20.0, 26.0)])
        self._punch(veilleur, JOUR, 20, 26)
        self.assertEqual(self._entries(veilleur, JOUR), {'WORK100': 6.0})

    def test_periode_a_verifier_sans_effet(self):
        self._group(self._period(state='to_check'), self.gardien)
        self.assertEqual(self._planned(self.gardien, JOUR), [(8.0, 12.0), (13.0, 17.0)])

    def test_horaires_flexibles(self):
        flexible = self._calendar('Flexible', [], flexible_hours=True)
        cadre = self._employee('Cadre', 'male', flexible)
        self._group(self._period(), cadre)
        self.assertEqual(self.engine._special_flexible_hours(cadre, flexible, JOUR), 5.0)

    def test_periode_avec_des_groupes_seulement(self):
        """Seuls les gardiens changent d'horaire : aucun planning à cocher."""
        period = self.Period.create({
            'date_from': DEBUT, 'date_to': FIN, 'company_id': self.company.id, 'calendar_ids': [Command.clear()],
            'group_ids': [Command.create({'name': 'Gardiens', 'hour_from': 10, 'hour_to': 15,
                                          'employee_ids': [Command.set(self.gardien.ids)]})]})
        self.assertEqual(self._planned(self.gardien, JOUR), [(10.0, 15.0)])
        self.assertEqual(self._planned(self.homme, JOUR), [(8.0, 12.0), (13.0, 17.0)])
        with self.assertRaises(ValidationError):
            period.group_ids = [Command.clear()]

    # ── Saisies refusées ─────────────────────────────────────────────────────

    def test_un_employe_un_seul_groupe(self):
        period = self._period()
        self._group(period, self.gardien)
        with self.assertRaisesRegex(ValidationError, 'Gardien'):
            self._group(period, self.gardien | self.homme, name='Accueil')
        autre = self._calendar('Dépôt', self._day_lines())
        with self.assertRaisesRegex(ValidationError, 'Gardien'):
            self._group(self._period(calendars=autre), self.gardien, name='Accueil')
        an_dernier = self._period(date(2025, 11, 9), date(2025, 12, 1))
        self._group(an_dernier, self.gardien)
        with self.assertRaisesRegex(ValidationError, 'Gardien'):
            an_dernier.write({'date_from': DEBUT, 'date_to': FIN, 'calendar_ids': [Command.set(
                self._calendar('Libre', self._day_lines()).ids)]})

    def test_heures_refusees(self):
        period = self._period()
        for start, stop in ((25, 15), (10, 10), (-1, 15)):
            with self.assertRaises(ValidationError), self.cr.savepoint():
                self._group(period, self.gardien, start, stop)

    def test_employe_d_une_autre_societe(self):
        autre = self.env['res.company'].create({'name': 'Autre'})
        etranger = self._employee('Étranger', 'male', self._calendar('X', self._day_lines(), company=autre), company=autre)
        with self.assertRaises(Exception), self.cr.savepoint():
            self._group(self._period(), etranger)

    @mute_logger('odoo.sql_db')
    def test_groupe_sans_nom(self):
        with self.assertRaises(IntegrityError), self.cr.savepoint():
            self._group(self._period(), self.gardien, name=False)

    # ── Jours passés refaits ─────────────────────────────────────────────────

    @freeze_time('2026-12-05 08:00:00')
    def test_jours_refaits_pour_le_groupe_seulement(self):
        period = self._period()
        for employee in (self.gardien, self.homme):
            self._punch(employee, JOUR, 9, 16)
        self.assertEqual((self._overtime(self.gardien, JOUR), self._entries(self.gardien, JOUR)), (0.0, {'WORK100': 7.0}))
        period.refresh_ids.unlink()
        group = self._group(period, self.gardien)
        self.assertEqual(self._overtime(self.gardien, JOUR), 2.0, "10 h - 15 h : une heure avant, une après")
        self.assertEqual(period.refresh_ids.employee_id, self.gardien)
        group.write({'hour_to': 16})
        self.assertEqual(self._overtime(self.gardien, JOUR), 1.0)
        group.unlink()
        self.assertEqual(self._overtime(self.gardien, JOUR), 0.0)
        self.assertEqual(period.refresh_ids.employee_id, self.gardien)

    @freeze_time('2026-12-05 08:00:00')
    def test_employe_change_de_groupe(self):
        period = self._period()
        self._punch(self.gardien, JOUR, 9, 16)
        gardiens = self._group(period, self.gardien)
        accueil = self._group(period, self.homme, 9, 16, name='Accueil')
        period.write({'group_ids': [
            Command.update(accueil.id, {'employee_ids': [Command.set((self.homme | self.gardien).ids)]}),
            Command.update(gardiens.id, {'employee_ids': [Command.set(self.femme.ids)]})]})
        self.assertEqual(self._overtime(self.gardien, JOUR), 0.0)
        self.assertEqual(self._planned(self.femme, JOUR), [(10.0, 15.0)])

    @freeze_time('2026-12-05 08:00:00')
    def test_heures_de_la_periode_changees(self):
        """Le groupe garde son horaire : ses jours ne sont pas refaits."""
        period = self._period()
        self._group(period, self.gardien)
        period.refresh_ids.unlink()
        period.write({'hour_to': 15})
        self.assertEqual(period.refresh_ids.employee_id, self.homme)

    @freeze_time('2026-12-05 08:00:00')
    def test_une_seule_ligne_par_enregistrement(self):
        """Dates et groupes changés ensemble à l'écran : chaque employé est refait une fois."""
        period = self._period()
        period.refresh_ids.unlink()
        calls = []
        engine = type(self.engine)
        changed = engine.schedule_changed
        self.patch(engine, 'schedule_changed',
                   lambda model, employee, *a: calls.append(employee) or changed(model, employee, *a))
        period.write({'hour_to': 15, 'group_ids': [Command.create({
            'name': 'Gardiens', 'hour_from': 10, 'hour_to': 15, 'employee_ids': [Command.set(self.gardien.ids)]})]})
        self.assertEqual(sorted(e.name for e in calls), ['Gardien', 'Homme'])

    @freeze_time('2026-12-05 08:00:00')
    def test_sexe_renseigne_apres_coup_sans_effet_dans_un_groupe(self):
        period = self._period()
        inconnu = self._employee('Inconnu', False)
        self._group(period, inconnu)
        self.assertFalse(period.missing_sex_count, "son horaire est celui du groupe")
        period.refresh_ids.unlink()
        inconnu.version_id.write({'sex': 'female'})
        self.assertFalse(period.refresh_ids)

    @freeze_time('2026-12-05 08:00:00')
    def test_periode_supprimee_avec_ses_groupes(self):
        period = self._period()
        self._group(period, self.gardien)
        self._punch(self.gardien, JOUR, 9, 16)
        period.unlink()
        self.assertEqual(self._planned(self.gardien, JOUR), [(8.0, 12.0), (13.0, 17.0)])
        self.assertEqual(self._overtime(self.gardien, JOUR), 0.0)

    # ── L'écran ──────────────────────────────────────────────────────────────

    def test_apercu_et_libelles(self):
        nuit = self._calendar('Nuit', self._night_lines())
        veilleurs = self._employee('Veilleur 1', 'male', nuit) | self._employee('Veilleur 2', 'male', nuit)
        with Form(self.Period) as form:
            form.date_from = DEBUT
            form.calendar_ids.clear()
            form.calendar_ids.add(self.calendar)
            self.assertIn('Nuit (2', form.uncovered_info)
            with form.group_ids.new() as group:
                group.name = 'Équipe du soir'
                group.hour_from, group.hour_to = 20, 2
                group.employee_ids.add(veilleurs[0])
            preview = str(form.preview_html)
            self.assertIn('Équipe du soir', preview)
            self.assertIn('20:00 – 02:00', preview)
            self.assertIn('Nuit (1', form.uncovered_info)
        period = self.Period.search([('company_id', '=', self.company.id)])
        self.assertEqual(period.group_ids.employee_ids, veilleurs[0])

    def test_apercu_colonnes_alignees(self):
        """Hommes / femmes ajoute une colonne : la ligne du groupe l'a aussi."""
        period = self._period()
        self._group(period, self.gardien)
        table = html.fromstring(period.preview_html)
        columns = {len(row.xpath('th|td')) for row in table.xpath('//tr')}
        self.assertEqual(columns, {9}, "planning, sexe, sept jours")
        self.assertIn('10:00 – 15:00', table.xpath('//tbody/tr')[-1].xpath('td')[2].text_content())

    def test_copie_avec_ses_groupes(self):
        parti = self._employee('Parti', 'male')
        period = self._period()
        self._group(period, self.gardien | parti)
        parti.active = False
        copie = period.copy()
        self.assertEqual((copie.group_ids.name, copie.group_ids.hour_from), ('Gardiens', 10))
        self.assertEqual(copie.group_ids.employee_ids, self.gardien, "un employé parti n'est pas repris")
        self.assertNotEqual(copie.group_ids, period.group_ids)

    def test_droits(self):
        group = self._group(self._period(), self.gardien)
        lecteur = new_test_user(self.env, 'lecteur_groupe', company_id=self.company.id,
                                groups='base.group_user,hr_attendance.group_hr_attendance_officer')
        admin = new_test_user(self.env, 'admin_groupe', company_id=self.company.id,
                              groups='base.group_user,hr_attendance.group_hr_attendance_manager')
        employe = new_test_user(self.env, 'employe_groupe', groups='base.group_user', company_id=self.company.id)
        self.env.invalidate_all()
        self.assertEqual(group.with_user(lecteur).employee_ids.mapped('display_name'), ['Gardien'])
        with self.assertRaises(AccessError):
            group.with_user(lecteur).write({'hour_to': 14})
        with self.assertRaises(AccessError):
            group.with_user(employe).read(['name'])
        group.period_id.with_user(admin).write({'group_ids': [
            Command.create({'name': 'Accueil', 'hour_from': 9, 'hour_to': 14, 'employee_ids': [Command.set(self.homme.ids)]})]})
        self.assertEqual(self._planned(self.homme, JOUR), [(9.0, 14.0)])
        # À l'écran, sans aucun droit sur les fiches employés.
        with Form(group.period_id.with_user(admin)) as form, form.group_ids.new() as line:
            line.name = 'Femmes de ménage'
            line.hour_from, line.hour_to = 7, 11
            line.employee_ids.add(self.femme.with_user(admin))
        self.assertEqual(self._planned(self.femme, JOUR), [(7.0, 11.0)])
        group.with_user(admin).write({'employee_ids': [Command.clear()]})
        self.assertEqual(self._planned(self.gardien, JOUR), [(9.0, 16.0)])
        with self.assertRaises(AccessError):
            group.with_user(lecteur).write({'employee_ids': [Command.clear()]})
