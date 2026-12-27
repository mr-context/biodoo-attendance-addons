"""D40 : une nuit faite comme prévu ne donne aucune heure sup."""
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
