"""D66 : une nuit se saisit en une ligne (dimanche 22:00 → lundi 06:00) et donne partout le
même résultat qu'en deux lignes ; les congés, qu'Odoo coupait à minuit, deviennent justes."""
from collections import Counter
from datetime import date, datetime, timedelta

import pytz
from freezegun import freeze_time
from lxml import etree
from psycopg2.errors import CheckViolation

from odoo.exceptions import ValidationError
from odoo.tests import Form
from odoo.tests.common import tagged
from odoo.tools import mute_logger

from .common import DIMANCHE_JEUDI, OvertimeCase, at

DIMANCHE = date(2026, 10, 4)
LUNDI, MARDI, MERCREDI, JEUDI, VENDREDI, SAMEDI = (DIMANCHE + timedelta(days=n) for n in range(1, 7))
ALGER = pytz.timezone('Africa/Algiers')


class UneLigneCase(OvertimeCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.startClassPatcher(freeze_time('2026-10-12 12:00:00'))
        nights = [(eve, str((int(eve) + 1) % 7)) for eve in DIMANCHE_JEUDI]
        cls.une = cls._calendar('Nuit, une ligne', [(eve, 22, 30) for eve, _next in nights])
        cls.deux_pause = cls._calendar('Pause, deux lignes', [
            line for eve, after in nights
            for line in ((eve, 22, 24), (after, 0, 2), (after, 2, 3, 'lunch'), (after, 3, 6))])
        cls.une_pause = cls._calendar('Pause, une ligne', [
            line for eve, after in nights
            for line in ((eve, 22, 26), (after, 2, 3, 'lunch'), (after, 3, 6))])
        cls.paires = ((cls.nuit, cls.une), (cls.deux_pause, cls.une_pause))

    @staticmethod
    def _rows(lines):
        return sorted((line.week_type or '', line.dayofweek, line.hour_from, line.hour_to, line.day_period,
                       line.name, line.duration_days, line.sequence) for line in lines if not line.display_type)


@tagged('post_install', '-at_install', 'dz_nuit', 'dz_une_ligne')
class TestMemeResultat(UneLigneCase):

    def test_planned_hours(self):
        for two, one in self.paires:
            for day in (DIMANCHE + timedelta(days=n) for n in range(14)):
                self.assertEqual(self.engine._usual_intervals(one, day), self.engine._usual_intervals(two, day), day)
            for calendar in (two, one):
                self.env.add_to_compute(calendar._fields['hours_per_day'], calendar)
            self.assertEqual((one._get_days_per_week(), one.hours_per_day, one.hours_per_week),
                             (two._get_days_per_week(), two.hours_per_day, two.hours_per_week))

    def test_the_planned_pause(self):
        for calendar in (self.deux_pause, self.une_pause):
            employee = self._employee(calendar.name, calendar)
            self.assertEqual([self.engine._planned_pause(employee, calendar, DIMANCHE + timedelta(days=n))
                              for n in range(7)], [1.0] * 5 + [0.0] * 2)

    def test_a_worked_week(self):
        """À l'heure, en retard, parti tôt, resté 2 h de plus, férié, pas venu."""
        self._holiday(MERCREDI)
        for two, one in self.paires:
            results = []
            for calendar in (two, one):
                employee = self._employee(calendar.name, calendar)
                self._punch(employee, DIMANCHE, 22, 30)
                self._punch(employee, LUNDI, 23.5, 32)
                self._punch(employee, MARDI, 22, 26)
                self._punch(employee, MARDI, 27, 29)
                self._punch(employee, MERCREDI, 22, 30)
                self.engine.sync(employee, DIMANCHE, SAMEDI)
                facts = self.engine.day_facts(employee, DIMANCHE, SAMEDI)
                results.append([(fact['day'], fact['status'], fact['planned'], fact['attendances'].mapped('date'),
                                 self._entries(employee, fact['day']), self._overtime(employee, fact['day']))
                                for fact in facts])
            self.assertEqual(results[1], results[0])
            self.assertEqual([row[1] for row in results[1]],
                             ['present', 'present', 'present', 'holiday', 'absent', 'off', 'off'])

    def test_staff_who_do_not_punch(self):
        """Prestations créées par Odoo d'après le planning."""
        first, last = datetime(2026, 10, 3, 23), datetime(2026, 10, 10, 22, 59, 59)
        for two, one in self.paires:
            results = []
            for calendar in (two, one):
                employee = self._employee(calendar.name, calendar, work_entry_source='calendar')
                employee.version_id._generate_work_entries(first, last)
                results.append([self._entries(employee, DIMANCHE + timedelta(days=n)) for n in range(7)])
            self.assertTrue(any(results[0]))
            self.assertEqual(results[1], results[0])


@tagged('post_install', '-at_install', 'dz_nuit', 'dz_une_ligne')
class TestCongesDeNuit(UneLigneCase):
    """Une nuit donne le même congé, saisie en une ou en deux lignes (D73)."""
    horaires = ('une', 'une_pause')

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.simple, cls.avec_pause = (getattr(cls, name) for name in cls.horaires)
        cls.types = {unit: cls.env['hr.leave.type'].create({
            'name': 'Congé %s' % unit, 'requires_allocation': False, 'request_unit': unit,
            'leave_validation_type': 'no_validation', 'company_id': cls.company.id})
            for unit in ('day', 'half_day', 'hour')}
        cls.veilleur = cls._employee('Veilleur', cls.simple)

    def _leave(self, first, last=None, employee=None, unit='day', **vals):
        return self.env['hr.leave'].create(dict({
            'employee_id': (employee or self.veilleur).id, 'holiday_status_id': self.types[unit].id,
            'request_date_from': first, 'request_date_to': last or first}, **vals))

    def _duration(self, *args, **kwargs):
        leave = self._leave(*args, **kwargs)
        result = leave.number_of_days, round(leave.number_of_hours, 2)
        leave.action_refuse()
        return result

    def test_whole_nights(self):
        for (first, last), expected in {
                (DIMANCHE, DIMANCHE): (1, 8), (LUNDI, LUNDI): (1, 8), (JEUDI, JEUDI): (1, 8),
                (DIMANCHE, JEUDI): (5, 40), (LUNDI, MARDI): (2, 16),
                (JEUDI, JEUDI + timedelta(days=3)): (2, 16),
                (VENDREDI, JEUDI + timedelta(days=3)): (1, 8)}.items():
            self.assertEqual(self._duration(first, last), expected, (first, last))

    def test_the_leave_ends_when_the_night_ends(self):
        leave = self._leave(DIMANCHE)
        self.assertEqual((leave.date_from, leave.date_to), (at(DIMANCHE, 22), at(DIMANCHE, 30)))
        self.assertEqual((leave.request_date_from, leave.request_date_to), (DIMANCHE, DIMANCHE))
        self._leave(LUNDI)      # la nuit suivante reste libre : pas de chevauchement

    def test_a_night_with_a_pause(self):
        guard = self._employee('Gardien', self.avec_pause)
        self.assertEqual(self._duration(DIMANCHE, employee=guard), (1, 7))
        self.assertEqual(self._duration(LUNDI, employee=guard), (1, 7))
        self.assertEqual(self._duration(DIMANCHE, JEUDI, employee=guard), (5, 35))

    def test_half_a_night(self):
        first = self._leave(DIMANCHE, unit='half_day', request_date_from_period='am', request_date_to_period='am')
        second = self._leave(LUNDI, unit='half_day', request_date_from_period='pm', request_date_to_period='pm')
        self.assertEqual([(leave.number_of_days, round(leave.number_of_hours, 2)) for leave in first | second],
                         [(0.5, 4)] * 2)
        self.assertEqual((first.date_from, first.date_to), (at(DIMANCHE, 22), at(DIMANCHE, 26)))
        self.assertEqual((second.date_from, second.date_to), (at(LUNDI, 26), at(LUNDI, 30)))

    def test_whole_nights_counted_in_halves(self):
        """Congé « par demi-journée » pris en entier, planning en deux lignes d'avant le 1.12 compris
        (1 jour pour 0 h - 6 h et 0,5 pour 22 h - 24 h, soit 1,5 jour par nuit)."""
        guard = self._employee('Gardien', self.avec_pause)
        self.simple.attendance_ids.filtered(lambda line: line.hour_from == 0).duration_days = 1
        whole = {'unit': 'half_day', 'request_date_from_period': 'am', 'request_date_to_period': 'pm'}
        self.assertEqual(self._duration(DIMANCHE, **whole), (1, 8))
        self.assertEqual(self._duration(DIMANCHE, JEUDI, **whole), (5, 40))
        self.assertEqual(self._duration(DIMANCHE, employee=guard, **whole), (1, 7))
        self.assertEqual(self._duration(DIMANCHE, employee=guard, **dict(whole, request_date_to_period='am')), (0.5, 4))

    def test_a_few_hours_across_midnight(self):
        leave = self._leave(DIMANCHE, unit='hour', request_hour_from=23, request_hour_to=2)
        self.assertEqual((leave.date_from, leave.date_to), (at(DIMANCHE, 23), at(DIMANCHE, 26)))
        self.assertEqual((leave.number_of_days, round(leave.number_of_hours, 2)), (0.375, 3))
        day = self._employee('De jour', self.jour)
        # Un poste de jour ne passe pas minuit : Odoo refuse, comme avant.
        with mute_logger('odoo.sql_db'), self.assertRaises(CheckViolation), self.cr.savepoint():
            self._leave(DIMANCHE, employee=day, unit='hour', request_hour_from=15, request_hour_to=9)

    def test_a_public_holiday_is_a_whole_night(self):
        """Férié lundi : la nuit du lundi n'est pas décomptée, celle du dimanche l'est en entier."""
        self._holiday(LUNDI)
        self.assertEqual(self._duration(DIMANCHE), (1, 8))
        self.assertEqual(self._duration(DIMANCHE, MARDI), (2, 16))
        self.assertEqual(self._duration(MARDI), (1, 8))

    def test_only_the_nights_on_leave(self):
        self._leave(LUNDI)
        statuses = {fact['day']: fact['status'] for fact in self.engine.day_facts(self.veilleur, DIMANCHE, SAMEDI)}
        self.assertEqual([statuses[DIMANCHE], statuses[LUNDI], statuses[MARDI]], ['absent', 'leave', 'absent'])
        self.assertEqual([self.engine._expected_hours(self.veilleur, self.simple, day)
                          for day in (DIMANCHE, LUNDI, MARDI)], [8.0, 0.0, 8.0])
        self.engine.sync(self.veilleur, DIMANCHE, SAMEDI)
        self.assertEqual(sum(self._entries(self.veilleur, LUNDI).values()), 8.0)
        self.assertNotIn(self.types['day'].work_entry_type_id.code, self._entries(self.veilleur, MARDI))

    def test_two_weeks_of_leave(self):
        """Du 4 au 15 : dix nuits, pas onze jours."""
        self.assertEqual(self._duration(DIMANCHE, DIMANCHE + timedelta(days=11)), (10, 80))

    def test_the_morning_after_the_last_night_is_free(self):
        with self.assertRaises(ValidationError):    # « pas censé travailler pendant cette période »
            self._leave(VENDREDI)

    def test_the_schedule_changes_the_next_day(self):
        """Dernière nuit avant de passer de jour : elle finit le lendemain, mais elle est de l'ancien horaire."""
        self.veilleur.version_id.contract_date_start = DIMANCHE - timedelta(days=60)
        self.veilleur.create_version({'date_version': LUNDI, 'resource_calendar_id': self.jour.id})
        leave = self._leave(DIMANCHE)
        self.assertEqual((leave.resource_calendar_id, leave.number_of_days, round(leave.number_of_hours, 2)),
                         (self.simple, 1, 8))

    def test_a_leave_granted_before_does_not_move(self):
        """Accordé quand Odoo coupait à minuit (lundi 0 h à 24 h) : il garde ses chiffres, et la nuit
        de dimanche reste libre."""
        old = self._leave(LUNDI)
        self.env.flush_all()
        self.env.cr.execute("UPDATE hr_leave SET date_from = %s, date_to = %s, number_of_hours = 7 WHERE id = %s",
                            (at(LUNDI, 0), at(LUNDI, 24), old.id))
        self.env.invalidate_all()
        self.assertEqual(self._duration(DIMANCHE), (1, 8))
        self.assertEqual((old.date_from, old.date_to, old.number_of_hours), (at(LUNDI, 0), at(LUNDI, 24), 7))
        with self.assertRaises(ValidationError):
            self._leave(DIMANCHE, LUNDI)

    def test_who_does_not_punch(self):
        """Dispensé de pointage : prestations créées par Odoo d'après l'horaire et les congés."""
        self.veilleur.version_id.work_entry_source = 'calendar'
        self._holiday(MERCREDI)
        self._leave(LUNDI)
        self.veilleur.generate_work_entries(DIMANCHE, SAMEDI)
        # Odoo range ces heures par jour de calendrier (2 h dimanche, 6 h lundi) : le total est juste.
        total = Counter()
        for day in (DIMANCHE + timedelta(days=n) for n in range(7)):
            total.update(self._entries(self.veilleur, day))
        found = {code: round(hours, 1) for code, hours in total.items()}
        self.assertEqual(found, {'WORK100': 24, self.types['day'].work_entry_type_id.code: 8, 'FERIE': 8})


@tagged('post_install', '-at_install', 'dz_nuit', 'dz_une_ligne', 'dz_conge_deux_lignes')
class TestCongesDeNuitDeuxLignes(TestCongesDeNuit):
    allow_inherited_tests_method = True
    horaires = ('nuit', 'deux_pause')

    def test_schedules_that_do_not_cross_midnight(self):
        """Ce qu'ils donnaient avant ne bouge pas, poste qui finit à minuit pile compris."""
        evening = self._calendar('16 h - minuit', [(day, 16, 24) for day in DIMANCHE_JEUDI])
        guard, always = (self._calendar('24 h', [(str(day), 0, 24) for day in days]) for days in (DIMANCHE_JEUDI, range(7)))
        for calendar, hours in ((self.jour, 8), (evening, 8), (guard, 24), (always, 24)):
            self.assertFalse(calendar._dz_has_nights(), calendar.name)
            employee = self._employee(calendar.name, calendar)
            self.assertEqual(self._duration(DIMANCHE, JEUDI, employee=employee), (5, 5 * hours), calendar.name)
            self.assertEqual(self._duration(LUNDI, employee=employee), (1, hours), calendar.name)
        first = datetime.combine(LUNDI, datetime.min.time())
        self.assertEqual(always._get_unusual_days(first, first + timedelta(days=1)), {
            str(LUNDI): False, str(MARDI): False})


@tagged('post_install', '-at_install', 'dz_nuit', 'dz_une_ligne')
class TestLectureParOdoo(UneLigneCase):

    def _intervals(self, calendar, start, stop, resource=None):
        found = calendar._attendance_intervals_batch(
            ALGER.localize(start), ALGER.localize(stop), resource, tz=ALGER)[resource.id if resource else False]
        return [(begin.replace(tzinfo=None), end.replace(tzinfo=None)) for begin, end, _line in found]

    def test_nights_in_one_piece(self):
        midnight = datetime.combine(DIMANCHE, datetime.min.time())
        nights = [(midnight + timedelta(days=n, hours=22), midnight + timedelta(days=n, hours=30)) for n in range(5)]
        employee = self._employee('Veilleur', self.une)
        for resource in (None, employee.resource_id):
            self.assertEqual(self._intervals(self.une, midnight, midnight + timedelta(days=7), resource), nights)
        self.assertEqual(self._intervals(self.une, nights[1][0].replace(hour=0), nights[1][0].replace(hour=23)),
                         [(nights[0][0] + timedelta(hours=2), nights[0][1]),
                          (nights[1][0], nights[1][0] + timedelta(hours=1))], 'coupées aux bornes demandées')

    def test_a_day_line_beside_a_night(self):
        mixed = self._calendar('Mixte', [('6', 22, 30), ('0', 14, 22)])
        midnight = datetime.combine(DIMANCHE, datetime.min.time())
        self.assertEqual([(end - begin).total_seconds() / 3600 for begin, end in
                          self._intervals(mixed, midnight, midnight + timedelta(days=7))], [8, 8])
        self.assertEqual(mixed.get_work_hours_count(
            ALGER.localize(midnight), ALGER.localize(midnight + timedelta(days=7)), compute_leaves=False), 16)

    def test_two_weeks(self):
        """Nuits la première semaine seulement : celle du dimanche finit dans la deuxième."""
        both = self._calendar('Une semaine sur deux', [(day, 22, 30) for day in DIMANCHE_JEUDI])
        both.switch_calendar_type()
        both.attendance_ids.filtered(lambda line: line.week_type == '1' and not line.display_type).unlink()
        midnight = datetime(2026, 10, 12)       # semaine de type 0
        found = self._intervals(both, midnight, midnight + timedelta(days=14))
        self.assertEqual([begin.date().isoformat() for begin, _end in found],
                         ['2026-10-12', '2026-10-13', '2026-10-14', '2026-10-15', '2026-10-18'])
        self.assertEqual(found[-1][1], datetime(2026, 10, 19, 6))
        self.assertEqual([bool(self.engine._usual_intervals(both, midnight.date() + timedelta(days=n)))
                          for n in range(8)], [True] * 4 + [False] * 2 + [True, False])

    def test_days_off(self):
        """Le matin où finit la dernière nuit n'est pas un jour travaillé."""
        for calendar in (self.une, self.nuit, self.une_pause, self.deux_pause):
            off = calendar._get_unusual_days(datetime.combine(VENDREDI, datetime.min.time()),
                                             datetime.combine(VENDREDI + timedelta(days=3), datetime.min.time()))
            self.assertEqual([off[str(VENDREDI + timedelta(days=n))] for n in range(3)], [True, True, False], calendar.name)


@tagged('post_install', '-at_install', 'dz_nuit', 'dz_une_ligne')
class TestSaisie(UneLigneCase):

    def _day(self, number):
        return dict(self.env['resource.calendar.attendance']._fields['dayofweek']._description_selection(self.env))[number]

    def _toggle(self, calendar, active):
        form = Form(calendar)
        form.dz_night_shift = active
        return form

    def test_join_then_split(self):
        """Désactiver retrouve les lignes de départ, enregistré entre-temps ou non."""
        self.nuit.attendance_ids.filtered(lambda line: line.hour_from == 0).write({'name': 'Fin de nuit'})
        for two, one in self.paires:
            before = self._rows(two.attendance_ids)
            form = self._toggle(two, True)
            self.assertEqual(self._rows(two.attendance_ids), before, "rien n'est enregistré")
            form.dz_night_shift = False
            form.save()
            self.assertEqual(self._rows(two.attendance_ids), before)
            self._toggle(two, True).save()
            self.assertEqual([row[1:5] for row in self._rows(two.attendance_ids)],
                             [row[1:5] for row in self._rows(one.attendance_ids)])
            self.assertTrue(two.dz_night_shift)
            self._toggle(two, False).save()
            self.assertEqual(self._rows(two.attendance_ids), before)
            self.assertFalse(two.dz_night_shift)

    def test_the_button_does_not_save(self):
        """L'interrupteur d'Odoo enregistre d'office, et saute alors la réunion des lignes."""
        field = etree.fromstring(self.nuit.get_view(view_type='form')['arch']).find('.//field[@name="dz_night_shift"]')
        self.assertIn("'autosave': False", field.get('options', ''))

    def test_split_nights_typed_in_one_line(self):
        """Sans lignes de départ à retrouver : deux moitiés, d'un demi-jour chacune."""
        self._toggle(self.une, False).save()
        self.assertEqual({row[2:5] + row[6:7] for row in self._rows(self.une.attendance_ids)},
                         {(0, 6, 'morning', 0.5), (22, 24, 'afternoon', 0.5)})
        self.assertEqual(len(self.une.attendance_ids), 10)

    def test_average_after_joining(self):
        self._toggle(self.nuit, True).save()
        self.assertEqual((self.nuit.hours_per_day, self.nuit.hours_per_week), (8.0, 40.0))
        self.assertEqual(set(self.nuit.attendance_ids.mapped('duration_days')), {1.0}, 'une nuit = un jour')

    def test_other_lines_stay(self):
        evening = self._calendar('Soir', [(day, 16, 24) for day in DIMANCHE_JEUDI])
        always = self._calendar('Jour et nuit', [(str(day), 0, 24) for day in range(7)])
        for calendar in (self.jour, evening, always):
            before = self._rows(calendar.attendance_ids)
            self._toggle(calendar, True).save()
            self.assertEqual(self._rows(calendar.attendance_ids), before, calendar.name)

    def test_both_weeks(self):
        """La nuit du dimanche finit le lundi de l'autre semaine."""
        self.nuit.switch_calendar_type()
        before = self._rows(self.nuit.attendance_ids)
        self._toggle(self.nuit, True).save()
        lines = self.nuit.attendance_ids.filtered(lambda line: not line.display_type)
        self.assertEqual({(line.hour_from, line.hour_to) for line in lines}, {(22, 30)})
        self.assertEqual(len(lines), 10)
        self.assertEqual((self.nuit.hours_per_day, self.nuit.hours_per_week), (8.0, 40.0))
        self.assertEqual({self.engine._hours_of(self.engine._usual_intervals(self.nuit, DIMANCHE + timedelta(days=n)))
                          for n in range(14)}, {0, 8.0})
        self._toggle(self.nuit, False).save()
        tabs = self.nuit.attendance_ids_1st_week, self.nuit.attendance_ids_2nd_week
        self.assertEqual([len(tab) for tab in tabs], [11, 11], "l'onglet relu aussitôt, titre compris")
        self.assertEqual(self._rows(self.nuit.attendance_ids), before)
        self.assertEqual((self.nuit.hours_per_day, self.nuit.hours_per_week), (8.0, 40.0))

    def test_nights_typed_before_the_button(self):
        """Saisie en cours, pas encore enregistrée : elle est reprise aussi, sur une ou deux semaines."""
        weeks = self.jour.copy({'name': 'Deux semaines'}).with_env(self.env)
        weeks.switch_calendar_type()
        for calendar, evening, morning, count in (
                (self.jour, 'attendance_ids', 'attendance_ids', 6),
                (weeks, 'attendance_ids_1st_week', 'attendance_ids_2nd_week', 13)):
            form = Form(calendar)
            for name, day, start, stop in ((evening, '6', 22, 24), (morning, '0', 0, 6)):
                with getattr(form, name).new() as line:
                    line.name, line.dayofweek, line.hour_from, line.hour_to = 'Garde', day, start, stop
            form.dz_night_shift = True
            form.save()
            self.assertEqual(calendar.attendance_ids.filtered(lambda line: line.name == 'Garde').mapped('hour_to'), [30])
            self.assertEqual(len(calendar.attendance_ids), count)

    def test_type_a_night(self):
        form = Form(self.env['resource.calendar'])
        form.name, form.dz_night_shift = 'Veilleurs', True
        for index in reversed(range(len(form.attendance_ids))):
            form.attendance_ids.remove(index)
        for start, stop, expected in ((22, 6, (30, self._day('0'))), (16, 0, (24, self._day('0'))), (8, 16, (16, self._day('6')))):
            with form.attendance_ids.new() as line:
                line.name, line.dayofweek, line.day_period = 'Nuit', '6', 'afternoon'
                line.hour_from = start
                line.dz_hour_end = stop
                self.assertEqual((line.hour_to, line.dz_day_end), expected)
                self.assertEqual(line.dz_hour_end, stop)
            form.attendance_ids.remove(0)
        with form.attendance_ids.new() as line:
            line.name, line.dayofweek, line.hour_from, line.dz_hour_end = 'Nuit', '5', 22, 6
        calendar = form.save()
        self.assertEqual([(line.dayofweek, line.hour_from, line.hour_to) for line in calendar.attendance_ids],
                         [('5', 22, 30)])
        self.assertEqual(calendar.hours_per_day, 8.0)

    def test_where_the_end_of_a_cut_night_counts(self):
        """Après la pause, les lignes du lundi disent qu'elles comptent pour la nuit de dimanche."""
        sunday = 'Nuit de %s' % self._day('6').lower()
        self.assertEqual({(line.dayofweek, line.hour_from): line.dz_night_of
                          for line in self.une_pause.attendance_ids if line.dayofweek in '60'},
                         {('6', 22): False, ('0', 2): sunday, ('0', 3): sunday, ('0', 22): False})

    def test_overlaps(self):
        for lines in ([('6', 22, 30), ('0', 4, 12)], [('5', 22, 30), ('6', 0, 4)], [('0', 22, 30), ('1', 5, 6, 'lunch')]):
            with self.assertRaises(ValidationError, msg=lines), self.cr.savepoint():
                self._calendar('Chevauchement', lines)
        self._calendar('Nuit puis matin', [('6', 22, 30), ('0', 6, 14)])

    def test_a_schedule_copied_from_a_night_schedule(self):
        """Le nouvel horaire reprend celui de la société : s'il est de nuit, il s'affiche ainsi."""
        self.company.resource_calendar_id = self.une
        copied = self.env['resource.calendar'].create({'name': 'Repris', 'company_id': self.company.id})
        self.assertTrue(copied.dz_night_shift)
        self.assertEqual({line.hour_to for line in copied.attendance_ids}, {30.0})
