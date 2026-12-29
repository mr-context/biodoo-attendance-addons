"""D45 : du pointage brut à la présence, la nuit coupée par une pause et la dernière nuit
avant un changement d'horaire."""
from datetime import date
from unittest.mock import patch

from freezegun import freeze_time

from odoo.tests import tagged

from .test_resolution import ResolutionCase, utc

ENTREE, SORTIE, PAUSE, RETOUR = 0, 1, 2, 3


@tagged('post_install', '-at_install', 'dz_attlog', 'dz_nuit_coupee')
class TestNuitCoupeePointee(ResolutionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.startClassPatcher(freeze_time('2026-10-12 12:00:00'))
        lines = []
        for eve in '60123':
            after = str((int(eve) + 1) % 7)
            lines += [(0, 0, {'name': 'Nuit', 'dayofweek': day, 'hour_from': start, 'hour_to': stop, 'day_period': period})
                      for day, start, stop, period in (
                          (eve, 22, 24, 'afternoon'), (after, 0, 2, 'morning'),
                          (after, 2, 3, 'lunch'), (after, 3, 6, 'morning'))]
        cls.pause_cal = cls.env['resource.calendar'].create({
            'name': 'Nuit avec pause', 'tz': 'Africa/Algiers', 'attendance_ids': lines, 'zkteco_use_punch_state': True})
        cls.guard = cls.env['hr.employee'].create({
            'name': 'Gardien', 'zkteco_pin': '505', 'tz': 'Africa/Algiers', 'resource_calendar_id': cls.pause_cal.id})
        (cls.guard | cls.night_emp).version_id.write({
            'date_version': date(2026, 1, 1), 'contract_date_start': date(2026, 1, 1)})

    def _night(self, employee, day, touches=(255,) * 4):
        moments = (utc(day, 22), utc(day + 1, 2), utc(day + 1, 3), utc(day + 1, 6))
        for moment, status in zip(moments, touches):
            self._device_punch(employee, moment, status)
        return [moments[:2], moments[2:]]

    def _pairs(self, employee):
        return [(a.check_in, a.check_out) for a in self._atts(employee)]

    def _check_nights(self, employee, touches=(255,) * 4):
        expected = [pair for day in range(4, 9) for pair in self._night(employee, day, touches)]
        self.assertEqual(self._pairs(employee), expected)
        self.assertEqual(self._atts(employee).mapped('date'),
                         [date(2026, 10, day) for day in range(4, 9) for _half in range(2)])
        self.assertFalse(self.Attlog.search([('employee_id', '=', employee.id), ('state', '=', 'anomaly')]))
        for attendance in self._atts(employee):
            self.assertEqual(self.Attlog._work_day_of(employee, attendance.check_in), attendance.date)

    def test_pause_prevue(self):
        self._check_nights(self.guard)

    def test_pause_non_prevue(self):
        self._check_nights(self.night_emp)

    def test_pause_prevue_avec_les_touches(self):
        self._check_nights(self.guard, (ENTREE, PAUSE, RETOUR, SORTIE))
        pauses = self.env['zkteco.attendance.break'].search([('employee_id', '=', self.guard.id)], order='break_start')
        self.assertEqual(pauses.mapped('duration_allowed'), [1.0] * 5, 'la première nuit et la dernière comprises')
        self.assertEqual(pauses.mapped('compliance'), ['ok'] * 5)
        self.assertEqual(pauses.mapped('date'), [date(2026, 10, day) for day in range(4, 9)])
        pauses._refresh_allowed()
        self.assertEqual(pauses.mapped('duration_allowed'), [1.0] * 5)

    def test_sortie_de_pause_oubliee(self):
        """Entrée 22 h, retour 3 h, sortie 6 h : tout reste dans la même nuit."""
        for moment, status in ((utc(4, 22), ENTREE), (utc(5, 3), RETOUR), (utc(5, 6), SORTIE)):
            self._device_punch(self.guard, moment, status)
        self.assertEqual(self._pairs(self.guard), [(utc(4, 22), False), (utc(5, 3), utc(5, 6))])
        self.assertEqual(self._atts(self.guard).mapped('date'), [date(2026, 10, 4)] * 2)

    def test_arrive_apres_minuit(self):
        self._device_punch(self.guard, utc(5, 0, 30))
        self._device_punch(self.guard, utc(5, 6))
        self._night(self.guard, 5)
        self.assertEqual(self._atts(self.guard).mapped('date'), [date(2026, 10, day) for day in (4, 5, 5)])
        self.assertEqual(self.Attlog._work_day_of(self.guard, utc(5, 0, 30)), date(2026, 10, 4))

    def test_touche_corrigee_en_pleine_nuit(self):
        """Pause pointée « entrée » par erreur : corriger la touche refait la nuit entière."""
        self._night(self.guard, 4, (ENTREE, ENTREE, RETOUR, SORTIE))
        self.Attlog.search([('employee_id', '=', self.guard.id), ('timestamp', '=', utc(5, 2))]).touche = str(PAUSE)
        self.assertEqual(self._pairs(self.guard), [(utc(4, 22), utc(5, 2)), (utc(5, 3), utc(5, 6))])

    def test_rendre_la_main_au_moteur(self):
        self._night(self.guard, 4)
        after = self._atts(self.guard)[1]
        after.check_out = utc(5, 7)
        self.assertTrue(after.zkteco_manual_edit)
        after.action_zkteco_rearm()
        self.assertEqual(self._pairs(self.guard), [(utc(4, 22), utc(5, 2)), (utc(5, 3), utc(5, 6))])

    def test_heures_proposees(self):
        """Pointage manquant : la sortie de la nuit est à 6 h, l'entrée la veille à 22 h."""
        self._device_punch(self.guard, utc(4, 22))
        evening = self._atts(self.guard)
        self.assertEqual(self.Attlog._suggest_exit_dt(evening), utc(5, 6))
        self.assertEqual(self.Attlog._suggest_entry_dt(self.guard, utc(5, 6)), utc(4, 22))
        self.assertEqual(self.Attlog._suggest_entry_dt(self.day_emp, utc(5, 17)), utc(5, 8))
        self.assertEqual(self.Attlog._suggest_entry_dt(self.day_emp, utc(9, 17)), utc(9, 8), 'jour de repos')

    def test_sans_le_module_des_prestations(self):
        """Le connecteur des pointeuses seul lit la même nuit prévue dans le planning."""
        days = [date(2026, 10, day) for day in range(4, 9)]
        evenings = self.env['hr.employee'].create([{
            'name': 'Du soir', 'tz': 'Africa/Algiers', 'resource_calendar_id': self.env['resource.calendar'].create({
                'name': 'Soir', 'tz': 'Africa/Algiers', 'attendance_ids': [
                    (0, 0, {'name': 'Soir', 'dayofweek': day, 'hour_from': start, 'hour_to': stop,
                            'day_period': 'afternoon'}) for day in '60123']}).id}
            for start, stop in ((16, 24), (14, 22))])
        both_weeks = self.env['hr.employee'].create({
            'name': 'Du soir, deux semaines', 'tz': 'Africa/Algiers',
            'resource_calendar_id': evenings[1].resource_calendar_id.copy().id})
        both_weeks.resource_calendar_id.switch_calendar_type()      # ajoute un titre à 0 h le lundi
        # La même nuit en une ligne (22-30), sans pause puis coupée par une pause à 2 h.
        after = {day: str((int(day) + 1) % 7) for day in '60123'}
        one_line = self.env['hr.employee'].create([{
            'name': 'Une ligne', 'tz': 'Africa/Algiers', 'resource_calendar_id': self.env['resource.calendar'].create({
                'name': 'Une ligne', 'tz': 'Africa/Algiers', 'attendance_ids': [
                    (0, 0, {'name': 'Nuit', 'dayofweek': day, 'hour_from': start, 'hour_to': stop, 'day_period': period})
                    for day, start, stop, period in lines]}).id}
            for lines in (
                [(day, 22, 30, 'afternoon') for day in '60123'],
                [line for day in '60123' for line in (
                    (day, 22, 26, 'afternoon'), (after[day], 2, 3, 'lunch'), (after[day], 3, 6, 'morning'))])])
        for employee in one_line:
            self.assertEqual([self.Attlog._night_bounds(employee, day) for day in days],
                             [self.Attlog._night_bounds(self.guard, day) for day in days])
        self.assertEqual([self.Attlog._allowed_break_hours(employee, days[0]) for employee in one_line], [0, 1])
        for employee in (self.guard, self.night_emp, *evenings, both_weeks, *one_line, self.day_emp):
            expected = [self.Attlog._night_bounds(employee, day) for day in days]
            pauses = [self.Attlog._allowed_break_hours(employee, day) for day in days]
            with patch.object(type(self.Attlog), '_dz_engine', lambda self: None):
                self.assertEqual([self.Attlog._night_bounds(employee, day) for day in days], expected)
                self.assertEqual([self.Attlog._allowed_break_hours(employee, day) for day in days], pauses)
        self.assertIsNone(expected[0], 'employé de jour')


@tagged('post_install', '-at_install', 'dz_attlog', 'dz_nuit_coupee')
class TestChangementDHoraire(ResolutionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.startClassPatcher(freeze_time('2026-10-12 12:00:00'))

    def _rotation(self, before, after, day):
        employee = self.env['hr.employee'].create({
            'name': 'Rotation', 'zkteco_pin': '506', 'tz': 'Africa/Algiers', 'resource_calendar_id': before.id})
        employee.version_id.write({'date_version': date(2026, 1, 1), 'contract_date_start': date(2026, 1, 1)})
        employee.create_version({'date_version': date(2026, 10, day), 'resource_calendar_id': after.id})
        return employee

    def test_derniere_nuit_avant_le_changement(self):
        """De nuit jusqu'au lundi soir, de jour dès mardi : la sortie de mardi 6 h revient à
        l'entrée de lundi 22 h."""
        agent = self._rotation(self.night_cal, self.day_cal, 6)
        moments = [utc(4, 22), utc(5, 6), utc(5, 22), utc(6, 6), utc(7, 8), utc(7, 17)]
        for moment in moments:
            self._device_punch(agent, moment)
        self.assertEqual([(a.check_in, a.check_out) for a in self._atts(agent)],
                         list(zip(moments[::2], moments[1::2])))
        self.assertEqual(self._atts(agent).mapped('date'), [date(2026, 10, day) for day in (4, 5, 7)])
        self.assertFalse(self.Attlog.search([('employee_id', '=', agent.id), ('state', '=', 'anomaly')]))

    def test_pause_et_touches_du_bon_horaire(self):
        """Les réglages de pause sont ceux de l'horaire de CE jour, pas de l'horaire actuel."""
        self.day_cal.write({'zkteco_use_punch_state': True, 'zkteco_break_tolerance': 7, 'attendance_ids': [
            (0, 0, {'name': 'Pause', 'dayofweek': '6', 'hour_from': 12, 'hour_to': 13, 'day_period': 'lunch'})]})
        self.night_cal.zkteco_use_punch_state = False
        agent = self._rotation(self.day_cal, self.night_cal, 6)
        for moment, status in ((utc(4, 8), ENTREE), (utc(4, 12), PAUSE), (utc(4, 13), RETOUR), (utc(4, 17), SORTIE)):
            self._device_punch(agent, moment, status)
        pause = self.env['zkteco.attendance.break'].search([('employee_id', '=', agent.id)])
        self.assertEqual((pause.duration_allowed, round(pause.tolerance * 60)), (1.0, 7))


@tagged('post_install', '-at_install', 'dz_attlog', 'dz_nuit_coupee')
class TestPosteQuiFinitAMinuit(ResolutionCase):
    """16 h - 24 h : personne ne pointe sa sortie à minuit pile. Quelques minutes après,
    c'est encore la sortie du soir, pas l'entrée du lendemain."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.startClassPatcher(freeze_time('2026-10-12 12:00:00'))

    def _agent(self, *lines, pin='507'):
        calendar = self.env['resource.calendar'].create({
            'name': 'Soir', 'tz': 'Africa/Algiers', 'attendance_ids': [
                (0, 0, {'name': 'Soir', 'dayofweek': day, 'hour_from': start, 'hour_to': stop, 'day_period': period})
                for day in '60123' for start, stop, period in lines]})
        agent = self.env['hr.employee'].create({
            'name': 'Du soir', 'zkteco_pin': pin, 'tz': 'Africa/Algiers', 'resource_calendar_id': calendar.id})
        agent.version_id.write({'date_version': date(2026, 1, 1), 'contract_date_start': date(2026, 1, 1)})
        return agent

    def _check_week(self, agent, *moments):
        """moments : (jour en plus, heure, minute), par paires, chaque jour du dimanche au jeudi."""
        punches = [utc(day + more, hour, minute) for day in range(4, 9) for more, hour, minute in moments]
        for moment in punches:
            self._device_punch(agent, moment)
        attendances = self._atts(agent)
        self.assertEqual([(a.check_in, a.check_out) for a in attendances], list(zip(punches[::2], punches[1::2])))
        self.assertEqual(attendances.mapped('date'),
                         [date(2026, 10, day) for day in range(4, 9) for _half in range(len(moments) // 2)])
        self.assertEqual([self.Attlog._work_day_of(agent, a.check_in) for a in attendances], attendances.mapped('date'))
        self.assertFalse(self.Attlog.search([('employee_id', '=', agent.id), ('state', '=', 'anomaly')]))
        return attendances

    def test_sorti_peu_apres_minuit(self):
        attendances = self._check_week(self._agent((16, 24, 'afternoon')), (0, 16, 0), (1, 0, 6))
        self.assertEqual([round(hours, 2) for hours in attendances.mapped('worked_hours')], [8.1] * 5)

    def test_sorti_juste_avant_minuit(self):
        self._check_week(self._agent((16, 24, 'afternoon')), (0, 16, 0), (0, 23, 58))

    def test_sorti_apres_minuit_avec_une_pause(self):
        self._check_week(
            self._agent((16, 20, 'afternoon'), (20, 20.5, 'lunch'), (20.5, 24, 'afternoon')),
            (0, 16, 0), (0, 20, 0), (0, 20, 30), (1, 0, 6))

    def test_reprise_apres_minuit(self):
        """Pause à 23 h 45, reprise à 0 h 15 : toujours la journée du soir."""
        self._check_week(self._agent((16, 24, 'afternoon')), (0, 16, 0), (0, 23, 45), (1, 0, 15), (1, 1, 30))

    # ── D50 : le poste finit avant minuit, l'employé reste des heures en plus ─

    def test_poste_fini_avant_minuit_reste_tard(self):
        """14 h - 22 h, 15 h - 23 h, 15 h 30 - 23 h 30 : sorti à 0 h 30, c'est la même journée."""
        for start, stop, minute in ((14, 22, 0), (15, 23, 0), (15.5, 23.5, 30)):
            with self.subTest(stop=stop), self.cr.savepoint() as savepoint:
                attendances = self._check_week(
                    self._agent((start, stop, 'afternoon')), (0, int(start), minute), (1, 0, 30))
                self.assertEqual(len(attendances), 5)
                savepoint.rollback()

    def test_poste_fini_avant_minuit_avec_une_pause(self):
        self._check_week(self._agent((14, 18, 'afternoon'), (18, 18.5, 'lunch'), (18.5, 22, 'afternoon')),
                         (0, 14, 0), (0, 18, 0), (0, 18, 30), (1, 0, 30))

    def test_trois_heures_en_plus_au_plus(self):
        """Fini à 22 h : à 1 h 30, ce n'est plus la même journée."""
        agent = self._agent((14, 22, 'afternoon'))
        self.assertEqual(self.Attlog._night_bounds(agent, date(2026, 10, 5))[-1].hour, 1)
        for hours in ((8, 17), (13, 21)):
            day_agent = self._agent((*hours, 'afternoon'), pin='6%02d' % hours[0])
            self.assertIsNone(self.Attlog._night_bounds(day_agent, date(2026, 10, 5)), hours)

    def test_sortie_du_soir_oubliee(self):
        """Lundi 14 h sans sortie, mardi 14 h - 22 h : deux journées."""
        agent = self._agent((14, 22, 'afternoon'))
        for moment in (utc(5, 14), utc(6, 14), utc(6, 22)):
            self._device_punch(agent, moment)
        self.assertEqual([(a.check_in, a.check_out, a.date) for a in self._atts(agent)], [
            (utc(5, 14), False, date(2026, 10, 5)), (utc(6, 14), utc(6, 22), date(2026, 10, 6))])

    def test_soir_puis_matin(self):
        """Resté jusqu'à 0 h 30, revenu à 5 h pour remplacer un collègue du matin."""
        agent = self._agent((14, 22, 'afternoon'))
        moments = [utc(5, 14), utc(6, 0, 30), utc(6, 5), utc(6, 13)]
        for moment in moments:
            self._device_punch(agent, moment)
        self.assertEqual([(a.check_in, a.check_out, a.date) for a in self._atts(agent)], [
            (*moments[:2], date(2026, 10, 5)), (*moments[2:], date(2026, 10, 6))])

    def test_revenu_avant_minuit(self):
        """Fini à 22 h, rappelé à 23 h 15 : avant minuit, c'est toujours la même journée."""
        self._check_week(self._agent((14, 22, 'afternoon')), (0, 14, 0), (0, 22, 0), (0, 23, 15), (1, 0, 30))

    def test_retour_de_pause_oublie(self):
        """Pause de 18 h sans retour, sortie à 23 h 10 : rien ne passe au lendemain."""
        agent = self._agent((14, 22, 'afternoon'))
        for moment in (utc(5, 14), utc(5, 18), utc(5, 23, 10)):
            self._device_punch(agent, moment)
        self.assertEqual(self._atts(agent).mapped('date'), [date(2026, 10, 5)] * 2)
        self.assertEqual(self.Attlog._work_day_of(agent, utc(5, 23, 10)), date(2026, 10, 5))

    def test_venu_la_nuit_sans_avoir_fait_le_soir(self):
        """Une équipe du soir appelée de 0 h 30 à 8 h : rien la veille, c'est ce jour-là."""
        agent = self._agent((14, 22, 'afternoon'))
        self._device_punch(agent, utc(6, 0, 30))
        self._device_punch(agent, utc(6, 8))
        self.assertEqual([(a.check_in, a.check_out, a.date) for a in self._atts(agent)],
                         [(utc(6, 0, 30), utc(6, 8), date(2026, 10, 6))])


@tagged('post_install', '-at_install', 'dz_attlog', 'dz_minuit')
class TestPosteQuiCommenceAMinuit(ResolutionCase):
    """D47 : 0 h - 8 h, tout le monde arrive un peu avant minuit. C'est déjà la journée qui
    commence, pas la veille."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.startClassPatcher(freeze_time('2026-10-12 12:00:00'))
        cls.calendar = cls.env['resource.calendar'].create({
            'name': 'Minuit', 'tz': 'Africa/Algiers', 'attendance_ids': [
                (0, 0, {'name': 'Minuit', 'dayofweek': day, 'hour_from': 0, 'hour_to': 8, 'day_period': 'morning'})
                for day in '60123']})
        cls.agent = cls.env['hr.employee'].create({
            'name': 'De minuit', 'zkteco_pin': '508', 'tz': 'Africa/Algiers', 'resource_calendar_id': cls.calendar.id})
        cls.agent.version_id.write({'date_version': date(2026, 1, 1), 'contract_date_start': date(2026, 1, 1)})

    def _check(self, *presences):
        """presences : (entrée, sortie, jour d'octobre), pointées puis relues."""
        for start, stop, _day in presences:
            self._device_punch(self.agent, start)
            self._device_punch(self.agent, stop)
        self._read(*presences)

    def _read(self, *presences):
        attendances = self._atts(self.agent)
        self.assertEqual([(a.check_in, a.check_out, a.date.day) for a in attendances], list(presences))
        for attendance in attendances:
            self.assertEqual(self.Attlog._work_day_of(self.agent, attendance.check_in), attendance.date)
        self.assertFalse(self.Attlog.search([('employee_id', '=', self.agent.id), ('state', '=', 'anomaly')]))

    def test_semaine_entiere(self):
        """Du samedi soir au jeudi matin, en avance ou en retard de quelques minutes."""
        self._check(*[(utc(day - 1, 23, 48), utc(day, 8, 5), day) for day in (4, 5)],
                    (utc(6, 0, 5), utc(6, 7, 58), 6),
                    *[(utc(day - 1, 23, 48), utc(day, 8, 5), day) for day in (7, 8)])

    def test_pointages_recus_dans_le_desordre(self):
        punches = [(utc(day - 1, 23, 48), utc(day, 8, 5), day) for day in (4, 5, 6)]
        for moment in sorted((moment for punch in punches for moment in punch[:2]), key=lambda m: (m.hour, -m.day)):
            self._device_punch(self.agent, moment)
        self._read(*punches)

    def test_pause_pointee(self):
        self._check((utc(4, 23, 48), utc(5, 4), 5), (utc(5, 4, 30), utc(5, 8), 5),
                    (utc(5, 23, 48), utc(6, 4), 6), (utc(6, 4, 30), utc(6, 8), 6))

    def test_venu_quatre_heures_plus_tot(self):
        """Remplacement partagé : l'un reste jusqu'à midi, l'autre arrive pour 20 h."""
        self._check((utc(4, 23, 48), utc(5, 12, 5), 5), (utc(5, 19, 55), utc(6, 8), 6))

    def test_poste_du_soir_non_saisi(self):
        """Resté sur l'horaire de minuit, il travaille 16 h - 23 h 55 : sa sortie n'est pas
        une arrivée."""
        self._check(*[(utc(day, 16), utc(day, 23, 55), day) for day in (4, 5, 6)])

    def test_travaille_un_jour_de_repos(self):
        self._check((utc(8, 23, 48), utc(9, 8, 5), 9))

    def test_heure_d_entree_proposee(self):
        self.assertEqual(self.Attlog._suggest_entry_dt(self.agent, utc(5, 8, 5)), utc(5, 0))


@tagged('post_install', '-at_install', 'dz_attlog', 'dz_minuit')
class TestNuitUnJourDeRepos(ResolutionCase):
    """D48 : appelé un jour de repos, l'employé de nuit vient à ses heures habituelles."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.startClassPatcher(freeze_time('2026-10-20 12:00:00'))
        cls.evening_cal = cls.env['resource.calendar'].create({
            'name': 'Soir', 'tz': 'Africa/Algiers', 'attendance_ids': [
                (0, 0, {'name': 'Soir', 'dayofweek': day, 'hour_from': 16, 'hour_to': 24, 'day_period': 'afternoon'})
                for day in '60123']})
        cls.evening_emp = cls.env['hr.employee'].create({
            'name': 'Du soir', 'zkteco_pin': '509', 'tz': 'Africa/Algiers', 'resource_calendar_id': cls.evening_cal.id})
        (cls.evening_emp | cls.night_emp | cls.day_emp).version_id.write({
            'date_version': date(2026, 1, 1), 'contract_date_start': date(2026, 1, 1)})

    def _check(self, employee, *presences):
        for start, stop, _day in presences:
            self._device_punch(employee, start)
            if stop:
                self._device_punch(employee, stop)
        attendances = self._atts(employee)
        self.assertEqual([(a.check_in, a.check_out, a.date.day) for a in attendances], list(presences))
        for attendance in attendances:
            self.assertEqual(self.Attlog._work_day_of(employee, attendance.check_in), attendance.date)

    def test_nuits_du_vendredi_et_du_samedi(self):
        """Du jeudi soir au lundi matin, sans un soir de repos."""
        self._check(self.night_emp, *[(utc(day, 21, 55), utc(day + 1, 6, 5), day) for day in (8, 9, 10, 11)])
        self.assertFalse(self.Attlog.search([('employee_id', '=', self.night_emp.id), ('state', '=', 'anomaly')]))

    def test_avec_une_pause(self):
        self._check(self.night_emp, (utc(9, 22), utc(10, 2), 9), (utc(10, 3), utc(10, 6), 9))

    def test_poste_du_soir(self):
        """Vendredi 16 h - 0 h 06, puis samedi."""
        self._check(self.evening_emp, (utc(9, 16), utc(10, 0, 6), 9), (utc(10, 16), utc(11, 0, 6), 10))

    def test_en_journee(self):
        """Appelé vendredi et samedi de 8 h à 18 h 05 (inventaire) : deux journées."""
        self._check(self.night_emp, (utc(9, 8), utc(9, 18, 5), 9), (utc(10, 8), utc(10, 18, 5), 10))

    def test_en_journee_un_seul_jour(self):
        """Entre la nuit du jeudi et celle du dimanche, un vendredi de 8 h à 16 h."""
        self._check(self.night_emp, (utc(8, 22), utc(9, 6), 8), (utc(9, 8), utc(9, 16), 9), (utc(11, 22), utc(12, 6), 11))

    def test_sortie_oubliee_puis_nuit_suivante(self):
        """Deux arrivées à 22 h ne font pas une présence de 24 h."""
        self._check(self.night_emp, (utc(9, 22), False, 9), (utc(10, 22), False, 10), (utc(11, 22), utc(12, 6), 11))

    def test_employe_de_jour_qui_oublie_sa_sortie(self):
        """Vendredi 14 h, sortie oubliée ; samedi 8 h - 12 h est une autre journée."""
        self._check(self.day_emp, (utc(9, 14), False, 9), (utc(10, 8), utc(10, 12), 10))

    def test_employe_de_jour_reste_tard(self):
        self._check(self.day_emp, (utc(9, 20), False, 9), (utc(10, 5), utc(10, 12), 10))
