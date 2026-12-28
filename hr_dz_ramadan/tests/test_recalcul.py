"""La période est créée, modifiée ou supprimée APRÈS les pointages : les jours
concernés sont refaits, sans toucher à ce que les RH ont décidé."""
from datetime import date, timedelta

from freezegun import freeze_time

from odoo.tests import new_test_user, tagged

from .common import DEBUT, FIN, LENDEMAIN, VEILLE, RamadanCase, utc

JOUR = date(2026, 11, 10)


@tagged('post_install', '-at_install', 'dz_ramadan')
@freeze_time('2026-12-05 08:00:00')
class TestRecalcul(RamadanCase):

    def _retenues(self, employee, day):
        return {d.deduction_type: (round(d.duration, 2), d.status) for d in self._deductions(employee, day)}

    def test_periode_saisie_apres_coup(self):
        """Tout le mois a été pointé à l'horaire réduit, la période n'arrive qu'ensuite :
        aucun faux départ anticipé, aucune retenue."""
        jours = [DEBUT + timedelta(days=n) for n in range((FIN - DEBUT).days + 1)]
        ouvres = [d for d in jours if d.weekday() not in (4, 5)]
        for day in ouvres:
            self._punch(self.femme, day, 9, 15)
        self.assertEqual(self._retenues(self.femme, JOUR), {'late': (1.0, 'validated'), 'early': (2.0, 'validated')})
        self._period()
        for day in ouvres:
            self.assertFalse(self._deductions(self.femme, day), day)
            self.assertEqual(self._entries(self.femme, day), {'WORK100': 6.0}, day)
        att = self.env['hr.attendance'].search([('employee_id', '=', self.femme.id)], limit=1)
        self.assertEqual((att.late_minutes, att.early_leave_minutes, att.worked_hours, att.is_anomaly),
                         (0, 0, 6.0, False))

    def test_recalcul_du_mois_apres_la_fin(self):
        """Une fois le Ramadan fini, recalculer le mois ne compare pas ses jours à l'horaire normal."""
        self._period()
        att = self._punch(self.femme, JOUR, 9, 15)
        att.action_fill_scheduled_times()
        att.action_recompute_anomalies()
        self.engine.sync(self.femme, date(2026, 11, 1), date(2026, 11, 30))
        self.assertEqual((att.late_minutes, att.early_leave_minutes), (0, 0))
        self.assertFalse(self._deductions(self.femme, JOUR))

    def test_mois_a_cheval(self):
        self._punch(self.homme, VEILLE, 9, 16)
        self._punch(self.homme, DEBUT, 9, 16)
        self._period()
        self.assertEqual(self._retenues(self.homme, VEILLE),
                         {'late': (1.0, 'validated'), 'early': (1.0, 'validated')})
        self.assertFalse(self._deductions(self.homme, DEBUT))

    def test_date_de_fin_avancee_le_jour_sort_de_la_periode(self):
        """29 jours au lieu de 30 : le dernier jour redevient un jour normal."""
        period = self._period()
        self._punch(self.homme, FIN, 9, 16)
        self.assertFalse(self._deductions(self.homme, FIN))
        period.date_to = FIN - timedelta(days=1)
        self.assertEqual(self._planned(self.homme, FIN), [(8, 12), (13, 17)])
        self.assertEqual(self._retenues(self.homme, FIN), {'late': (1.0, 'validated'), 'early': (1.0, 'validated')})
        self.assertEqual(self._entries(self.homme, FIN)['WORK100'], 6.0, "la pause est de nouveau déduite")

    def test_date_de_fin_repoussee_le_jour_entre_dans_la_periode(self):
        period = self._period()
        self._punch(self.homme, LENDEMAIN, 9, 16)
        self.assertEqual(len(self._deductions(self.homme, LENDEMAIN)), 2)
        period.date_to = LENDEMAIN
        self.assertFalse(self._deductions(self.homme, LENDEMAIN))

    def test_changement_d_horaire(self):
        period = self._period()
        self._punch(self.homme, JOUR, 9, 16)
        period.hour_to = 17
        self.assertEqual(self._retenues(self.homme, JOUR), {'early': (1.0, 'validated')})
        period.hour_to = 15
        self.assertFalse(self._deductions(self.homme, JOUR))
        self.assertEqual(self._overtime(self.homme, JOUR), 1.0)

    @freeze_time('2026-12-10 08:00:00')
    def test_heures_sup_refusees_le_restent(self):
        """L'horaire réduit allonge les heures sup. du jour : le refus des RH tient."""
        self._punch(self.homme, JOUR, 8, 18)
        line = self.env['hr.attendance.overtime.line'].search(
            [('employee_id', '=', self.homme.id), ('date', '=', JOUR)])
        line.action_refuse()
        before = self._overtime(self.homme, JOUR)
        self._period()
        self.assertGreater(self._overtime(self.homme, JOUR), before)
        lines = self.env['hr.attendance.overtime.line'].search(
            [('employee_id', '=', self.homme.id), ('date', '=', JOUR)])
        self.assertEqual(set(lines.mapped('status')), {'refused'})

    def test_periode_supprimee(self):
        period = self._period()
        self._punch(self.homme, JOUR, 9, 16)
        period.unlink()
        self.assertEqual(self._planned(self.homme, JOUR), [(8, 12), (13, 17)])
        self.assertEqual(len(self._deductions(self.homme, JOUR)), 2)

    def test_planning_retire_de_la_periode(self):
        autre = self._calendar('Autre', self._day_lines())
        period = self._period(calendars=self.calendar | autre)
        self._punch(self.homme, JOUR, 9, 16)
        period.calendar_ids = autre
        self.assertEqual(len(self._deductions(self.homme, JOUR)), 2)

    def test_absences_recalculees(self):
        self.engine.sync(self.homme, JOUR, JOUR)
        self.assertEqual(self._entries(self.homme, JOUR), {'ABSENT': 8.0})
        self._period()
        self.assertEqual(self._entries(self.homme, JOUR), {'ABSENT': 7.0})

    def test_seuls_les_jours_concernes_sont_refaits(self):
        """Étendre la fin ne refait pas le début du mois."""
        period = self._period()
        self._punch(self.homme, JOUR, 9, 16)
        period.refresh_ids.unlink()
        period.date_to = LENDEMAIN
        line = period.refresh_ids.filtered(lambda r: r.employee_id == self.homme)
        self.assertEqual((line.date_from, line.date_to), (LENDEMAIN, LENDEMAIN))

    def test_changer_le_nom_ne_recalcule_rien(self):
        period = self._period()
        period.refresh_ids.unlink()
        period.name = 'Ramadan 1448'
        self.assertFalse(period.refresh_ids)

    def test_periode_a_venir_rien_a_recalculer(self):
        period = self._period(date(2027, 2, 8), date(2027, 3, 9))
        self.assertFalse(period.refresh_ids)

    # ── Décisions conservées ─────────────────────────────────────────────────

    def test_retenue_automatique_disparait_decision_rh_reste(self):
        """Sans objet, la retenue posée par le calcul disparaît ; celle d'un RH reste,
        et lui est signalée."""
        self.policy.mode = 'manual'
        self._punch(self.femme, JOUR, 9, 15)
        late = self._deductions(self.femme, JOUR).filtered(lambda d: d.deduction_type == 'late')
        late.action_validate()
        late.validated_by = self.env.ref('base.user_admin')
        self._period()
        self.assertEqual(self._deductions(self.femme, JOUR), late, "le départ en attente n'a plus lieu d'être")
        self.assertEqual((late.status, late.duration), ('validated', 1.0))
        self.assertTrue(late.needs_review)
        self.assertIn('Ramadan', late.review_reason)
        self.assertEqual(self._entries(self.femme, JOUR)['LATE'], 1.0)
        self.assertIn(late, self.env['hr.attendance.deduction'].search(
            [('needs_review', '=', True)]))
        # Les RH tranchent : retirer la retenue la retire de la paie et de la file.
        late.action_drop_decision()
        self.assertEqual((late.status, late.needs_review), ('refused', False))
        self.assertNotIn('LATE', self._entries(self.femme, JOUR))

    def test_decision_rh_gardee_quand_l_ecart_change(self):
        self.policy.mode = 'manual'
        self._punch(self.homme, JOUR, 9.5, 16)
        late = self._deductions(self.homme, JOUR).filtered(lambda d: d.deduction_type == 'late')
        late.action_validate()
        late.validated_by = self.env.ref('base.user_admin')
        self.assertEqual(late.duration, 1.5)
        self._period()
        self.assertEqual((late.status, late.duration, late.needs_review), ('validated', 1.5, True))
        late.action_keep_decision()
        self.assertEqual((late.status, late.needs_review), ('validated', False))

    def test_retard_tolere_sans_objet_n_encombre_pas_les_rh(self):
        self.policy.mode = 'manual'
        self._punch(self.femme, JOUR, 9, 15)
        late = self._deductions(self.femme, JOUR).filtered(lambda d: d.deduction_type == 'late')
        late.action_refuse()
        self._period()
        self.assertEqual((late.status, late.needs_review), ('refused', False))

    def test_absence_retenue_par_un_rh_reste_une_journee(self):
        """Politique « absences à décider » : la décision reste, elle vaut toujours une
        journée (7 h sur 7 h prévues, et non 8 h)."""
        self.policy.absence_mode = 'manual'
        self.engine.sync(self.homme, JOUR, JOUR)
        absence = self._deductions(self.homme, JOUR)
        absence.action_validate()
        self._period()
        self.assertEqual((absence.status, absence.duration, absence.needs_review), ('validated', 7.0, False))
        self.assertEqual(self._entries(self.homme, JOUR), {'ABSENT': 7.0})

    def test_note_en_attente_conservee(self):
        self.policy.mode = 'manual'
        self._punch(self.homme, JOUR, 10, 16)
        late = self._deductions(self.homme, JOUR).filtered(lambda d: d.deduction_type == 'late')
        late.note = 'Train en retard, à vérifier'
        self._period()
        self.assertEqual((late.exists().note, late.duration), ('Train en retard, à vérifier', 1.0))

    def test_prestations_validees_et_saisies_conservees(self):
        self._punch(self.femme, JOUR, 9, 15)
        jeudi = date(2026, 11, 12)
        self._punch(self.femme, jeudi, 9, 15)
        entries = self.env['hr.work.entry'].search([('employee_id', '=', self.femme.id), ('date', '=', JOUR)])
        entries.write({'state': 'validated'})
        avant = self._entries(self.femme, JOUR)
        self.assertIn('EARLY', avant)
        saisie = self.env['hr.work.entry'].search(
            [('employee_id', '=', self.femme.id), ('date', '=', jeudi), ('code', '=', 'WORK100')])
        saisie.duration = 7.5       # corrigée par les RH
        self._period()
        self.assertEqual(self._entries(self.femme, JOUR), avant)
        self.assertEqual(saisie.exists().duration, 7.5)
        # La retenue déjà payée reste, et les RH le savent.
        self.assertTrue(all(self._deductions(self.femme, JOUR).mapped('needs_review')))

    def test_sexe_renseigne_apres_coup(self):
        inconnue = self._employee('Sans sexe', False)
        self._period()
        self._punch(inconnue, JOUR, 9, 15)
        self.assertEqual(self._retenues(inconnue, JOUR), {'early': (1.0, 'validated')})
        inconnue.sex = 'female'
        self.assertFalse(self._deductions(inconnue, JOUR))

    def test_dispense_de_pointage_prestations_deja_generees(self):
        cadre = self._employee('Cadre', 'male', work_entry_source='calendar')
        cadre.version_id.generate_work_entries(date(2026, 11, 1), date(2026, 12, 31))
        lundi, mardi = date(2026, 11, 16), date(2026, 11, 17)
        saisie = self.env['hr.work.entry'].search([('employee_id', '=', cadre.id), ('date', '=', mardi)])
        rh = new_test_user(self.env, 'rh_ramadan', groups='base.group_user,hr.group_hr_manager',
                           company_id=self.company.id)
        saisie.with_user(rh).duration = 5.0
        period = self._period()
        self.assertEqual(self._entries(cadre, lundi), {'WORK100': 7.0})
        self.assertEqual(self._entries(cadre, mardi), {'WORK100': 5.0}, "corrigée par les RH")
        self.assertEqual(self._entries(cadre, VEILLE), {'WORK100': 8.0})
        self.assertEqual(self._entries(cadre, LENDEMAIN), {'WORK100': 8.0})
        period.unlink()
        self.assertEqual(self._entries(cadre, lundi), {'WORK100': 8.0})

    # ── Grand effectif, erreurs ──────────────────────────────────────────────

    def test_grand_effectif_en_arriere_plan(self):
        self.patch(type(self.env['hr.dz.day.refresh']), 'IMMEDIATE_LIMIT', 1)
        self._punch(self.homme, JOUR, 9, 16)
        self._punch(self.femme, JOUR, 9, 15)
        period = self._period()
        self.assertEqual(set(period.refresh_ids.mapped('state')), {'todo'})
        self.assertEqual(period.refresh_todo_count, 2)
        self.assertTrue(self._deductions(self.femme, JOUR), "pas encore traité")
        with self.enter_registry_test_mode():
            self.env.ref('hr_dz_work_entry.ir_cron_day_refresh').method_direct_trigger()
        self.assertEqual(set(period.refresh_ids.mapped('state')), {'done'})
        self.assertFalse(self._deductions(self.femme, JOUR))

    def test_une_erreur_reste_visible_et_n_arrete_pas_les_autres(self):
        self._punch(self.homme, JOUR, 9, 16)
        self._punch(self.femme, JOUR, 9, 15)
        Engine = type(self.env['hr.dz.work.entry.engine'])
        original = Engine.schedule_changed
        homme = self.homme

        def en_panne(engine, employee, date_from, date_to):
            if employee == homme:
                raise ValueError('panne')
            return original(engine, employee, date_from, date_to)
        self.patch(Engine, 'schedule_changed', en_panne)
        with self.assertLogs('odoo.addons.hr_dz_work_entry.models.hr_dz_day_refresh', 'ERROR'):
            period = self._period()
        lines = {r.employee_id: r for r in period.refresh_ids}
        self.assertEqual((lines[self.homme].state, lines[self.femme].state), ('error', 'done'))
        self.assertTrue(lines[self.homme].error)
        self.assertFalse(self._deductions(self.femme, JOUR))
        self.patch(Engine, 'schedule_changed', original)
        period.action_retry()
        self.assertEqual(lines[self.homme].state, 'done')
        self.assertFalse(self._deductions(self.homme, JOUR))


@tagged('post_install', '-at_install', 'dz_ramadan')
class TestPointeuse(RamadanCase):
    """Ce que le moteur de pointage lit de l'horaire suit la période."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if 'zkteco.device.attlog' not in cls.env:
            cls.skipTest(cls, "zkteco_connector n'est pas installé")
        cls.Attlog = cls.env['zkteco.device.attlog']
        device = cls.env['zkteco.device'].create({
            'serial_number': 'RAMADAN01', 'state': 'approved', 'company_id': cls.company.id})
        cls.homme.with_context(zkteco_commands_sent=True).write({
            'zkteco_pin': '9801', 'zkteco_authorized_device_ids': device.ids})

    def _brut(self, *stamps):
        for stamp in stamps:
            self.Attlog._store_or_process('RAMADAN01', '9801', stamp, 255, '1')

    def _presences(self):
        return [(a.check_in, a.check_out) for a in self.env['hr.attendance'].search(
            [('employee_id', '=', self.homme.id)], order='check_in')]

    @freeze_time('2026-12-05 08:00:00')
    def test_horaire_du_soir_qui_passe_minuit(self):
        self._period(mode='same', hour_from=20, hour_to=2)
        self._brut(utc(JOUR, 20), utc(JOUR, 26))
        self.assertEqual(self._presences(), [(utc(JOUR, 20), utc(JOUR, 26))])

    @freeze_time('2026-12-05 08:00:00')
    def test_periode_du_soir_saisie_apres_les_pointages(self):
        """20 h - 2 h, deux soirs de suite : sans la période, la sortie de 2 h ouvrait
        la journée du lendemain."""
        self._brut(utc(JOUR, 20), utc(JOUR, 26), utc(JOUR, 44), utc(JOUR, 50))
        self._period(mode='same', hour_from=20, hour_to=2)
        self.assertEqual(self._presences(), [(utc(JOUR, 20), utc(JOUR, 26)), (utc(JOUR, 44), utc(JOUR, 50))])

    @freeze_time('2026-12-05 08:00:00')
    def test_horaire_du_soir_qui_finit_a_minuit(self):
        """20 h - 24 h, sorti à 0 h 06 deux soirs de suite, période saisie avant ou après."""
        soirs = [(utc(JOUR, 20), utc(JOUR, 24.1)), (utc(JOUR, 44), utc(JOUR, 48.1))]
        period = self._period(mode='same', hour_from=20, hour_to=24)
        self._brut(*soirs[0], *soirs[1])
        self.assertEqual(self._presences(), soirs)
        period.unlink()
        self._period(mode='same', hour_from=20, hour_to=24)
        self.assertEqual(self._presences(), soirs)

    @freeze_time('2026-12-05 08:00:00')
    def test_heures_proposees_et_pause(self):
        self._period()
        self.assertEqual(self.Attlog._suggest_entry_dt(self.homme, utc(JOUR, 16)), utc(JOUR, 9))
        att = self._punch(self.homme, JOUR, 9, 16)
        self.assertEqual(self.Attlog._suggest_exit_dt(att), utc(JOUR, 16))
        self.assertEqual(self.Attlog._allowed_break_hours(self.homme, JOUR), 0.0)
        self.assertEqual(self.Attlog._allowed_break_hours(self.homme, VEILLE), 1.0)

    @freeze_time('2026-12-05 08:00:00')
    def test_pause_deja_enregistree(self):
        att = self._punch(self.homme, JOUR, 9, 16)
        pause = self.env['zkteco.attendance.break'].create({
            'attendance_id': att.id, 'break_start': utc(JOUR, 12), 'break_end': utc(JOUR, 12.5)})
        self.assertEqual(pause.duration_allowed, 1.0)
        period = self._period()
        self.assertEqual(pause.duration_allowed, 0.0)
        period.unlink()
        self.assertEqual(pause.duration_allowed, 1.0)
