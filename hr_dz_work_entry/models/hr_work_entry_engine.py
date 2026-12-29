"""
Moteur unique de calcul des prestations à partir des pointages.

Pour chaque employé dont la version (contrat) est en source « Présences », et
pour chaque jour de la période, le moteur compare ce qui était PRÉVU (planning)
à ce qui s'est PASSÉ (pointages, fériés, congés) et en déduit les prestations :

    jour pointé                          → Présence (+ heures sup. approuvées,
                                           au taux des règles d'heures sup. d'Odoo)
    férié                                → type du jour férié
    congé validé, jour ouvré sans pointage → type du congé
    jour ouvré terminé (délai de la politique), ni pointage, ni férié, ni congé
                                         → Absence non justifiée (ABSENT)
    entrée sans sortie                   → selon la politique (journée prévue,
                                           absence, ou temps pointé seul)

Règles de propriété (qui a le droit de modifier quoi) :
- le moteur ne crée, ne modifie et ne supprime QUE ses propres prestations
  (dz_origin = 'auto') encore non validées ;
- un jour où existe une prestation saisie ou corrigée par les RH
  (dz_origin = 'manual') ou une prestation validée appartient aux RH : le
  moteur n'y touche plus ;
- les prestations issues d'une retenue (dz_origin = 'deduction') sont gérées
  par le circuit des retenues de retard / départ (hr_dz_attendance_anomaly),
  pas par le moteur.

Le calcul est un rapprochement idempotent : on peut le relancer autant de fois
qu'on veut. Une absence créée pendant qu'une pointeuse était hors ligne est
remplacée par la présence réelle dès que ses pointages arrivent.

Les jours sont des jours LOCAUX (fuseau du planning, à défaut celui de
l'employé, à défaut Africa/Algiers) : un pointage à 0 h 30 heure d'Alger
appartient bien à ce jour-là, et non à la veille en UTC.
"""

import logging
import threading
from collections import defaultdict
from datetime import datetime, time, timedelta

import pytz

from odoo.exceptions import UserError
from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.tools import float_compare

_logger = logging.getLogger(__name__)

ENGINE_CTX = 'dz_work_entry_engine'
DEFAULT_TZ = 'Africa/Algiers'
# Sortie d'une nuit de travail : au-delà, c'est la journée suivante. Une arrivée, elle,
# n'est encore cette nuit que dans l'heure qui suit sa fin.
NIGHT_MARGIN = timedelta(hours=3)
NIGHT_RETURN = timedelta(hours=1)
# Arrivé en avance : jusque-là, c'est déjà le début de la nuit.
NIGHT_EARLY = timedelta(hours=4)
# Un jour de repos, l'employé a pu venir en journée : seule une arrivée proche compte.
NIGHT_EARLY_REST = timedelta(hours=2)
# Poste de minuit : jusqu'à 4 h de remplacement avant son début, et 1 h de marge.
MIDNIGHT_EARLY = timedelta(hours=5)
# Un férié saisi en heure universelle ou européenne déborde de 1 h sur le jour voisin.
HOLIDAY_OVERFLOW = timedelta(hours=2)


class HrDzWorkEntryEngine(models.AbstractModel):
    _name = 'hr.dz.work.entry.engine'
    _description = 'Moteur de calcul des prestations (pointages → prestations)'

    # ── Fuseau, bornes et calendrier ─────────────────────────────────────────

    @api.model
    def _tz(self, employee, version=None):
        calendar = (version and version.resource_calendar_id) or employee.resource_calendar_id
        name = (calendar and calendar.tz) or employee.tz or DEFAULT_TZ
        try:
            return pytz.timezone(name)
        except pytz.UnknownTimeZoneError:
            return pytz.timezone(DEFAULT_TZ)

    @api.model
    def _local_date(self, dt_utc, tz):
        """Datetime naïf UTC (stockage Odoo) → date locale."""
        return pytz.utc.localize(dt_utc).astimezone(tz).date()

    @api.model
    def _to_utc(self, moment, tz):
        """Heure locale naïve → UTC naïf (stockage Odoo)."""
        return tz.localize(moment).astimezone(pytz.utc).replace(tzinfo=None)

    @api.model
    def _utc_bounds(self, date_from, date_to, tz):
        """Jours locaux [date_from, date_to] → bornes UTC naïves [début, fin[."""
        return (self._to_utc(datetime.combine(date_from, time.min), tz),
                self._to_utc(datetime.combine(date_to + timedelta(days=1), time.min), tz))

    @api.model
    def _local_days(self, dt_from, dt_to, tz, clip_from, clip_to):
        """Jours locaux couverts par un intervalle UTC, limités à la période."""
        first = self._local_date(dt_from, tz)
        # La fin d'un intervalle est exclusive en pratique (23:59:59 ou minuit
        # du lendemain) : on recule d'une seconde pour ne pas déborder.
        last = self._local_date(dt_to - timedelta(seconds=1), tz) if dt_to > dt_from else first
        day = max(first, clip_from)
        while day <= min(last, clip_to):
            yield day
            day += timedelta(days=1)

    @api.model
    def _leave_days(self, leave, tz, clip_from, clip_to):
        """Jours d'un congé : ceux demandés. Le congé de la nuit de dimanche finit lundi à
        6 h, mais la nuit de lundi est travaillée."""
        first = leave.request_date_from or self._local_date(leave.date_from, tz)
        last = leave.request_date_to or self._local_date(leave.date_to - timedelta(seconds=1), tz)
        first, last = max(first, clip_from), min(last, clip_to)
        return [first + timedelta(days=n) for n in range((last - first).days + 1)]

    @api.model
    def _calendar(self, employee, version=None):
        """Planning qui s'applique : celui du contrat, sinon celui de l'employé."""
        return (version and version.resource_calendar_id) or employee.resource_calendar_id

    @api.model
    def _planned_intervals(self, employee, calendar, day):
        """Créneaux prévus au planning pour ce jour, en heure locale (naïve).

        SEULE définition du « prévu » dans biodoo : le moteur de prestations, la
        détection des retards / départs et les rapports s'en servent tous.
        - plannings sur deux semaines respectés ;
        - lignes de pause déjeuner exclues ;
        - poste de nuit : une fin à 24 h ou plus (convention Odoo) ou avant le
          début tombe le lendemain ;
        - planning à horaires flexibles : pas de créneaux fixes, donc rien
          (jamais d'absence, de retard ni de départ déduits automatiquement) ;
        - horaire qui remplace celui du planning à certaines dates (Ramadan,
          module hr_dz_ramadan) : voir _special_intervals. Un jour de repos
          reste un jour de repos.
        """
        usual = self._usual_intervals(calendar, day)
        if not usual:
            return []
        return self._special_intervals(employee, calendar, day, usual) or usual

    @api.model
    def _special_intervals(self, employee, calendar, day, usual):
        """Point d'extension : créneaux qui remplacent ce jour-là ceux du planning
        (`usual`), ou None. Tout ce qui juge une journée en découle."""
        return None

    @api.model
    def _special_flexible_hours(self, employee, calendar, day):
        """Point d'extension : durée attendue ce jour-là d'un planning flexible, si
        elle n'est pas celle du planning ; sinon None."""
        return None

    @api.model
    def _usual_intervals(self, calendar, day):
        """Créneaux du planning lui-même, en heure locale (naïve)."""
        if not calendar or getattr(calendar, 'flexible_hours', False):
            return []
        lines = self._day_lines(calendar, day)
        # Poste de nuit saisi comme Odoo l'impose (22-24 le jour J, 0-6 le jour
        # J+1) : la ligne 0-6 du jour J appartient à la nuit de la veille, elle
        # n'est pas un créneau du jour J (sinon : « prévu 00:00-24:00 », retard
        # de 6 h et départ anticipé de 10 h sur chaque nuit — T32).
        lines -= self._night_tail(calendar, day)
        if not lines:
            return []

        midnight = datetime.combine(day, time.min)

        def interval(h_from, h_to):
            start = midnight + timedelta(hours=h_from)
            stop = midnight + timedelta(hours=h_to)
            if stop <= start:
                stop += timedelta(days=1)
            return start, stop

        intervals = sorted(interval(line.hour_from, line.hour_to) for line in lines)
        # … et la nuit commencée le jour J se prolonge sur la ligne 0-x du lendemain.
        next_midnight = midnight + timedelta(days=1)
        tail = self._night_tail(calendar, day + timedelta(days=1))
        if tail:
            first = tail.filtered(lambda a: a.hour_from == 0)
            if first:
                intervals = [(start, next_midnight + timedelta(hours=max(first.mapped('hour_to'))))
                             if stop == next_midnight else (start, stop)
                             for start, stop in intervals]
            # Après la pause de la nuit : toujours la nuit du jour J.
            intervals += [(next_midnight + timedelta(hours=line.hour_from),
                           next_midnight + timedelta(hours=line.hour_to)) for line in tail - first]
        return intervals

    @api.model
    def _day_lines(self, calendar, day, lunch=False):
        """Lignes de travail (hors pause déjeuner, sauf demande) du planning pour ce
        jour, semaine paire/impaire comprise. Les titres « Première semaine » et « Deuxième
        semaine » sont aussi des lignes, de 0 h à 0 h le lundi : ce ne sont pas des horaires."""
        lines = calendar.attendance_ids.filtered(
            lambda a: a.dayofweek == str(day.weekday()) and not a.display_type
            and (lunch or a.day_period != 'lunch'))
        if calendar.two_weeks_calendar:
            week_type = str(self.env['resource.calendar.attendance'].get_week_type(day))
            lines = lines.filtered(lambda a: a.week_type == week_type)
        return lines

    @api.model
    def _night_tail(self, calendar, day, lunch=False):
        """Lignes de ce jour qui finissent une nuit commencée la veille : celle qui part de
        l'heure où finit la ligne de la veille (24 = 0 h, 26 = 2 h), et ce qui suit une pause
        (0-2, pause 2-3, puis 3-6). `lunch` : ses pauses."""
        tail = self.env['resource.calendar.attendance']
        eve = self._day_lines(calendar, day - timedelta(days=1), lunch=True).sorted('hour_to')[-1:]
        if not eve or eve.hour_to < 24:
            return tail
        reach, paused = eve.hour_to - 24, eve.hour_to == 24 or eve.day_period == 'lunch'
        for line in self._day_lines(calendar, day, lunch=True).sorted('hour_from'):
            is_pause = line.day_period == 'lunch'
            if line.hour_from != reach or not (paused or is_pause):
                break
            tail, reach, paused = tail | line, line.hour_to, is_pause
        return tail.filtered(lambda line: (line.day_period == 'lunch') == lunch)

    @api.model
    def _planned_pause(self, employee, calendar, day):
        """Durée de pause prévue ce jour-là (heures). Celle d'une nuit lui appartient,
        même après minuit. Aucune un jour où un créneau continu remplace le planning."""
        if not calendar or self._special_hours(employee, calendar, day) is not None:
            return 0.0
        return self._hours_of(self._pause_intervals(calendar, day))

    @api.model
    def _pause_intervals(self, calendar, day):
        """Pauses du poste qui commence ce jour-là, en heure locale (naïve)."""
        pauses = self._day_lines(calendar, day, lunch=True).filtered(lambda line: line.day_period == 'lunch')
        midnight, following = (datetime.combine(day + timedelta(days=n), time.min) for n in (0, 1))
        return sorted(
            (start + timedelta(hours=line.hour_from), start + timedelta(hours=line.hour_to))
            for start, lines in ((midnight, pauses - self._night_tail(calendar, day, lunch=True)),
                                 (following, self._night_tail(calendar, day + timedelta(days=1), lunch=True)))
            for line in lines)

    # ── Journée de travail ───────────────────────────────────────────────────

    @api.model
    def _planned_on(self, employee, day):
        """Créneaux prévus ce jour-là, dans l'horaire en vigueur ce jour-là."""
        return self._planned_intervals(employee, self._calendar(employee, employee._get_version(day)), day)

    @api.model
    def _shift_on(self, employee, day):
        """Créneaux prévus ; un jour de repos, ceux du dernier jour travaillé du même
        planning : appelé ce jour-là, l'employé vient à ses heures habituelles."""
        calendar = self._calendar(employee, employee._get_version(day))
        intervals = self._planned_intervals(employee, calendar, day)
        if intervals or not calendar or calendar.flexible_hours or not calendar.attendance_ids:
            return intervals
        for back in (timedelta(days=n) for n in range(1, 14)):
            usual = self._planned_intervals(employee, calendar, day - back)
            if usual:
                return [(start + back, stop + back) for start, stop in usual]
        return []

    @api.model
    def _night_bounds(self, employee, day):
        """(début, depuis, milieu, retour, limite) de la nuit qui commence ce jour-là, en
        heure locale ; None si le poste finit trop tôt pour qu'on en sorte après minuit. Fini
        à minuit pile (16 h - 24 h) ou peu avant (14 h - 22 h), la sortie peut se pointer
        après minuit : c'est encore cette journée-là.

        La nuit a eu lieu si l'employé a pointé entre « depuis » et « milieu ». Une sortie
        est encore la sienne jusqu'à la limite : 3 h après sa fin, au plus tard 1 h avant
        le poste suivant (passage nuit → jour sans repos). Une arrivée, jusqu'à « retour » :
        sorti à 6 h et revenu à 8 h, c'est une autre journée ; revenu avant minuit, jamais."""
        midnight = datetime.combine(day + timedelta(days=1), time.min)
        intervals = self._shift_on(employee, day)
        stop = max((stop for _start, stop in intervals), default=None)
        if stop is None or stop + NIGHT_MARGIN <= midnight:
            return None
        # Le poste du soir, pauses comprises ; pas la matinée d'un horaire coupé.
        start = max(start for start, _stop in intervals if start < midnight)
        for before, until in reversed(intervals):
            if before < start and start - until <= NIGHT_MARGIN:
                start = before
        limit, back = stop + NIGHT_MARGIN, max(stop + NIGHT_RETURN, midnight)
        following = self._planned_on(employee, day + timedelta(days=1))
        if following:
            limit = min(limit, following[0][0] - timedelta(hours=1))
        since = start - (NIGHT_EARLY if self._planned_on(employee, day) else NIGHT_EARLY_REST)
        limit = max(limit, midnight)
        return start, since, start + (stop - start) / 2, min(back, limit), limit

    @api.model
    def _early_bounds(self, employee, day):
        """(depuis, début) pour un poste qui commence vers minuit (0 h - 8 h), en heure
        locale ; None pour tout autre poste.

        On arrive à 23 h 48 : à partir de « début », la veille au soir, une arrivée est
        celle de `day`. Sauf si l'employé a pointé entre « depuis » et « début » : son
        après-midi de la veille est en cours (rotation non saisie), rien n'est avancé."""
        midnight = datetime.combine(day, time.min)
        intervals = self._shift_on(employee, day)
        if not intervals or intervals[0][0] > midnight + timedelta(hours=1):
            return None
        early = intervals[0][0] - MIDNIGHT_EARLY
        since = early - timedelta(hours=6)
        eve = self._shift_on(employee, day - timedelta(days=1))
        if eve:
            stop = max(stop for _start, stop in eve)
            # Il a pu rester 4 h de plus la veille : ce pointage-là n'est pas une arrivée.
            early, since = max(early, stop), max(since, stop + timedelta(hours=5))
        return (min(since, early), early) if early < midnight else None

    @api.model
    def _work_day(self, employee, check_in, day):
        """Journée de travail d'une arrivée : `day`, son jour local, sauf autour de minuit.

        - La veille, si elle reprend ou commence en retard une nuit de la veille. Si
          aucune nuit n'a eu lieu (rotation non saisie, remplacement), une équipe sur
          l'horaire de nuit qui travaille le matin garde sa matinée.
        - Le lendemain, si elle précède de peu un poste qui commence à minuit."""
        tz, Attendance = self._tz(employee), self.env['hr.attendance'].sudo()
        night = self._night_bounds(employee, day - timedelta(days=1))
        if night:
            since, middle, back = (self._to_utc(moment, tz) for moment in night[1:4])
            if check_in < middle or check_in < back and Attendance.search_count([
                    ('employee_id', '=', employee.id), ('check_in', '>=', since),
                    ('check_in', '<', middle)], limit=1):
                return day - timedelta(days=1)
        early = self._early_bounds(employee, day + timedelta(days=1))
        if early:
            since, start = (self._to_utc(moment, tz) for moment in early)
            if check_in >= start and not Attendance.search_count([
                    ('employee_id', '=', employee.id), '|',
                    '&', ('check_in', '>=', since), ('check_in', '<', start),
                    '&', ('check_out', '>=', since), ('check_out', '<', start)], limit=1):
                return day + timedelta(days=1)
        return day

    @api.model
    def _unplanned_night(self, employee, day, check_in, check_out):
        """Cette présence du jour `day` déborde-t-elle sur un autre jour sans que l'horaire
        touche ce minuit-là ? Rester 3 h de plus après un poste du soir n'en est pas une."""
        tz = self._tz(employee)
        midnight, following = (datetime.combine(day + timedelta(days=n), time.min) for n in (0, 1))
        before = self._local_date(check_in, tz) < day
        if not before and self._local_date(check_out - timedelta(seconds=1), tz) <= day:
            return False
        intervals = self._planned_on(employee, day)
        if before:
            return not intervals or intervals[0][0] > midnight + timedelta(hours=1)
        if not intervals:
            return True
        stop = max(stop for _start, stop in intervals)
        return stop < following and self._to_utc(stop + NIGHT_MARGIN, tz) < check_out

    @api.model
    def _leaves_utc_day(self, calendar, day, tz):
        """Le poste de ce jour sort-il de la journée en heure universelle, celle qu'Odoo
        lit ? Vrai s'il passe minuit, et pour 0 h - 8 h à Alger (23 h - 7 h)."""
        return any(self._to_utc(start, tz).date() != day or self._to_utc(stop - timedelta(seconds=1), tz).date() != day
                   for start, stop in self._usual_intervals(calendar, day))

    @api.model
    def _expected_hours(self, employee, calendar, day):
        """Heures attendues ce jour-là, pour les horaires qu'Odoo lit mal ; None pour un
        horaire de jour ordinaire.

        - Poste de nuit : la nuit appartient tout entière au jour où elle commence. Odoo
          la coupe à minuit : il attendait 3 h de la première nuit de la semaine, et les
          5 autres passaient en heures sup.
        - Poste de 0 h : Odoo en compte la première heure la veille (0 h à Alger = 23 h en
          heure universelle) ; il attendait 7 h au lieu de 8.
        - Horaire flexible : la durée du jour. Odoo lit la journée en heure universelle,
          donc sur deux jours d'Alger, et attendait le double.

        Rien n'est attendu un férié ni un congé d'une journée."""
        if not calendar:
            return None
        tz = self._tz(employee)
        day_start, day_stop = self._utc_bounds(day, day, tz)
        if calendar.flexible_hours:
            special = self._special_hours(employee, calendar, day)
            hours, spans = calendar.hours_per_day if special is None else special, [(day_start, day_stop)]
            if not hours:
                return None
        elif any(self._leaves_utc_day(calendar, day + timedelta(days=n), tz) for n in (0, -1, 1)):
            intervals = self._planned_intervals(employee, calendar, day)
            hours = self._hours_of(intervals)
            spans = [(self._to_utc(start, tz), self._to_utc(stop, tz)) for start, stop in intervals]
        else:
            return None
        if not hours or self._holiday_on(
                self._public_holidays(employee.company_id, day, day, tz), day, calendar):
            return 0.0
        whole = hours
        for leave in self._validated_leaves(employee, day_start, max(day_stop, spans[-1][1])):
            if leave.request_unit_hours:
                hours -= sum(max(0.0, (min(stop, leave.date_to) - max(start, leave.date_from)).total_seconds())
                             for start, stop in spans) / 3600.0
            elif self._leave_days(leave, tz, day, day):
                hours -= whole / 2 if leave.request_unit_half else whole
        return max(hours, 0.0)

    @staticmethod
    def _hours_of(intervals):
        return sum((stop - start).total_seconds() / 3600.0 for start, stop in intervals)

    @api.model
    def _planned_hours(self, employee, calendar, day):
        """Heures prévues ce jour-là (0 = jour non travaillé)."""
        return self._hours_of(self._planned_intervals(employee, calendar, day))

    @api.model
    def _usual_hours(self, calendar, day):
        """Durée d'une journée normale au planning : ce que VAUT ce jour (une journée
        de retenue ou de récupération), même quand son horaire est réduit."""
        if not calendar:
            return 0.0
        if calendar.flexible_hours:
            return calendar.hours_per_day
        return self._hours_of(self._usual_intervals(calendar, day))

    @api.model
    def _special_hours(self, employee, calendar, day):
        """Heures attendues si l'horaire du planning est remplacé ce jour-là, sinon
        None. Pour le code qui, comme Odoo, lit le planning sans passer par les
        créneaux prévus : pause déjeuner, heures sup., génération des prestations."""
        if not calendar:
            return None
        if calendar.flexible_hours:
            return self._special_flexible_hours(employee, calendar, day)
        usual = self._usual_intervals(calendar, day)
        planned = self._planned_intervals(employee, calendar, day)
        return None if planned == usual else self._hours_of(planned)

    # ── Jours fériés et congés ───────────────────────────────────────────────

    @api.model
    def _public_holidays(self, company, date_from, date_to, tz):
        """{jour local: fériés de la société}. SEULE lecture des jours fériés : les
        prestations, les heures sup. et les rapports ne peuvent pas se contredire.

        Odoo garde un férié en heure universelle (l'Aïd du 20 commence le 19 à 23 h) :
        il est ramené ici aux jours d'Alger. Enregistré dans un autre fuseau, il déborde
        d'une heure sur le jour d'à côté, qui reste un jour normal (HOLIDAY_OVERFLOW).
        Sans type de prestation, c'est un jour férié ordinaire (_holiday_type) ; une
        période « temps de travail » n'en est un que si un type a été choisi."""
        start, stop = self._utc_bounds(date_from, date_to, tz)
        by_day = defaultdict(lambda: self.env['resource.calendar.leaves'].sudo())
        for leave in self.env['resource.calendar.leaves'].sudo().search([
            ('resource_id', '=', False),
            ('date_from', '<', stop), ('date_to', '>', start),
            ('company_id', 'in', (False, company.id)),
            '|', ('work_entry_type_id', '!=', False), ('time_type', '=', 'leave'),
        ]):
            for day in self._local_days(leave.date_from, leave.date_to, tz, date_from, date_to):
                day_start, day_stop = self._utc_bounds(day, day, tz)
                if min(leave.date_to, day_stop) - max(leave.date_from, day_start) > HOLIDAY_OVERFLOW:
                    by_day[day] |= leave
        return by_day

    @api.model
    def _holiday_on(self, holidays, day, calendar):
        """Le férié de ce jour pour ce planning (certains ne valent que pour un autre)."""
        return holidays.get(day, self.env['resource.calendar.leaves']).filtered(
            lambda h: not h.calendar_id or not calendar or h.calendar_id == calendar)[:1]

    @api.model
    def _holiday_type(self, holiday=None):
        """Type de prestation d'un férié : le sien, sinon « Jour férié »."""
        return (holiday and holiday.work_entry_type_id) or self.env.ref(
            'hr_dz_work_entry.work_entry_type_public_holiday', raise_if_not_found=False
        ) or self.env['hr.work.entry.type'].search([('code', '=', 'FERIE')], limit=1)

    @api.model
    def _validated_leaves(self, employee, start, stop):
        """Congés validés de l'employé qui touchent ces bornes UTC."""
        return self.env['hr.leave'].sudo().search([
            ('employee_id', '=', employee.id), ('state', '=', 'validate'),
            ('date_from', '<', stop), ('date_to', '>', start)])

    # ── Types de prestation ──────────────────────────────────────────────────

    @api.model
    def _types(self):
        Type = self.env['hr.work.entry.type']
        active = Type.search([('active', '=', True)])
        work = active.filtered('is_standard_work')[:1] or self.env.ref(
            'hr_work_entry.work_entry_type_attendance', raise_if_not_found=False)
        return {
            'work': work or Type,
            'absent': Type.search([('code', '=', 'ABSENT')], limit=1),
            'leave_fallback': Type.search([('code', '=', 'CA')], limit=1),
            'banked': Type.search([('dz_recovery_role', '=', 'banked')], limit=1),
            'overtime': {},   # taux → type, rempli à la demande (_overtime_type)
            'premium': {},    # taux → type « majoration seule » (_premium_type)
        }

    @api.model
    def _overtime_type(self, types, rate):
        """Type de prestation des heures sup. payées à `rate` (1,5 = 150 %).

        Les taux viennent des règles d'heures supplémentaires d'Odoo
        (Présences → Configuration → Règles) ; chaque taux a son type, créé au
        besoin, que la paie lit pour majorer les heures.
        """
        key = round(rate, 4)
        if key not in types['overtime']:
            Type = self.env['hr.work.entry.type']
            wtype = Type.search([('overtime_rate', '>=', key - 0.0001),
                                 ('overtime_rate', '<=', key + 0.0001),
                                 ('dz_recovery_role', '=', False)],
                                order='sequence, id', limit=1)
            if not wtype:
                pct = round((key - 1) * 100)
                wtype = Type.create({
                    'name': _('Heures sup. %s %%') % pct,
                    'code': 'OT%s' % pct,
                    'overtime_rate': key,
                    'is_leave': False,
                })
            types['overtime'][key] = wtype
        return types['overtime'][key]

    @api.model
    def _premium_type(self, types, rate):
        """Type des heures sup. dont SEULE la majoration est payée (le temps
        est rendu en repos) : la paie paie (taux − 1) × heures."""
        key = round(rate, 4)
        if key not in types['premium']:
            Type = self.env['hr.work.entry.type']
            wtype = Type.search([('overtime_rate', '>=', key - 0.0001),
                                 ('overtime_rate', '<=', key + 0.0001),
                                 ('dz_recovery_role', '=', 'premium')],
                                order='sequence, id', limit=1)
            if not wtype:
                pct = round((key - 1) * 100)
                wtype = Type.create({
                    'name': _('Majoration %s %% (temps récupéré)') % pct,
                    'code': 'MAJ%s' % pct,
                    'overtime_rate': key,
                    'dz_recovery_role': 'premium',
                    'is_leave': False,
                })
            types['premium'][key] = wtype
        return types['premium'][key]

    # ── Point d'entrée ───────────────────────────────────────────────────────

    @api.model
    def _attendance_employees(self, employees):
        """Employés gérés par le moteur : au moins une version en source Présences."""
        return employees.sudo().filtered(
            lambda e: any(v.work_entry_source == 'attendance' for v in e.version_ids))

    @api.model
    def sync(self, employees, date_from, date_to):
        """Rapproche les prestations automatiques de la réalité sur la période.

        Retourne les prestations du moteur présentes sur la période après calcul.
        """
        engine = self.sudo().with_context(**{ENGINE_CTX: True, 'tracking_disable': True})
        types = engine._types()
        result = self.env['hr.work.entry']
        for employee in engine._attendance_employees(employees):
            result |= engine._sync_employee(employee, date_from, date_to, types)
        return result

    # ── Calcul pour un employé ───────────────────────────────────────────────

    def day_facts(self, employee, date_from, date_to):
        """Ce qui était prévu et ce qui s'est passé, jour par jour.

        SEULE collecte des faits d'une journée dans biodoo : le calcul des
        prestations et les rapports d'absence / de présence la partagent, donc
        ils ne peuvent pas se contredire.

        Retourne une liste de dicts (un par jour) : day, version, in_contract,
        from_attendance, planned (heures), intervals (créneaux locaux), flexible (horaire
        sans créneaux), attendances, overtime ({taux: heures approuvées}), overtime_lines
        (lignes approuvées), beyond (heures au-delà de l'horaire, approuvées ou non),
        holiday, leave, started (heure de début passée), finished, absence_due, status (voir
        _day_status).
        """
        employee = employee.sudo()
        tz = self._tz(employee)
        now = datetime.now(tz).replace(tzinfo=None)
        today = now.date()
        utc_from, utc_to = self._utc_bounds(date_from, date_to, tz)
        policy = employee._dz_attendance_policy()
        last_absence_day = today - timedelta(days=max(1, policy.absence_after_days or 1))

        att_by_day = defaultdict(lambda: self.env['hr.attendance'])
        for att in self.env['hr.attendance'].search([
            ('employee_id', '=', employee.id),
            ('date', '>=', date_from),
            ('date', '<=', date_to),
        ], order='check_in'):
            att_by_day[att.date] |= att

        # Heures supplémentaires (règles et validation d'Odoo). Approuvées : par jour et
        # par taux de majoration. Refusées ou à approuver : seulement « beyond ».
        overtime = defaultdict(lambda: defaultdict(float))
        overtime_lines = defaultdict(lambda: self.env['hr.attendance.overtime.line'])
        beyond = defaultdict(float)
        for line in self.env['hr.attendance.overtime.line'].search([
            ('employee_id', '=', employee.id),
            ('date', '>=', date_from),
            ('date', '<=', date_to),
        ], order='date, id'):
            if line.amount_rate > 1.0:
                granted = line.manual_duration if line.status == 'approved' else 0.0
                beyond[line.date] += max(line.duration, granted)
            if line.amount_rate > 1.0 and line.status == 'approved':
                overtime[line.date][round(line.amount_rate, 4)] += line.manual_duration
                overtime_lines[line.date] |= line

        holidays = self._public_holidays(employee.company_id, date_from, date_to, tz)

        # Congés validés de l'employé.
        leaves = {}
        for leave in self._validated_leaves(employee, utc_from, utc_to):
            for day in self._leave_days(leave, tz, date_from, date_to):
                leaves.setdefault(day, leave)

        facts = []
        day = date_from
        while day <= date_to:
            version = employee._get_version(day)
            calendar = self._calendar(employee, version)
            intervals = self._planned_intervals(employee, calendar, day)
            fact = {
                'day': day,
                'version': version,
                'in_contract': bool(version.contract_date_start) and self._in_contract(version, day),
                # Prestations calculées depuis les pointages (sinon : Odoo,
                # d'après l'horaire, pour le personnel dispensé de pointage).
                'from_attendance': version.work_entry_source == 'attendance',
                'intervals': intervals,
                'planned': self._hours_of(intervals),
                'flexible': bool(calendar and calendar.flexible_hours),
                'attendances': att_by_day.get(day, self.env['hr.attendance']),
                'overtime': dict(overtime.get(day, {})),
                'beyond': beyond.get(day, 0.0),
                'overtime_lines': overtime_lines.get(day, self.env['hr.attendance.overtime.line']),
                'holiday': self._holiday_on(holidays, day, calendar),
                'leave': leaves.get(day),
                'started': intervals[0][0] <= now if intervals else day <= today,
                'finished': day < today,
                'absence_due': day <= last_absence_day,
            }
            fact['status'] = self._day_status(fact, policy)
            facts.append(fact)
            day += timedelta(days=1)
        return facts

    @api.model
    def _missing_employees(self, employees, day):
        """Attendus ce jour-là et pas venus (ni repos, ni férié, ni congé). Le jour même, un
        employé ne manque qu'une fois son équipe commencée : à 9 h, celle de 14 h n'est pas absente."""
        missing = employees.browse()
        for employee in employees:
            fact = self.day_facts(employee, day, day)[0]
            if fact['status'] == 'absent' or (fact['status'] == 'pending' and fact['started']):
                missing |= employee
        return missing

    @api.model
    def _in_contract(self, version, day):
        """Sans date de contrat, rien ne sort le jour du contrat."""
        return not version.contract_date_start or (
            version.contract_date_start <= day
            and (not version.contract_date_end or version.contract_date_end >= day))

    @api.model
    def _day_status(self, fact, policy):
        """Classement d'une journée, commun aux prestations et aux rapports.

        off            jour non travaillé, ou hors contrat
        holiday        férié (travaillé ou non)
        leave          congé validé, sans pointage
        present        pointé
        missing_punch  pointé mais une entrée sans sortie (journée terminée) :
                       jamais une absence, les RH décident
        absent         jour ouvré sans pointage, délai de constat écoulé
        pending        jour ouvré sans pointage, pas encore constatable
        """
        if not fact['in_contract']:
            return 'off'
        planned, atts = fact['planned'], fact['attendances']
        if fact['holiday'] and (planned > 0 or atts):
            return 'holiday'
        if fact['leave'] and planned > 0 and not atts:
            return 'leave'
        if atts:
            complete = atts.filtered('check_out')
            if fact['finished'] and len(complete) < len(atts):
                return 'missing_punch'
            return 'present'
        if planned <= 0:
            return 'off'
        return 'absent' if fact['absence_due'] else 'pending'

    def _sync_employee(self, employee, date_from, date_to, types):
        WorkEntry = self.env['hr.work.entry'].with_context(active_test=False)
        tz = self._tz(employee)
        today = datetime.now(tz).date()
        policy = employee._dz_attendance_policy()
        cap_state = self._overtime_cap_state(employee, policy, date_from)
        if cap_state is not None:
            # Un plafond mensuel lie les jours du mois entre eux : changer un
            # jour peut déplacer le plafond pour tous les jours suivants.
            month_end = (date_to.replace(day=1) + timedelta(days=32)).replace(day=1) - timedelta(days=1)
            date_to = max(date_to, min(month_end, today))

        existing_by_day = defaultdict(lambda: WorkEntry.browse())
        for entry in WorkEntry.search([
            ('employee_id', '=', employee.id),
            ('date', '>=', date_from),
            ('date', '<=', date_to),
        ]):
            existing_by_day[entry.date] |= entry

        kept = WorkEntry.browse()
        recovery_days = {}
        facts = self.day_facts(employee, date_from, date_to)
        used_days = self.env['hr.dz.recovery']._used_days(employee, date_from, date_to)
        for fact in facts:
            day = fact['day']
            fact['recovery_used'] = day in used_days
            fact['overtime_split'] = self._overtime_split(fact, policy, cap_state)
            day_entries = existing_by_day[day]
            owned_by_hr = day_entries.filtered(
                lambda e: e.state == 'validated' or e.dz_origin == 'manual')
            # Origine vide = prestation antérieure à ce moteur (ancien assistant,
            # qui les écrasait déjà) : traitée comme automatique.
            auto = day_entries.filtered(
                lambda e: e.dz_origin in ('auto', False) and e.state != 'validated')
            if owned_by_hr:
                kept |= auto
            elif not (fact['in_contract'] and fact['from_attendance']):
                # Hors contrat ou employé passé en source Horaire : plus rien
                # d'automatique ce jour-là.
                auto.unlink()
            else:
                desired = self._desired_entries(employee, fact, types, policy)
                kept |= self._reconcile(employee, fact['version'], day, auto, desired)
                recovery_days[day] = self._recovery_of_day(employee, fact, policy)

        self.env['hr.dz.recovery']._sync_days(employee, policy, recovery_days)
        self._after_employee_sync(employee, date_from, date_to, today, facts)
        return kept

    # ── Heures sup. : payées, majoration seule ou rendues en repos ───────────

    @api.model
    def _day_kind(self, fact):
        """Nature d'une journée pour les récupérations."""
        if fact['holiday']:
            return 'holiday'
        # Horaire flexible : pas de créneaux, mais ce n'est pas un jour de repos.
        return 'rest_day' if fact['planned'] <= 0 and not fact['flexible'] else 'weekday'

    def _overtime_cap_state(self, employee, policy, date_from):
        """Compteur du plafond mensuel d'heures sup. payées (None sans plafond),
        amorcé avec les heures des jours du mois qui précèdent `date_from`."""
        if not (policy.recovery_enabled and policy.recovery_overtime_mode != 'paid'
                and policy.recovery_overtime_cap > 0):
            return None
        state = {'month': (date_from.year, date_from.month), 'used': 0.0}
        month_start = date_from.replace(day=1)
        if month_start < date_from:
            for fact in self.day_facts(employee, month_start, date_from - timedelta(days=1)):
                self._overtime_split(fact, policy, state)
        return state

    def _overtime_split(self, fact, policy, cap_state=None):
        """Heures sup. approuvées du jour → [(taux, heures, traitement)].

        Traitement : 'paid' (heures sup. payées), 'mixed' (majoration payée,
        temps rendu en repos) ou 'recovered' (tout rendu en repos). SEUL
        endroit qui en décide : une heure ne peut être ni payée deux fois ni
        à la fois payée et rendue. Ordre : choix des RH sur la ligne, puis
        minimum d'un jour de repos, puis plafond mensuel des jours ouvrés, puis
        politique.
        """
        kind = self._day_kind(fact)
        # Tout le travail du jour compte pour le minimum, sauf ce que les RH paient.
        # Un repos déjà pris ou réglé a servi : ses heures ne redeviennent pas payées
        # parce qu'un réglage a changé depuis.
        too_short = not fact.get('recovery_used') and policy._recovery_below_minimum(kind, sum(
            line.manual_duration for line in fact['overtime_lines'] if line.dz_compensation != 'paid'))
        split = []
        for line in fact['overtime_lines']:
            rate, hours = round(line.amount_rate, 4), line.manual_duration
            if hours <= 0:
                continue
            if policy.recovery_enabled and line.dz_compensation:
                split.append((rate, hours, line.dz_compensation))
                continue
            treatment = 'paid' if too_short else policy._recovery_mode(kind)
            if kind == 'weekday' and cap_state is not None:
                month = (fact['day'].year, fact['day'].month)
                if cap_state['month'] != month:
                    cap_state.update(month=month, used=0.0)
                paid = max(0.0, min(hours, policy.recovery_overtime_cap - cap_state['used']))
                cap_state['used'] += hours
                if paid > 0:
                    split.append((rate, paid, 'paid'))
                hours -= paid
                if hours <= 0:
                    continue
            split.append((rate, hours, treatment))
        return split

    def _recovery_of_day(self, employee, fact, policy):
        """Droit à récupération ouvert par la journée (heures 0 = aucun)."""
        banked = [item for item in fact.get('overtime_split', []) if item[2] != 'paid']
        kind = self._day_kind(fact)
        return {
            'kind': kind,
            'banked': banked,
            'worked': sum(hours for _r, hours, _t in banked),
            'hours': policy._recovery_credit(employee, fact['day'], kind, banked) if banked else 0.0,
            'version': fact['version'],
        }

    def _desired_entries(self, employee, fact, types, policy):
        """Prestations attendues pour une journée : [(type, durée, libellé)]."""
        status, planned = fact['status'], fact['planned']
        label_day = fact['day'].strftime('%d/%m/%Y')
        desired = []

        complete = fact['attendances'].filtered('check_out')
        overtime = fact['overtime']
        # Le travail normal est celui de l'horaire : une heure sup. refusée ou pas encore
        # approuvée n'en est pas (D42). Quand il ne resterait rien (jour de repos ou
        # férié travaillé, puis refusé), la présence garde ses heures : le jour compte
        # toujours pour le panier et le transport.
        worked = sum(complete.mapped('worked_hours'))
        normal = worked - fact['beyond']
        if normal < 0.01:
            normal = worked - sum(overtime.values())
        if status == 'missing_punch' and (
                policy.missing_punch_rule == 'planned'
                or (policy.missing_punch_rule == 'hr'
                    and not self._missing_punch_decided_by_hr(employee, policy))):
            # Sortie oubliée : l'employé est présumé avoir fait sa journée
            # (« à trancher par les RH » sans file de décision : idem).
            normal = max(normal, planned)
        if normal > 0 and types['work']:
            desired.append((types['work'], normal, _('Présence %s') % label_day))
        split = fact.get('overtime_split')
        if split is None:
            split = [(rate, hours, 'paid') for rate, hours in overtime.items()]
        by_type = defaultdict(float)
        for rate, hours, treatment in split:
            if treatment == 'mixed':
                wtype = self._premium_type(types, rate)
            elif treatment == 'recovered' and types['banked']:
                wtype = types['banked']
            else:
                wtype = self._overtime_type(types, rate)
            by_type[wtype] += hours
        for wtype, hours in by_type.items():
            if hours > 0:
                label = (_('Heures mises en récupération %s') % label_day
                         if wtype.dz_recovery_role == 'banked'
                         else _('Heures sup. %s') % label_day)
                desired.append((wtype, hours, label))

        if status == 'holiday':
            holiday = fact['holiday']
            desired.append((self._holiday_type(holiday), planned, '%s %s' % (holiday.name, label_day)))
        elif status == 'leave':
            leave = fact['leave']
            wtype = leave.holiday_status_id.work_entry_type_id or types['leave_fallback']
            if wtype:
                desired.append((wtype, planned, '%s %s' % (leave.holiday_status_id.name, label_day)))
            else:
                _logger.warning("Prestations — congé « %s » de %s sans type de prestation, ignoré",
                                leave.holiday_status_id.name, employee.name)
        elif (status == 'absent' and types['absent']
              and not self._absence_decided_by_hr(employee, policy)):
            desired.append((types['absent'], planned, _('Absence %s') % label_day))
        return desired

    def _absence_decided_by_hr(self, employee, policy):
        """Point d'extension : vrai si une absence attend la décision des RH au
        lieu de devenir directement une prestation ABSENT (mode manuel, géré
        par hr_dz_attendance_anomaly)."""
        return False

    def _missing_punch_decided_by_hr(self, employee, policy):
        """Point d'extension : vrai si les heures d'une sortie oubliée
        attendent la décision des RH (géré par hr_dz_attendance_anomaly)."""
        return False

    def _reconcile(self, employee, version, day, auto, desired):
        """Aligne les prestations automatiques du jour sur la liste attendue."""
        WorkEntry = self.env['hr.work.entry']
        by_type = defaultdict(lambda: WorkEntry.browse())
        for entry in auto:
            by_type[entry.work_entry_type_id.id] |= entry

        kept = WorkEntry.browse()
        for wtype, duration, name in desired:
            # Odoo refuse une prestation de 0 h (férié travaillé un jour de repos) ou de plus de
            # 24 h (sortie oubliée) : toute la journée était abandonnée, heures sup. comprises.
            duration = min(duration, 24.0)
            if float_compare(duration, 0.0, precision_digits=3) <= 0:
                continue
            current = by_type.pop(wtype.id, WorkEntry.browse())
            entry, duplicates = current[:1], current[1:]
            duplicates.unlink()
            if entry:
                vals = {}
                if abs((entry.duration or 0.0) - duration) > 1e-6:
                    vals['duration'] = duration
                if not entry.active:
                    vals['active'] = True
                if entry.version_id != version:
                    vals['version_id'] = version.id
                if vals:
                    entry.write(vals)
            else:
                entry = WorkEntry.create({
                    'name': name,
                    'date': day,
                    'duration': duration,
                    'work_entry_type_id': wtype.id,
                    'employee_id': employee.id,
                    'version_id': version.id,
                    'company_id': employee.company_id.id,
                    'dz_origin': 'auto',
                })
            kept |= entry

        # Ce qui n'est plus attendu (ex. absence remplacée par la présence réelle).
        for leftovers in by_type.values():
            leftovers.unlink()
        return kept

    def _after_employee_sync(self, employee, date_from, date_to, today, facts):
        """Point d'extension : appelé après le calcul d'un employé, avec les
        faits des journées (les décisions RH y appliquent la politique)."""
        return

    # ── L'horaire a changé après coup ────────────────────────────────────────

    @api.model
    def schedule_changed(self, employee, date_from, date_to):
        """L'horaire prévu de ces jours n'est plus le même (période de Ramadan créée,
        modifiée, supprimée) : ce qui en découlait est refait, dans l'ordre —
        jour des présences, heures travaillées, heures sup., prestations du personnel
        dispensé de pointage, puis rapprochement prévu / réel.

        Ce que les RH ont décidé, saisi ou validé reste en place.
        """
        engine, employee = self.sudo(), employee.sudo()
        tz = engine._tz(employee)
        Attendance = engine.env['hr.attendance']
        Attendance.search([
            ('employee_id', '=', employee.id), ('date', '>=', date_from - timedelta(days=1)),
            ('date', '<=', date_to + timedelta(days=1))])._dz_redate()
        attendances = Attendance.search([
            ('employee_id', '=', employee.id), ('date', '>=', date_from), ('date', '<=', date_to),
        ], order='check_in')
        engine._replay_attendances(employee, attendances, date_from, date_to)
        engine._replay_calendar_entries(employee, date_from, date_to)
        last = min(date_to, datetime.now(tz).date())
        if date_from <= last:
            engine.sync(employee, date_from, last)
        engine._after_schedule_changed(employee, date_from, date_to)

    def _replay_attendances(self, employee, attendances, date_from, date_to):
        """Point d'extension : tout ce qu'un pointage retient de l'horaire du jour."""
        closed = attendances.with_context(dz_skip_work_entry_sync=True).filtered('check_out')
        if closed:
            self.env.add_to_compute(closed._fields['worked_hours'], closed)
            closed.flush_recordset(['worked_hours'])
            closed._update_overtime()

    def _replay_calendar_entries(self, employee, date_from, date_to):
        """Personnel dispensé de pointage : Odoo a déjà créé ses prestations d'après
        l'horaire. Elles sont recréées, sauf les jours où les RH ont saisi, corrigé
        ou validé quelque chose."""
        versions = employee.version_ids.filtered(lambda v: v.work_entry_source != 'attendance')
        by_day = defaultdict(lambda: self.env['hr.work.entry'])
        for entry in self.env['hr.work.entry'].with_context(active_test=False).search([
                ('version_id', 'in', versions.ids), ('date', '>=', date_from), ('date', '<=', date_to)]):
            by_day[entry.version_id, entry.date] |= entry

        def by_hr(entry):
            if entry.state == 'validated':
                return True
            if 'leave_id' in entry._fields and entry.leave_id:
                return False    # créée par la validation d'un congé, au nom du valideur
            return entry.create_uid.id != SUPERUSER_ID or entry.write_uid.id != SUPERUSER_ID

        for (version, day), entries in by_day.items():
            if not any(by_hr(entry) for entry in entries):
                entries.unlink()
                version.generate_work_entries(day, day, force=True)

    @api.model
    def _closed_periods(self, employee, date_from, date_to):
        """Point d'extension : [(début, fin)] des paies déjà validées de l'employé qui
        touchent ces jours. Sans module de paie, aucune."""
        return []

    def _after_schedule_changed(self, employee, date_from, date_to):
        """Point d'extension : la paie remet les mois concernés dans sa file."""
        return

    # ── Déclencheurs ─────────────────────────────────────────────────────────

    @api.model
    def sync_attendance_days(self, attendances):
        """Recalcule les jours touchés par des pointages créés / modifiés / supprimés.

        Appelé à chaque arrivée de pointages (synchronisation d'une pointeuse
        revenue en ligne comprise). Ne doit jamais faire échouer l'enregistrement
        du pointage : une erreur est journalisée, le calcul de nuit rattrapera.
        """
        days_by_employee = defaultdict(set)
        for att in attendances.sudo():
            if att.employee_id and att.check_in:
                days_by_employee[att.employee_id].add(att.date)
        self.sync_days(days_by_employee)

    @api.model
    def sync_days(self, days_by_employee):
        """{employé: {jours}} → recalcule chaque employé sur l'étendue de ses jours."""
        for employee, days in days_by_employee.items():
            if not days:
                continue
            self._sync_guarded(employee, min(days), max(days))

    @api.model
    def _cron_sync_recent(self, days_back=None):
        """Calcul de nuit : du 1er du mois précédent jusqu'à hier, tous les employés.

        Le mois précédent est inclus parce que des pointages peuvent arriver en
        retard (pointeuse restée hors ligne) avant la clôture de la paie ; les
        jours déjà validés ne sont de toute façon jamais modifiés.
        """
        today = fields.Date.context_today(self)
        start = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
        if days_back:
            start = today - timedelta(days=days_back)
        employees = self.env['hr.employee'].sudo().search([])
        for index, employee in enumerate(self._attendance_employees(employees), 1):
            self._sync_guarded(employee, start, today)
            # Par lots : un calcul de nuit sur des centaines d'employés ne tient
            # pas une seule transaction (verrous, perte totale au moindre arrêt).
            if index % 50 == 0 and not getattr(threading.current_thread(), 'testing', False):
                self.env.cr.commit()  # biodoo: commit-ok tâche planifiée par lots

    @api.model
    def _sync_guarded(self, employee, date_from, date_to):
        """Recalcule un employé dans un savepoint ; l'erreur reste visible.

        Une erreur n'arrête pas les autres employés, et elle est inscrite sur
        la fiche de l'employé (« Erreur de calcul des prestations ») et
        comptée au tableau de bord, au lieu de rester dans le journal.
        """
        emp = employee.sudo()
        try:
            with self.env.cr.savepoint():
                self.sync(employee, date_from, date_to)
        except Exception as exc:  # biodoo: except-ok erreur inscrite sur l'employé et journalisée
            _logger.exception("Prestations — recalcul impossible pour %s (%s → %s)",
                              employee.name, date_from, date_to)
            message = exc.args[0] if isinstance(exc, UserError) else (
                "Erreur technique (%s) — voir le journal du serveur." % type(exc).__name__)
            emp.write({'dz_work_entry_error': '%s → %s : %s' % (date_from, date_to, message),
                       'dz_work_entry_error_date': fields.Datetime.now()})
            return False
        if emp.dz_work_entry_error:
            emp.write({'dz_work_entry_error': False, 'dz_work_entry_error_date': False})
        return True
