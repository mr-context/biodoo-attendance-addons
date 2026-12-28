"""L'horaire du jour : qui travaille de quelle heure à quelle heure, et ce qui
en découle pour un pointage enregistré pendant la période."""
from datetime import date, timedelta

from freezegun import freeze_time
from psycopg2 import IntegrityError

from odoo.exceptions import ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import DEBUT, FIN, LENDEMAIN, SEMAINE, VEILLE, RamadanCase, utc

NORMAL = [(8, 12), (13, 17)]
JOUR = date(2026, 11, 10)       # un mardi de Ramadan


@tagged('post_install', '-at_install', 'dz_ramadan')
class TestHoraire(RamadanCase):

    def test_veille_premier_jour_dernier_jour_lendemain(self):
        self._period()
        self.assertEqual(self._planned(self.homme, VEILLE), NORMAL)
        self.assertEqual(self._planned(self.homme, DEBUT), [(9, 16)])
        self.assertEqual(self._planned(self.homme, FIN), [(9, 16)])
        self.assertEqual(self._planned(self.homme, LENDEMAIN), NORMAL)

    def test_un_horaire_par_sexe(self):
        self._period()
        self.assertEqual(self._planned(self.homme, JOUR), [(9, 16)])
        self.assertEqual(self._planned(self.femme, JOUR), [(9, 15)])

    def test_meme_horaire_pour_tous(self):
        self._period(mode='same')
        self.assertEqual(self._planned(self.homme, JOUR), [(9, 16)])
        self.assertEqual(self._planned(self.femme, JOUR), [(9, 16)])

    def test_jour_de_repos_reste_repos(self):
        self._period()
        self.assertEqual(self._planned(self.homme, date(2026, 11, 13)), [])

    def test_demi_journee_matin_calee_sur_le_debut(self):
        lines = [(0, 0, {'name': 'M', 'dayofweek': '1', 'hour_from': 8, 'hour_to': 12, 'day_period': 'morning'})]
        cal = self._calendar('Mardi matin', lines)
        self._period(calendars=cal)
        self.assertEqual(self._planned(self._employee('Matin', 'male', cal), JOUR), [(9, 13)])

    def test_demi_journee_apres_midi_calee_sur_la_fin(self):
        lines = [(0, 0, {'name': 'S', 'dayofweek': '1', 'hour_from': 13, 'hour_to': 17, 'day_period': 'afternoon'})]
        cal = self._calendar('Mardi soir', lines)
        self._period(calendars=cal)
        self.assertEqual(self._planned(self._employee('Soir', 'male', cal), JOUR), [(12, 16)])

    def test_demi_journee_plus_longue_que_le_ramadan(self):
        lines = [(0, 0, {'name': 'S', 'dayofweek': '1', 'hour_from': 12.5, 'hour_to': 20, 'day_period': 'afternoon'})]
        cal = self._calendar('Longue', lines)
        self._period(calendars=cal)
        self.assertEqual(self._planned(self._employee('Longue', 'male', cal), JOUR), [(9, 16)])

    def test_poste_de_nuit_garde_ses_heures(self):
        cal = self._calendar('Nuit', self._night_lines())
        one = self._calendar('Nuit, une ligne', [(0, 0, {
            'name': 'Nuit', 'dayofweek': day, 'hour_from': 22, 'hour_to': 30, 'day_period': 'afternoon'})
            for day in SEMAINE])
        self.assertFalse(self.Period._is_day_calendar(one), 'jamais coché tout seul')
        self._period(calendars=self.calendar | cal | one)
        for calendar in (cal, one):
            self.assertEqual(self._planned(self._employee(calendar.name, 'male', calendar), JOUR), [(22, 30)])

    def test_poste_de_nuit_avec_un_horaire_qui_passe_minuit(self):
        cal = self._calendar('Nuit', self._night_lines())
        veilleur = self._employee('Veilleur', 'male', cal)
        self._period(calendars=cal, mode='same', hour_from=20, hour_to=2)
        self.assertEqual(self._planned(veilleur, JOUR), [(20, 26)])
        with freeze_time('2026-12-05 08:00:00'):
            att = self._punch(veilleur, JOUR, 20, 27)
            self.assertEqual((att.late_minutes, att.early_leave_minutes), (0, 0))
            self.assertEqual(self._overtime(veilleur, JOUR), 1.0)
            # La première nuit de la semaine est comptée comme les autres.
            self._punch(veilleur, date(2026, 11, 15), 20, 26)
            self.assertEqual(self._overtime(veilleur, date(2026, 11, 15)), 0.0)

    def test_planning_flexible_seule_la_duree_baisse(self):
        cal = self._calendar('Souple', [], schedule_type='flexible', flexible_hours=True,
                             hours_per_day=8.0, hours_per_week=40.0)
        souple = self._employee('Souple', 'male', cal)
        self._period(calendars=cal)
        self.assertEqual(self._planned(souple, JOUR), [])
        with freeze_time('2026-12-05 08:00:00'):
            att = self._punch(souple, JOUR, 11, 20)
            self.assertEqual((att.late_minutes, att.early_leave_minutes), (0, 0))
            self.assertEqual(self._overtime(souple, JOUR), 2.0)

    def test_planning_flexible_heures_attendues_a_la_semaine(self):
        cal = self._calendar('Souple', [], schedule_type='flexible', flexible_hours=True,
                             hours_per_day=8.0, hours_per_week=40.0)
        souple = self._employee('Souple', 'male', cal)
        Rule = self.env['hr.attendance.overtime.rule']
        usual = Rule._get_expected_hours_from_contract(JOUR, souple.version_id, 'week')
        self._period(calendars=cal)
        self.assertAlmostEqual(
            Rule._get_expected_hours_from_contract(JOUR, souple.version_id, 'week'), usual * 7 / 8,
            msg="7 h au lieu de 8 h par jour : la semaine baisse d'autant")

    def test_planning_flexible_sans_duree_connue(self):
        cal = self._calendar('Souple', [], schedule_type='flexible', flexible_hours=True)
        cal.hours_per_day = 0.0
        souple = self._employee('Souple', 'male', cal)
        self._period(calendars=cal)
        self.assertIsNone(self.engine._special_hours(souple, cal, JOUR))

    def test_planning_sur_deux_semaines(self):
        cal = self._calendar('Deux semaines', [])
        cal.write({'two_weeks_calendar': True, 'attendance_ids': [
            (0, 0, {'name': 'M', 'dayofweek': '1', 'hour_from': 8, 'hour_to': 17, 'day_period': 'morning',
                    'week_type': '0'})]})
        employee = self._employee('Alterné', 'male', cal)
        self._period(calendars=cal)
        planned = [self._planned(employee, JOUR + timedelta(days=n)) for n in (0, 7)]
        self.assertEqual(sorted(planned), [[], [(9, 16)]])

    def test_deux_annees_avec_des_horaires_differents(self):
        self._period()
        self._period(date(2025, 11, 9), date(2025, 12, 8), mode='same', hour_from=10, hour_to=15)
        self.assertEqual(self._planned(self.homme, date(2025, 11, 18)), [(10, 15)])
        self.assertEqual(self._planned(self.homme, JOUR), [(9, 16)])

    def test_deux_societes(self):
        """Même planning partagé : la période d'une société ne touche pas l'autre."""
        autre = self.env['res.company'].create({'name': 'Autre société'})
        cal = self._calendar('Partagé', self._day_lines(), company_id=False)
        ici = self._employee('Ici', 'male', cal)
        ailleurs = self._employee('Ailleurs', 'male', cal, company=autre)
        self._period(calendars=cal)
        self.assertEqual(self._planned(ici, JOUR), [(9, 16)])
        self.assertEqual(self._planned(ailleurs, JOUR), NORMAL)
        gantt = 'hr_dz_gantt' in self.env.registry._init_modules
        if gantt:
            rest = (ici | ailleurs)._dz_gantt_unavailability(utc(JOUR, 7), utc(JOUR, 18))
            self.assertEqual(rest[ici.id][0]['stop'], '2026-11-10 08:00:00')
            self.assertEqual(rest[ailleurs.id][0]['stop'], '2026-11-10 07:00:00')

    # ── Contrôles de saisie ──────────────────────────────────────────────────

    def test_deux_periodes_ne_se_chevauchent_pas(self):
        self._period()
        with self.assertRaises(ValidationError):
            self._period(FIN, FIN + timedelta(days=20))
        self._period(FIN + timedelta(days=1), FIN + timedelta(days=20))     # se suivent : permis
        self._period(calendars=self._calendar('Autre', self._day_lines()))  # autre planning : permis

    def test_saisies_refusees(self):
        with self.assertRaises(ValidationError):
            self._period(FIN, DEBUT)
        with self.assertRaises(ValidationError):
            self._period(DEBUT, DEBUT + timedelta(days=370))                # une erreur d'année
        with self.assertRaises(ValidationError):
            self._period(hour_from=9, hour_to=9)
        with self.assertRaises(ValidationError):
            self._period(hour_to_female=25)
        with self.assertRaises(ValidationError):
            self._period(calendar_ids=[(5, 0, 0)])
        with self.assertRaises(IntegrityError), mute_logger('odoo.sql_db'):
            self._period(start=False)
            self.env.flush_all()

    # ── Un pointage pendant la période ───────────────────────────────────────

    @freeze_time('2026-12-05 08:00:00')
    def test_sortie_a_la_meme_heure_chacun_son_horaire(self):
        self._period()
        homme, femme = self._punch(self.homme, JOUR, 9, 15), self._punch(self.femme, JOUR, 9, 15)
        self.assertEqual((homme.late_minutes, homme.early_leave_minutes), (0, 60))
        self.assertEqual((femme.late_minutes, femme.early_leave_minutes), (0, 0))

    @freeze_time('2026-12-05 08:00:00')
    def test_rester_apres_la_fin_reduite(self):
        """9 h - 18 h pour un horaire de 9 h - 16 h : 9 h travaillées, 2 h sup."""
        self._period()
        att = self._punch(self.homme, JOUR, 9, 18)
        self.assertEqual(att.worked_hours, 9.0, "pas de pause déjeuner à déduire pendant le Ramadan")
        self.assertEqual(self._overtime(self.homme, JOUR), 2.0)
        self.assertEqual(self._entries(self.homme, JOUR), {'WORK100': 7.0, 'OT50': 2.0})

    @freeze_time('2026-12-05 08:00:00')
    def test_hors_periode_rien_ne_change(self):
        self._period()
        att = self._punch(self.homme, VEILLE, 8, 18)
        self.assertEqual(att.worked_hours, 9.0)
        self.assertEqual(self._overtime(self.homme, VEILLE), 1.0)

    @freeze_time('2026-12-05 08:00:00')
    def test_ferie_travaille_pendant_le_ramadan(self):
        """Rien n'était attendu ce jour-là : tout est en heures sup."""
        self._period()
        self.env['resource.calendar.leaves'].create({
            'name': 'Férié', 'company_id': self.company.id, 'date_from': utc(JOUR, 0), 'date_to': utc(JOUR, 23.99),
            'work_entry_type_id': self.env['hr.work.entry.type'].search([('is_leave', '=', True)], limit=1).id})
        self._punch(self.homme, JOUR, 9, 12)
        self.assertEqual(self._overtime(self.homme, JOUR), 3.0)

    @freeze_time('2026-12-05 08:00:00')
    def test_heures_sup_a_la_semaine(self):
        """Règle hebdomadaire : la semaine à cheval compte 8 h la veille (dimanche),
        la semaine pleine 7 h par jour."""
        ruleset = self.env['hr.attendance.overtime.ruleset'].create({
            'name': 'Semaine', 'company_id': False, 'rule_ids': [(0, 0, {
                'name': 'Semaine', 'base_off': 'quantity', 'quantity_period': 'week', 'paid': True,
                'amount_rate': 1.5, 'expected_hours_from_contract': True})]})
        self.homme.version_id.ruleset_id = ruleset
        self._period()
        # Lundi 9 → dimanche 15 : 5 jours ouvrés de Ramadan, 35 h attendues.
        for n in (0, 1, 2, 3, 6):
            self._punch(self.homme, DEBUT + timedelta(days=n), 9, 17)
        total = sum(self._overtime(self.homme, DEBUT + timedelta(days=n)) for n in range(7))
        self.assertEqual(round(total, 2), 5.0)

    @freeze_time('2026-12-05 08:00:00')
    def test_heures_sup_hors_d_un_horaire(self):
        """Règle « en dehors de cet horaire » : elle suit la période, elle aussi."""
        ruleset = self.env['hr.attendance.overtime.ruleset'].create({
            'name': 'Hors horaire', 'company_id': False, 'rule_ids': [(0, 0, {
                'name': 'Hors horaire', 'base_off': 'timing', 'timing_type': 'schedule', 'paid': True,
                'amount_rate': 1.5, 'resource_calendar_id': self.calendar.id})]})
        self.homme.version_id.ruleset_id = ruleset
        self._period()
        self._punch(self.homme, JOUR, 9, 18)
        self._punch(self.homme, VEILLE, 8, 18)
        self.assertEqual(self._overtime(self.homme, JOUR), 2.0)
        self.assertEqual(self._overtime(self.homme, VEILLE), 1.0)

    @freeze_time('2026-12-05 08:00:00')
    def test_absence_d_une_journee(self):
        self._period()
        self.engine.sync(self.homme | self.femme, JOUR, JOUR)
        self.assertEqual(self._entries(self.homme, JOUR), {'ABSENT': 7.0})
        self.assertEqual(self._entries(self.femme, JOUR), {'ABSENT': 6.0})

    @freeze_time('2026-12-05 08:00:00')
    def test_retard_au_cout_d_une_demi_journee(self):
        """« Chaque retard coûte une demi-journée » : la moitié d'une journée normale,
        la même pour une femme et pour un homme. Le taux horaire, lui, ne change pas."""
        self.policy.late_cost = 'half_day'
        self._period()
        for employee, stop in ((self.homme, 16), (self.femme, 15)):
            self._punch(employee, JOUR, 10, stop)
            self.assertEqual(self._entries(employee, JOUR)['LATE'], 4.0)

    @freeze_time('2026-12-05 08:00:00')
    def test_recuperation_au_forfait_vaut_une_journee_normale(self):
        self.policy.write({'recovery_enabled': True, 'recovery_basis': 'flat', 'recovery_flat_threshold': 4.0})
        self._period()
        ferie = self.env['resource.calendar.leaves'].create({
            'name': 'Férié', 'company_id': self.company.id, 'date_from': utc(JOUR, 0), 'date_to': utc(JOUR, 23.99),
            'work_entry_type_id': self.env['hr.work.entry.type'].search([('is_leave', '=', True)], limit=1).id})
        self.assertTrue(ferie)
        vendredi = date(2026, 11, 13)
        for day in (JOUR, vendredi):
            self._punch(self.homme, day, 9, 15)
            right = self.env['hr.dz.recovery'].search([('employee_id', '=', self.homme.id), ('date', '=', day)])
            self.assertEqual((right.hours, right.days), (8.0, 1.0), day)

    @freeze_time('2026-12-05 08:00:00')
    def test_minimum_de_recuperation_pendant_le_ramadan(self):
        """Un vendredi de Ramadan suit la même règle que les autres vendredis."""
        self.policy.write({'recovery_enabled': True, 'recovery_basis': 'flat',
                           'recovery_flat_minimum': 1.0, 'recovery_flat_threshold': 4.0})
        self._period()
        for employee, day, stop, hours, entries in (
                (self.homme, date(2026, 11, 13), 9.5, [], {'OT50': 0.5}),
                (self.homme, date(2026, 11, 20), 10, [4.0], {'MAJ50': 1.0}),
                (self.femme, date(2026, 11, 20), 13, [8.0], {'MAJ50': 4.0})):
            self._punch(employee, day, 9, stop)
            rights = self.env['hr.dz.recovery'].search([('employee_id', '=', employee.id), ('date', '=', day)])
            self.assertEqual((rights.mapped('hours'), self._entries(employee, day)), (hours, entries))

    # ── Personnel dispensé de pointage ───────────────────────────────────────

    @freeze_time('2026-12-05 08:00:00')
    def test_dispense_de_pointage(self):
        """Ses prestations suivent l'horaire ; une demi-journée de congé reste une demi-journée."""
        cadre = self._employee('Cadre', 'male', work_entry_source='calendar')
        self._period()
        cadre.version_id.generate_work_entries(date(2026, 11, 1), date(2026, 11, 30))
        self.assertEqual(self._entries(cadre, VEILLE), {'WORK100': 8.0})
        self.assertEqual(self._entries(cadre, JOUR), {'WORK100': 7.0})

    # ── Droits ───────────────────────────────────────────────────────────────

    @freeze_time('2026-12-05 08:00:00')
    def test_aucune_erreur_d_acces_sans_droit_rh(self):
        """Le sexe est réservé aux RH ; le responsable des présences n'y a pas accès,
        et n'en a pas besoin."""
        self._period()
        att = self._punch(self.femme, JOUR, 9, 15)
        user = self.env['res.users'].create({
            'name': 'Responsable', 'login': 'resp_ramadan', 'company_id': self.company.id,
            'company_ids': [(6, 0, self.company.ids)],
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('hr_attendance.group_hr_attendance_manager').id])]})
        self.env.invalidate_all()
        att = att.with_user(user)
        att.write({'check_out': utc(JOUR, 14)})
        self.assertEqual(att.early_leave_minutes, 60)
        self.assertEqual(len(self.engine.with_user(user)._planned_intervals(
            self.femme.with_user(user), self.calendar.with_user(user), JOUR)), 1)
