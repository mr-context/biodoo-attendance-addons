"""D40, D41 : une nuit faite comme prévu ne donne aucune heure sup., et un horaire
flexible n'en donne qu'au-delà de la durée du jour."""
from datetime import date, timedelta

from freezegun import freeze_time

from odoo.tests.common import tagged

from .common import OvertimeCase

DIMANCHE = date(2026, 10, 4)
SEMAINE = [DIMANCHE + timedelta(days=n) for n in range(5)]          # dimanche → jeudi
VENDREDI, SAMEDI = date(2026, 10, 9), date(2026, 10, 10)


@tagged('post_install', '-at_install', 'dz_nuit')
class TestEquipeDeNuit(OvertimeCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.veilleur = cls._employee('Veilleur', cls.nuit)

    @freeze_time('2026-10-12 12:00:00')
    def test_semaine_faite_comme_prevu(self):
        for day in SEMAINE:
            self._punch(self.veilleur, day, 22, 30)
        self.assertFalse(self._lines(self.veilleur), 'aucune ligne, même de quelques secondes')
        self.engine.sync(self.veilleur, DIMANCHE, SAMEDI)
        self.assertEqual([self._entries(self.veilleur, day) for day in SEMAINE + [VENDREDI, SAMEDI]],
                         [{'WORK100': 8.0}] * 5 + [{}, {}])

    @freeze_time('2026-10-05 12:00:00')
    def test_nuit_du_dernier_jour_du_mois(self):
        """Du mercredi 30 septembre au jeudi 1er octobre : elle reste en septembre."""
        fin, debut = date(2026, 9, 30), date(2026, 10, 1)
        self._punch(self.veilleur, fin, 22, 30)
        self._punch(self.veilleur, debut, 22, 30)
        self.assertFalse(self._lines(self.veilleur))
        self.assertEqual([self._entries(self.veilleur, day) for day in (fin, debut)], [{'WORK100': 8.0}] * 2)

    def test_heures_en_plus_de_chaque_nuit(self):
        for day in SEMAINE:
            self._punch(self.veilleur, day, 22, 31)
        self.assertEqual([self._overtime(self.veilleur, day) for day in SEMAINE], [1.0] * 5)

    def test_nuit_d_un_jour_de_repos(self):
        self._punch(self.veilleur, VENDREDI, 22, 30)
        self._punch(self.veilleur, SAMEDI, 22, 30)
        self.assertEqual([self._overtime(self.veilleur, day) for day in (VENDREDI, SAMEDI)], [8.0, 8.0])

    def test_nuit_avec_pause_au_planning(self):
        """22 h - 2 h, pause, 3 h - 6 h : sept heures par nuit, la première comprise."""
        lines = [line for day in '60123' for tomorrow in [str((int(day) + 1) % 7)] for line in (
            (day, 22, 24), (tomorrow, 0, 2), (tomorrow, 2, 3, 'lunch'), (tomorrow, 3, 6))]
        calendar = self._calendar('Nuit avec pause', lines)
        gardien = self._employee('Gardien', calendar)
        self.assertEqual([self.engine._planned_hours(gardien, calendar, day) for day in SEMAINE + [VENDREDI]],
                         [7.0] * 5 + [0.0])
        for day in SEMAINE:
            self._punch(gardien, day, 22, 30)
        self.assertFalse(self._lines(gardien))

    def test_nuit_puis_poste_du_matin(self):
        """Rotation : la nuit du dimanche, puis 6 h - 14 h le mardi et le mercredi."""
        calendar = self._calendar('Rotation', [('6', 22, 24), ('0', 0, 6), ('1', 6, 14), ('2', 6, 14)])
        agent = self._employee('Agent', calendar)
        self._punch(agent, DIMANCHE, 22, 30)
        self._punch(agent, date(2026, 10, 6), 6, 14)
        self._punch(agent, date(2026, 10, 7), 6, 15)
        self.assertEqual([self._overtime(agent, date(2026, 10, day)) for day in (4, 6, 7)], [0.0, 0.0, 1.0])

    def test_nuit_et_ferie(self):
        """La nuit appartient au jour où elle commence : celle de la veille est
        normale, celle du férié est payée en entier."""
        self._holiday(date(2026, 10, 6))
        for day in SEMAINE:
            self._punch(self.veilleur, day, 22, 30)
        self.assertEqual([self._overtime(self.veilleur, day) for day in SEMAINE], [0.0, 0.0, 8.0, 0.0, 0.0])

    def test_nuit_autour_d_un_conge(self):
        """Un congé du mardi n'enlève rien à la nuit commencée le lundi."""
        leave_type = self.env['hr.leave.type'].create({
            'name': 'Congé (nuit)', 'requires_allocation': False, 'leave_validation_type': 'no_validation'})
        self.env['hr.leave'].create({
            'employee_id': self.veilleur.id, 'holiday_status_id': leave_type.id,
            'request_date_from': date(2026, 10, 6), 'request_date_to': date(2026, 10, 6)})
        for day in (4, 5, 7):
            self._punch(self.veilleur, date(2026, 10, day), 22, 30)
        self.assertFalse(self._lines(self.veilleur))

    def test_heures_attendues_a_la_semaine(self):
        """Règle hebdomadaire d'Odoo : cinq nuits de huit heures."""
        Rule = self.env['hr.attendance.overtime.rule']
        self.assertAlmostEqual(
            Rule._get_expected_hours_from_contract(date(2026, 10, 6), self.veilleur.version_id, 'week'), 40.0)


@tagged('post_install', '-at_install', 'dz_nuit')
class TestHorairesFlexibles(OvertimeCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.sami = cls._employee('Sami', cls.souple)

    @freeze_time('2026-10-12 12:00:00')
    def test_seules_les_heures_en_trop(self):
        self._punch(self.sami, DIMANCHE, 8, 19)
        self._punch(self.sami, SEMAINE[1], 11, 19)
        self._punch(self.sami, SEMAINE[2], 9, 14)
        self.assertEqual([self._overtime(self.sami, day) for day in SEMAINE[:3]], [3.0, 0.0, 0.0])
        self.assertEqual([self._entries(self.sami, day) for day in SEMAINE[:3]],
                         [{'WORK100': 8.0, 'OT50': 3.0}, {'WORK100': 8.0}, {'WORK100': 5.0}])

    def test_volume_de_la_semaine(self):
        """Pour une règle à la semaine : 40 h, et sa part en moins par jour férié."""
        Rule = self.env['hr.attendance.overtime.rule']
        version = self.sami.version_id
        self.assertAlmostEqual(Rule._get_expected_hours_from_contract(date(2026, 10, 6), version, 'week'), 40.0)
        self._holiday(date(2026, 10, 6))
        self.assertAlmostEqual(
            Rule._get_expected_hours_from_contract(date(2026, 10, 6), version, 'week'), 40.0 * 6 / 7)

    def test_conge_de_quelques_heures(self):
        """Deux heures de congé, puis huit heures de travail : deux heures sup."""
        leave_type = self.env['hr.leave.type'].create({
            'name': 'Congé (heures)', 'requires_allocation': False, 'leave_validation_type': 'no_validation',
            'request_unit': 'hour'})
        self.env['hr.leave'].create({
            'employee_id': self.sami.id, 'holiday_status_id': leave_type.id, 'request_unit_hours': True,
            'request_date_from': DIMANCHE, 'request_date_to': DIMANCHE,
            'request_hour_from': 8, 'request_hour_to': 10})
        self._punch(self.sami, DIMANCHE, 10, 18)
        self.assertEqual(self._overtime(self.sami, DIMANCHE), 2.0)

    @freeze_time('2026-10-12 12:00:00')
    def test_ferie_travaille(self):
        self._holiday(date(2026, 10, 6))
        for day in SEMAINE[1:4]:
            self._punch(self.sami, day, 9, 17)
        self.assertEqual([self._overtime(self.sami, day) for day in SEMAINE[1:4]], [0.0, 8.0, 0.0])
        self.assertEqual(self._entries(self.sami, date(2026, 10, 6)).get('OT50'), 8.0)

    @freeze_time('2026-10-12 12:00:00')
    def test_pas_de_recuperation_de_jour_de_repos(self):
        """Trois heures en plus ne valent pas un jour de repos travaillé."""
        policy = self.sami._dz_attendance_policy()
        policy.write({'recovery_enabled': True, 'recovery_rest_day_mode': 'recovered',
                      'recovery_overtime_mode': 'paid'})
        self._punch(self.sami, DIMANCHE, 8, 19)
        self.assertEqual(self._entries(self.sami, DIMANCHE), {'WORK100': 8.0, 'OT50': 3.0})
        self.assertFalse(self.env['hr.dz.recovery'].search([('employee_id', '=', self.sami.id)]))
