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
        """Le connecteur des pointeuses seul lit la même nuit dans le planning."""
        days = [date(2026, 10, day) for day in range(4, 11)]
        evening = self.env['hr.employee'].create({
            'name': 'Du soir', 'tz': 'Africa/Algiers', 'resource_calendar_id': self.env['resource.calendar'].create({
                'name': '16 h - minuit', 'tz': 'Africa/Algiers', 'attendance_ids': [
                    (0, 0, {'name': 'Soir', 'dayofweek': day, 'hour_from': 16, 'hour_to': 24, 'day_period': 'afternoon'})
                    for day in '60123']}).id})
        for employee in (self.guard, self.night_emp, evening, self.day_emp):
            expected = [self.Attlog._night_bounds(employee, day) for day in days]
            with patch.object(type(self.Attlog), '_dz_engine', lambda self: None):
                self.assertEqual([self.Attlog._night_bounds(employee, day) for day in days], expected)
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

    def _agent(self, *lines):
        calendar = self.env['resource.calendar'].create({
            'name': 'Soir', 'tz': 'Africa/Algiers', 'attendance_ids': [
                (0, 0, {'name': 'Soir', 'dayofweek': day, 'hour_from': start, 'hour_to': stop, 'day_period': period})
                for day in '60123' for start, stop, period in lines]})
        agent = self.env['hr.employee'].create({
            'name': 'Du soir', 'zkteco_pin': '507', 'tz': 'Africa/Algiers', 'resource_calendar_id': calendar.id})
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
