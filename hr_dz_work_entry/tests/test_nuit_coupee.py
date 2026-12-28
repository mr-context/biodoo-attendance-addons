"""D45 : une nuit coupée par une pause reste une seule journée de travail, celle où elle
commence. Le jour d'une présence est `hr.attendance.date`, et tout le reste le lit."""
from datetime import date, timedelta

from freezegun import freeze_time

from odoo.tests.common import tagged

from .common import OvertimeCase, at

DIMANCHE = date(2026, 10, 4)
SEMAINE = [DIMANCHE + timedelta(days=n) for n in range(5)]          # dimanche → jeudi
LUNDI, MARDI = SEMAINE[1:3]
VENDREDI, SAMEDI = date(2026, 10, 9), date(2026, 10, 10)


class NuitCoupeeCase(OvertimeCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.startClassPatcher(freeze_time('2026-10-12 12:00:00'))
        cls.veilleur = cls._employee('Veilleur', cls.nuit)

    @classmethod
    def _nuit_avec_pause(cls, name, evening, night):
        """evening : lignes du soir ; night : lignes du lendemain, pour chaque nuit."""
        return cls._calendar(name, [
            (day, *line) for eve in '60123'
            for day, lines in ((eve, evening), (str((int(eve) + 1) % 7), night)) for line in lines])

    def _cut_night(self, employee, day, start=22, pause=26, back=27, stop=30):
        return self._punch(employee, day, start, pause) | self._punch(employee, day, back, stop)

    def _days(self, employee):
        return self.env['hr.attendance'].search(
            [('employee_id', '=', employee.id)], order='check_in').mapped('date')


@tagged('post_install', '-at_install', 'dz_nuit', 'dz_nuit_coupee')
class TestPausePointee(NuitCoupeeCase):

    def test_semaine_entiere(self):
        """Les heures d'après la pause ne sont ni celles du lendemain, ni des heures sup."""
        gardien = self._employee('Gardien', self._nuit_avec_pause(
            'Pause à 2 h', [(22, 24)], [(0, 2), (2, 3, 'lunch'), (3, 6)]))
        for day in SEMAINE:
            self._cut_night(gardien, day)
        self.assertEqual(self._days(gardien), [day for day in SEMAINE for _half in range(2)])
        self.assertFalse(self._lines(gardien), 'aucune heure sup., le vendredi matin compris')
        self.engine.sync(gardien, DIMANCHE, SAMEDI)
        self.assertEqual([self._entries(gardien, day) for day in SEMAINE + [VENDREDI, SAMEDI]],
                         [{'WORK100': 7.0}] * 5 + [{}, {}])

    def test_pause_que_le_planning_ne_prevoit_pas(self):
        for day in SEMAINE:
            self._cut_night(self.veilleur, day)
        self.assertFalse(self._lines(self.veilleur))
        self.assertFalse(self._entries(self.veilleur, VENDREDI))
        self.assertEqual(self._entries(self.veilleur, SEMAINE[4])['WORK100'], 7.0)

    def test_heures_en_plus(self):
        """Resté jusqu'à 8 h : deux heures de plus que prévu, une heure de pause."""
        self._cut_night(self.veilleur, DIMANCHE, stop=32)
        self.assertEqual([self._overtime(self.veilleur, day) for day in (DIMANCHE, LUNDI)], [1.0, 0.0])

    def test_reprise_juste_apres_la_fin(self):
        """Sorti à 6 h, rappelé de 6 h 30 à 8 h 30 : toujours la nuit du dimanche."""
        self._cut_night(self.veilleur, DIMANCHE, pause=30, back=30.5, stop=32.5)
        self.assertEqual([self._overtime(self.veilleur, day) for day in (DIMANCHE, LUNDI)], [2.0, 0.0])

    def test_revenu_en_journee(self):
        """Sorti à 6 h, revenu de 8 h à 16 h : c'est la journée du lundi."""
        self._punch(self.veilleur, DIMANCHE, 22, 30)
        self._punch(self.veilleur, LUNDI, 8, 16)
        self.assertEqual(self._days(self.veilleur), [DIMANCHE, LUNDI])

    def test_plusieurs_pauses(self):
        for start, stop in ((22, 23.5), (24.25, 27), (27.5, 30)):
            self._punch(self.veilleur, DIMANCHE, start, stop)
        self.assertEqual(set(self._days(self.veilleur)), {DIMANCHE})

    def test_derniere_nuit_du_mois(self):
        self._cut_night(self.veilleur, date(2026, 9, 30))
        self.assertEqual(set(self._days(self.veilleur)), {date(2026, 9, 30)})
        self.assertFalse(self._entries(self.veilleur, date(2026, 10, 1)).get('WORK100'))

    def test_creees_d_un_coup(self):
        self.env['hr.attendance'].create([
            {'employee_id': self.veilleur.id, 'check_in': at(DIMANCHE, start), 'check_out': at(DIMANCHE, stop)}
            for start, stop in ((27, 30), (22, 26))])
        self.assertEqual(self._days(self.veilleur), [DIMANCHE] * 2)
        self.assertEqual(self._entries(self.veilleur, DIMANCHE)['WORK100'], 7.0)

    def test_arrive_apres_minuit(self):
        """En retard de deux heures et demie : c'est encore la nuit du dimanche."""
        self._cut_night(self.veilleur, DIMANCHE, start=24.5)
        self.assertEqual(self._days(self.veilleur), [DIMANCHE] * 2)
        self.assertEqual(self._entries(self.veilleur, DIMANCHE)['WORK100'], 4.5)


@tagged('post_install', '-at_install', 'dz_nuit', 'dz_nuit_coupee')
class TestLaMatineeResteUneMatinee(NuitCoupeeCase):

    def test_matin_sur_un_horaire_de_nuit(self):
        """Rotation non saisie : aucune nuit n'a eu lieu, 5 h - 13 h est la journée du lundi."""
        self._punch(self.veilleur, LUNDI, 5, 13)
        self.assertEqual(self._days(self.veilleur), [LUNDI])

    def test_nuit_puis_poste_du_matin(self):
        """Lundi : fin de nuit à 6 h, puis le poste de 6 h - 14 h."""
        agent = self._employee('Agent', self._calendar('Rotation', [('6', 22, 24), ('0', 0, 6), ('0', 6, 14)]))
        self._cut_night(agent, DIMANCHE)
        self._punch(agent, LUNDI, 6.25, 14)
        self.assertEqual(self._days(agent), [DIMANCHE, DIMANCHE, LUNDI])

    def test_equipe_de_jour(self):
        agent = self._employee('Agent de jour', self.jour)
        self._punch(agent, DIMANCHE, 8, 12)
        self._punch(agent, DIMANCHE, 13, 16)
        self._punch(agent, LUNDI, 5, 16)
        self.assertEqual(self._days(agent), [DIMANCHE, DIMANCHE, LUNDI])


@tagged('post_install', '-at_install', 'dz_nuit', 'dz_nuit_coupee')
class TestLaPremiereMoitieBouge(NuitCoupeeCase):
    """La reprise de 3 h dépend de l'arrivée de 22 h : saisie en retard, corrigée ou
    supprimée, celle-ci change le jour de l'autre."""

    def _state(self):
        return (self._overtime(self.veilleur, DIMANCHE), self._overtime(self.veilleur, LUNDI),
                self._entries(self.veilleur, DIMANCHE).get('WORK100', 0.0),
                self._entries(self.veilleur, LUNDI).get('WORK100', 0.0))

    def test_arrivee_saisie_en_retard(self):
        after = self._punch(self.veilleur, DIMANCHE, 27, 30)
        self.assertEqual(after.date, LUNDI, 'rien ne dit encore que la nuit a eu lieu')
        self._punch(self.veilleur, DIMANCHE, 22, 26)
        self.assertEqual(after.date, DIMANCHE)
        self.assertEqual(self._state(), (0.0, 0.0, 7.0, 0.0))

    def test_arrivee_supprimee(self):
        evening, after = self._cut_night(self.veilleur, DIMANCHE)
        evening.unlink()
        self.assertEqual(after.date, LUNDI)
        self.assertEqual(self._state(), (0.0, 0.0, 0.0, 3.0))

    def test_arrivee_corrigee(self):
        evening, after = self._cut_night(self.veilleur, DIMANCHE)
        evening.write({'check_in': at(DIMANCHE, 9), 'check_out': at(DIMANCHE, 12)})
        self.assertEqual(after.date, LUNDI)
        evening.write({'check_in': at(DIMANCHE, 22), 'check_out': at(DIMANCHE, 26)})
        self.assertEqual(after.date, DIMANCHE)
        self.assertEqual(self._state(), (0.0, 0.0, 7.0, 0.0))

    def test_arrivee_rendue_a_un_autre_employe(self):
        evening, after = self._cut_night(self.veilleur, DIMANCHE)
        autre = self._employee('Autre veilleur', self.nuit)
        evening.employee_id = autre
        self.assertEqual(after.date, LUNDI)

    def test_horaire_change_apres_coup(self):
        """Un planning de jour corrigé en planning de nuit : les jours sont relus."""
        agent = self._employee('Mal rangé', self.jour)
        after = self._cut_night(agent, DIMANCHE)[1]
        self.assertEqual(after.date, LUNDI)
        agent.version_id.resource_calendar_id = self.nuit
        self.engine.schedule_changed(agent, DIMANCHE, SAMEDI)
        self.assertEqual(after.date, DIMANCHE)
        self.assertEqual([self._overtime(agent, day) for day in (DIMANCHE, LUNDI)], [0.0, 0.0])
        self.assertEqual(self._entries(agent, DIMANCHE)['WORK100'], 7.0)


@tagged('post_install', '-at_install', 'dz_nuit', 'dz_nuit_coupee')
class TestPausePrevue(NuitCoupeeCase):
    """Où que tombe la pause au planning, la nuit est lue d'un seul tenant."""

    def _check(self, employee, hours, *halves):
        calendar = employee.resource_calendar_id
        self.assertEqual([self.engine._planned_hours(employee, calendar, day) for day in SEMAINE + [VENDREDI]],
                         [hours] * 5 + [0.0])
        for day in SEMAINE:
            for start, stop in halves:
                self._punch(employee, day, start, stop)
        self.assertEqual(set(self._days(employee)), set(SEMAINE))
        self.assertFalse(self._lines(employee))
        self.engine.sync(employee, DIMANCHE, SAMEDI)
        self.assertEqual([self._entries(employee, day) for day in SEMAINE + [VENDREDI]],
                         [{'WORK100': hours}] * 5 + [{}])

    def test_pause_a_minuit(self):
        self._check(self._employee('Pause à minuit', self._nuit_avec_pause(
            'Pause à minuit', [(20, 24)], [(0, 1, 'lunch'), (1, 5)])), 8.0, (20, 24), (25, 29))

    def test_pause_a_cheval_sur_minuit(self):
        self._check(self._employee('À cheval', self._nuit_avec_pause(
            'À cheval', [(20, 23), (23, 24, 'lunch')], [(0, 1, 'lunch'), (1, 5)])), 7.0, (20, 23), (25, 29))

    def test_pause_avant_minuit(self):
        self._check(self._employee('Pause le soir', self._nuit_avec_pause(
            'Pause le soir', [(18, 22), (22, 23, 'lunch'), (23, 24)], [(0, 3)])), 8.0, (18, 22), (23, 27))

    def test_deux_pauses(self):
        self._check(self._employee('Deux pauses', self._nuit_avec_pause(
            'Deux pauses', [(20, 24)], [(0, 1, 'lunch'), (1, 3), (3, 3.5, 'lunch'), (3.5, 5)])),
            7.5, (20, 24), (25, 27), (27.5, 29))

    def test_duree_de_la_pause(self):
        """La pause appartient à la nuit : celle du dimanche est prévue le lundi à 2 h."""
        calendar = self._nuit_avec_pause('Pause à 2 h', [(22, 24)], [(0, 2), (2, 3, 'lunch'), (3, 6)])
        gardien = self._employee('Gardien', calendar)
        self.assertEqual([self.engine._planned_pause(gardien, calendar, day) for day in SEMAINE + [VENDREDI]],
                         [1.0] * 5 + [0.0])
        jour = self._calendar('Bureau', [('6', 8, 12), ('6', 12, 13, 'lunch'), ('6', 13, 17)])
        self.assertEqual(self.engine._planned_pause(gardien, jour, DIMANCHE), 1.0)


@tagged('post_install', '-at_install', 'dz_nuit', 'dz_nuit_coupee')
class TestChangementDHoraire(NuitCoupeeCase):

    def _changes_on(self, day, before, after):
        agent = self._employee('Rotation', before)
        agent.create_version({'date_version': day, 'resource_calendar_id': after.id})
        return agent

    def test_derniere_nuit_avant_le_changement(self):
        """De nuit jusqu'à lundi soir, de jour dès mardi : la nuit du lundi finit à 6 h."""
        agent = self._changes_on(MARDI, self.nuit, self.jour)
        self._cut_night(agent, DIMANCHE)
        self._cut_night(agent, LUNDI)
        self._punch(agent, SEMAINE[3], 8, 16)
        self.assertEqual(self._days(agent), [DIMANCHE] * 2 + [LUNDI] * 2 + [SEMAINE[3]])
        self.assertFalse(self._lines(agent))

    def test_premiere_nuit_apres_le_changement(self):
        agent = self._changes_on(MARDI, self.jour, self.nuit)
        self._punch(agent, LUNDI, 8, 16)
        self._cut_night(agent, MARDI)
        self.assertEqual(self._days(agent), [LUNDI, MARDI, MARDI])
        self.assertFalse(self._lines(agent))


@tagged('post_install', '-at_install', 'dz_nuit', 'dz_nuit_coupee')
class TestPosteQuiFinitAMinuit(NuitCoupeeCase):

    def test_heures_en_plus_du_bon_jour(self):
        agent = self._employee('Du soir', self._calendar('Soir', [(day, 16, 24) for day in '60123']))
        self._cut_night(agent, DIMANCHE, start=16, pause=24, back=24.25, stop=25.75)
        self._punch(agent, LUNDI, 16, 25.5)
        self.assertEqual(self._days(agent), [DIMANCHE, DIMANCHE, LUNDI])
        self.assertEqual([self._overtime(agent, day) for day in SEMAINE[:3]], [1.5, 1.5, 0.0])
        self.assertEqual([self._entries(agent, day)['WORK100'] for day in SEMAINE[:2]], [8.0, 8.0])

    def test_poste_fini_a_22_h_reste_jusqu_a_0_h_30(self):
        """D50 : 2 h 30 en plus, le jour du poste ; le lendemain est une journée normale."""
        agent = self._employee('Du soir', self._calendar('14 h - 22 h', [(day, 14, 22) for day in '60123']))
        self._cut_night(agent, DIMANCHE, start=14, pause=22, back=22.25, stop=24.75)
        self._punch(agent, LUNDI, 14, 24.5)
        self._punch(agent, MARDI, 14, 22)
        self.assertEqual(self._days(agent), [DIMANCHE, DIMANCHE, LUNDI, MARDI])
        self.assertEqual([self._overtime(agent, day) for day in SEMAINE[:3]], [2.5, 2.5, 0.0])
        self.assertEqual([self._entries(agent, day)['WORK100'] for day in SEMAINE[:3]], [8.0] * 3)

    def test_reprise_apres_minuit_d_un_poste_fini_avant(self):
        """D50 : 15 h 30 - 23 h 30, pause à 23 h 45 et reprise à 0 h 15 : la même journée."""
        agent = self._employee('Du soir', self._calendar('Soir', [(day, 15.5, 23.5) for day in '60123']))
        self._cut_night(agent, DIMANCHE, start=15.5, pause=23.75, back=24.25, stop=26)
        self.assertEqual(self._days(agent), [DIMANCHE, DIMANCHE])
        self.assertEqual([self._overtime(agent, day) for day in SEMAINE[:2]], [2.0, 0.0])

    def test_jour_sans_horaire(self):
        """Repos d'un employé de jour, planning vide ou horaire flexible : aucune nuit, et
        aucune erreur."""
        for calendar in (self.jour, self.souple, self._calendar('Vide', [])):
            employee = self._employee(calendar.name, calendar)
            self.assertIsNone(self.engine._night_bounds(employee, SAMEDI))


@tagged('post_install', '-at_install', 'dz_nuit', 'dz_minuit')
class TestPosteQuiCommenceAMinuit(NuitCoupeeCase):
    """D47 : arrivé à 23 h 48 pour 0 h - 8 h."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.agent = cls._employee('De minuit', cls._calendar('Minuit', [(day, 0, 8) for day in '60123']))

    def test_semaine(self):
        for day in SEMAINE:
            self._punch(self.agent, day, -0.2, 8)
        self.assertEqual(self._days(self.agent), SEMAINE)
        self.engine.sync(self.agent, DIMANCHE - timedelta(days=1), SAMEDI)
        self.assertFalse(self._entries(self.agent, DIMANCHE - timedelta(days=1)), 'samedi : repos')
        for day in SEMAINE:
            self.assertEqual(self._overtime(self.agent, day), 0.2)
            self.assertEqual(self._entries(self.agent, day)['WORK100'], 8.0)
            self.assertNotIn('ABSENT', self._entries(self.agent, day))

    def test_arrive_a_l_heure(self):
        """À 0 h 05 ou à 0 h pile : aucune heure sup. (Odoo n'attendait que 7 h)."""
        self._punch(self.agent, DIMANCHE, 5 / 60, 8)
        self._punch(self.agent, LUNDI, 0, 8)
        self.assertEqual([self._overtime(self.agent, day) for day in (DIMANCHE, LUNDI)], [0.0, 0.0])
        Rule = self.env['hr.attendance.overtime.rule']
        self.assertAlmostEqual(
            Rule._get_expected_hours_from_contract(LUNDI, self.agent.version_id, 'week'), 40.0)

    def test_premier_du_mois(self):
        premier = date(2026, 10, 1)
        self._punch(self.agent, premier, -0.2, 8)
        self.assertEqual(self._days(self.agent), [premier])

    def test_apres_midi_saisie_en_retard(self):
        """Rotation non saisie : 16 h - 20 h, pause, 20 h 30 - 23 h 55. L'après-midi dit que
        la reprise est encore celle du jour."""
        after = self._punch(self.agent, DIMANCHE, 20.5, 23.9)
        self.assertEqual(after.date, LUNDI)
        afternoon = self._punch(self.agent, DIMANCHE, 16, 20)
        self.assertEqual(after.date, DIMANCHE)
        afternoon.unlink()
        self.assertEqual(after.date, LUNDI)

    def test_autres_horaires(self):
        """Seul un poste qui commence vers minuit prend la soirée de la veille."""
        matin = self._employee('Du matin', self._calendar('Matin', [(day, 5, 13) for day in '60123']))
        for employee in (matin, self.veilleur, self._employee('De jour', self.jour), self._employee('Libre', self.souple)):
            self._punch(employee, DIMANCHE, 23.5, 23.9)
            self.assertEqual(self._days(employee), [DIMANCHE], employee.name)


@tagged('post_install', '-at_install', 'dz_nuit', 'dz_minuit')
class TestNuitUnJourDeRepos(NuitCoupeeCase):
    """D48 : la nuit du vendredi, coupée ou non, est la journée du vendredi."""

    def test_heures_payees_le_bon_jour(self):
        self._cut_night(self.veilleur, VENDREDI)
        self._punch(self.veilleur, SAMEDI, 22, 30)
        self._punch(self.veilleur, SAMEDI + timedelta(days=1), 22, 30)
        self.assertEqual(self._days(self.veilleur), [VENDREDI, VENDREDI, SAMEDI, SAMEDI + timedelta(days=1)])
        self.assertEqual([self._overtime(self.veilleur, VENDREDI + timedelta(days=n)) for n in range(3)],
                         [7.0, 8.0, 0.0])

    def test_dernier_jour_travaille(self):
        """Planning mixte : le repos suit les heures du jour travaillé qui le précède."""
        agent = self._employee('Mixte', self._calendar(
            'Mixte', [('6', 22, 24), ('0', 0, 6), ('2', 8, 16)]))
        self.assertTrue(self.engine._night_bounds(agent, LUNDI), 'lendemain de la nuit du dimanche')
        self.assertIsNone(self.engine._night_bounds(agent, VENDREDI), 'après le mercredi de jour')
