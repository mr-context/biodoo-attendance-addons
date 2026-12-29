from collections import defaultdict
from datetime import date, datetime, time, timedelta

import pytz

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
from odoo.fields import Command, Domain
from odoo.tools import date_utils, float_round, format_date, format_duration
from odoo.tools.date_utils import localized
from odoo.tools.intervals import Intervals

from .hr_work_entry_engine import HOLIDAY_OVERFLOW

# Un lundi de première semaine : les jours d'un planning se lisent sur la ou les semaines qui suivent.
MONDAY = date(2024, 1, 8)
WEEK = 7 * 24


class ResourceCalendar(models.Model):
    _inherit = 'resource.calendar'

    dz_night_shift = fields.Boolean(
        string='Shift traversant minuit', compute='_compute_dz_night_shift', store=True, readonly=False,
        help="Pour les équipes de nuit : une ligne par nuit, par exemple dimanche 22:00 à lundi 06:00.")

    @api.depends('attendance_ids.hour_to')
    def _compute_dz_night_shift(self):
        """Des nuits en une ligne ne se lisent que dans cette présentation (horaire repris d'un autre)."""
        for calendar in self:
            calendar.dz_night_shift = calendar.dz_night_shift or bool(calendar._dz_night_lines())

    def _dz_night_lines(self):
        """Lignes qui passent minuit. Une fin à 24 h pile reste une ligne ordinaire d'Odoo."""
        return self.attendance_ids.filtered(lambda line: line.hour_to > 24 and not line.display_type)

    def _dz_has_nights(self):
        """Un poste de cet horaire finit-il le lendemain, saisi en une ligne (22 h - 30 h) ou en deux
        (22 h - 24 h, puis 0 h - 6 h) ? Finir à minuit pile, ou tourner de 0 h à 24 h, n'en est pas un."""
        self.ensure_one()
        if not any(line.hour_to >= 24 for line in self.attendance_ids):
            return False
        engine = self.env['hr.dz.work.entry.engine']
        for day in (MONDAY + timedelta(days=n) for n in range(14 if self.two_weeks_calendar else 7)):
            spans = engine._usual_intervals(self, day)
            if spans and spans[0][0].time() > time.min and spans[-1][1] > datetime.combine(day + timedelta(days=1), time.min):
                return True
        return False

    # ── Saisie : une ligne par nuit ──────────────────────────────────────────

    @api.onchange('dz_night_shift')
    def _onchange_dz_night_shift(self):
        """Une ligne par nuit, ou deux comme Odoo les veut. Rien n'est enregistré avant
        « Enregistrer », et l'un défait exactement l'autre."""
        active = self.dz_night_shift        # se recalcule dès qu'une ligne change
        weeks = {'0': 'attendance_ids_1st_week', '1': 'attendance_ids_2nd_week'} if self.two_weeks_calendar else {}
        # Sur deux semaines, ce sont les onglets qui portent la saisie en cours.
        lines = self.attendance_ids if not weeks else self.attendance_ids_1st_week | self.attendance_ids_2nd_week
        kept, changed, days, vals_list = lines, lines.browse(), {}, []
        for line in lines.filtered(lambda line: line._is_work_period()):
            following = lines.filtered(lambda after, line=line: after._is_work_period() and line._dz_followed_by(after))
            if active:
                after = line._dz_join(following)
                kept -= after
                changed |= line if after else after
            elif line.hour_to > 24:
                changed |= line
                days[line] = line.dz_joined and line.dz_joined['days'][0]
                vals_list.append(line._dz_split(lines))
        self.attendance_ids = kept
        if vals_list:
            self.attendance_ids = [Command.create(vals) for vals in vals_list]
        for week_type, name in weeks.items():
            self[name] = self.attendance_ids.filtered(lambda line, week_type=week_type: line.week_type == week_type)
        # La durée d'une ligne en jours dépend de la moyenne du planning : une fois tout réuni.
        changed._compute_duration_days()
        for line, before in days.items():
            if before:
                line.duration_days = before
        self.dz_night_shift = active

    def write(self, vals):
        """Sur deux semaines, l'écran envoie les mêmes lignes par onglet et toutes ensemble : les
        onglets font foi, sinon une ligne ajoutée est perdue."""
        weeks = {'attendance_ids_1st_week', 'attendance_ids_2nd_week'}
        if 'attendance_ids' in vals and weeks & vals.keys() and all(self.mapped('two_weeks_calendar')):
            vals = {name: value for name, value in vals.items() if name != 'attendance_ids'}
        result = super().write(vals)
        if weeks & vals.keys():     # une ligne créée apparaissait dans les deux onglets
            self.invalidate_recordset(weeks, flush=False)
        return result

    @api.constrains('attendance_ids')
    def _check_dz_nights(self):
        """Odoo compare les lignes d'un même jour ; une nuit peut mordre sur le lendemain."""
        for calendar in self.filtered(lambda calendar: calendar._dz_night_lines()):
            total = WEEK * (2 if calendar.two_weeks_calendar else 1)
            lines = calendar.attendance_ids.filtered(lambda line: not line.display_type).sorted(
                lambda line: line._dz_week_hour())
            for index, line in enumerate(lines):
                # Après la dernière ligne vient la première, une ou deux semaines plus tard.
                after = lines[(index + 1) % len(lines)]
                following = after._dz_week_hour() + (total if index + 1 == len(lines) else 0)
                if line._dz_week_hour() + line.hour_to - line.hour_from <= following + 0.001:
                    continue
                raise ValidationError(_(
                    "La ligne « %(line)s » (%(day)s) finit à %(stop)s le lendemain, après le début de « %(after)s » à "
                    "%(start)s.\nPour une pause pendant la nuit, coupez la nuit : dimanche 22:00 à 02:00, lundi pause "
                    "02:00 à 03:00, lundi 03:00 à 06:00.",
                    line=line.name, day=line._dz_day_name(), stop=format_duration(line.dz_hour_end),
                    after=after.name, start=format_duration(after.hour_from)))

    # ── Lecture par Odoo : congés, heures prévues, jours travaillés ──────────

    def _attendance_intervals_batch(self, start_dt, end_dt, resources=None, domain=None, tz=None, lunch=False):
        """Odoo ne sait pas lire une ligne qui finit après 24 h. Elle est ajoutée ici d'un seul
        tenant, au jour où la nuit commence."""
        self.ensure_one()
        if self.flexible_hours or not self._dz_night_lines():
            return super()._attendance_intervals_batch(start_dt, end_dt, resources, domain, tz, lunch)
        domain, across = Domain(domain or Domain.TRUE), Domain('hour_to', '>', 24)
        result = super()._attendance_intervals_batch(start_dt, end_dt, resources, domain & ~across, tz, lunch)
        nights = self.env['resource.calendar.attendance'].search(
            domain & across & Domain('calendar_id', '=', self.id) & Domain('display_type', '=', False)
            & Domain('day_period', '=' if lunch else '!=', 'lunch'))
        resources = resources or self.env['resource.resource']
        calendars = resources._get_calendar_at(start_dt, tz)
        for resource in [*resources, self.env['resource.resource']]:
            if resource and (not calendars.get(resource) or calendars[resource].flexible_hours):
                continue
            zone = tz or pytz.timezone((resource or self).tz)
            result[resource.id] = Intervals(
                [*result[resource.id], *self._dz_night_spans(nights, start_dt, end_dt, zone)], keep_distinct=True)
        return result

    def _dz_night_spans(self, nights, start_dt, end_dt, tz):
        """[(début, fin, ligne)] de ces nuits, coupées aux bornes demandées."""
        start_dt, end_dt = start_dt.astimezone(tz), end_dt.astimezone(tz)
        day = start_dt.date() - timedelta(days=1)       # une nuit commencée la veille
        while day <= end_dt.date():
            week_type = str(nights.get_week_type(day))
            for line in nights:
                if line.dayofweek == str(day.weekday()) and (not self.two_weeks_calendar or line.week_type == week_type):
                    midnight = datetime.combine(day, time.min)
                    yield (max(start_dt, tz.localize(midnight + timedelta(hours=line.hour_from))),
                           min(end_dt, tz.localize(midnight + timedelta(hours=line.hour_to))), line)
            day += timedelta(days=1)

    def _leave_intervals_batch(self, start_dt, end_dt, resources=None, domain=None, tz=None):
        """Un férié couvre des nuits entières : de la fin de celle de la veille à la fin de la
        sienne, comme dans les prestations."""
        result = super()._leave_intervals_batch(start_dt, end_dt, resources, domain, tz)
        if len(self) != 1 or not self._dz_has_nights():
            return result

        engine = self.env['hr.dz.work.entry.engine']

        def moved(moment, like):
            """Une borne vers minuit passe à la fin de la nuit en cours."""
            zone = pytz.timezone(str(like.tzinfo))
            local = pytz.utc.localize(moment).astimezone(zone).replace(tzinfo=None)
            midnight = datetime.combine((local + timedelta(hours=12)).date(), time.min)
            if abs(local - midnight) <= HOLIDAY_OVERFLOW:
                for start, stop in engine._usual_intervals(self, midnight.date() - timedelta(days=1)):
                    if start < midnight < stop:
                        local = stop
            return zone.localize(local)

        def spans(leaves):
            for start, stop, leave in leaves:
                closed = leave.filtered(lambda leave: not leave.resource_id)
                if closed:
                    stop = max(stop, min(end_dt.astimezone(stop.tzinfo), moved(max(closed.mapped('date_to')), stop)))
                    if closed == leave:
                        start = max(start, moved(min(closed.mapped('date_from')), start))
                yield start, stop, leave

        return {resource: Intervals(spans(leaves)) for resource, leaves in result.items()}

    def _dz_shift_day(self, start, line):
        """Jour du poste d'un créneau : la veille, pour ce qui finit une nuit après minuit."""
        day = start.date()
        tail = self.env['hr.dz.work.entry.engine']._night_tail(self, day)
        across = line.hour_to > 24 and line.dayofweek != str(day.weekday())
        return day - timedelta(days=1) if across or line in tail else day

    def _get_attendance_intervals_days_data(self, attendance_intervals):
        """Jours d'un congé par demi-journée ou en heures. Odoo additionne les lignes : une nuit en
        deux lignes valait 1,5 jour, et sa première moitié 0,667. Une nuit vaut un jour, partagé
        entre ce qui précède et ce qui suit la pause."""
        result = super()._get_attendance_intervals_days_data(attendance_intervals)
        if len(self) != 1 or self.flexible_hours or not self._dz_has_nights():
            return result
        engine, days = self.env['hr.dz.work.entry.engine'], 0.0
        for start, stop, lines in attendance_intervals:
            hours, moment = (stop - start).total_seconds() / 3600, start.replace(tzinfo=None)
            day = self._dz_shift_day(start, lines[:1])
            spans, following = engine._usual_intervals(self, day), day + timedelta(days=1)
            if spans and spans[-1][1] > datetime.combine(following, time.min):
                night = engine._day_lines(self, day) - engine._night_tail(self, day) | engine._night_tail(self, following)
                span = next(((begin, end) for begin, end in spans if begin <= moment < end), spans[0])
                days += (min(1.0, sum(night.mapped('duration_days'))) / len(spans)
                         * hours / ((span[1] - span[0]).total_seconds() / 3600))
            else:
                days += sum(lines.mapped('duration_days')) * hours / sum(lines.mapped('duration_hours'))
        return dict(result, days=float_round(days, precision_rounding=0.001))

    def _get_hours_for_date(self, target_date, day_period=None):
        """Début et fin du poste qui commence ce jour-là ; 30 = 6 h le lendemain. Une
        demi-journée de congé est une moitié de la nuit."""
        self.ensure_one()
        if self.flexible_hours or not target_date or not self._dz_has_nights():
            return super()._get_hours_for_date(target_date, day_period)
        engine = self.env['hr.dz.work.entry.engine']
        midnight = datetime.combine(target_date, time.min)

        def hours(day):
            return [(moment - datetime.combine(day, time.min)).total_seconds() / 3600
                    for span in engine._usual_intervals(self, day) for moment in span]

        planned = hours(target_date)
        if not planned:
            # Jour de repos : après la fin de la nuit d'avant, jusqu'à minuit.
            before = max(hours(midnight.date() - timedelta(days=1)), default=0) - 24
            return max(before, min(self._get_global_attendances().mapped('hour_from'), default=0)), 24
        start, stop = min(planned), max(planned)
        if stop <= 24:
            return super()._get_hours_for_date(target_date, day_period)
        middle = (start + stop) / 2
        return middle if day_period == 'afternoon' else start, middle if day_period == 'morning' else stop

    def _get_unusual_days(self, start_dt, end_dt, company_id=False):
        """Le matin où finit la nuit de la veille n'est pas un jour travaillé."""
        result = super()._get_unusual_days(start_dt, end_dt, company_id)
        if self and not self.flexible_hours and self._dz_has_nights():
            first = start_dt.date()
            if not self.env['hr.dz.work.entry.engine']._usual_intervals(self, first):
                result[fields.Date.to_string(first)] = True
        return result

    # ── Moyenne et textes ────────────────────────────────────────────────────

    @api.depends('two_weeks_calendar')
    def _compute_two_weeks_explanation(self):
        """La phrase d'Odoo disait « semaine even » : elle nomme ici l'onglet à lire."""
        today = fields.Date.context_today(self)
        first, last = date_utils.start_of(today, 'week'), date_utils.end_of(today, 'week')
        second = self.env['resource.calendar.attendance'].get_week_type(today)
        self.two_weeks_explanation = _(
            "Du %(first)s au %(last)s : horaires de la %(week)s semaine.",
            first=format_date(self.env, first), last=format_date(self.env, last),
            week=_("deuxième") if second else _("première"))

    @api.depends('attendance_ids.dayofweek', 'attendance_ids.week_type', 'attendance_ids.day_period')
    def _compute_hours_per_day(self):
        return super()._compute_hours_per_day()

    def _get_days_per_week(self):
        """Journées de travail commencées dans la semaine. Odoo compte les jours touchés : six
        pour cinq nuits, soit 6 h 40 par nuit de 8 h, et une nuit de repos valait 1,2 jour."""
        self.ensure_one()
        engine = self.env['hr.dz.work.entry.engine']
        if not any(line.hour_to >= 24 for line in self.attendance_ids):
            return super()._get_days_per_week()
        weeks = 2 if self.two_weeks_calendar else 1
        started = sum(bool(engine._usual_intervals(self, MONDAY + timedelta(days=n))) for n in range(7 * weeks))
        return started / weeks or super()._get_days_per_week()      # 0 h - 24 h tous les jours : rien ne commence


class ResourceMixin(models.AbstractModel):
    _inherit = 'resource.mixin'

    def _list_work_time_per_day(self, from_datetime, to_datetime, calendar=None, domain=None):
        """Congé d'une nuit coupée par minuit ou par une pause : un jour, pas deux."""
        result = super()._list_work_time_per_day(from_datetime, to_datetime, calendar, domain)
        for record in self:
            schedule = calendar or record.resource_calendar_id or record.company_id.resource_calendar_id
            if not schedule or schedule.flexible_hours or not schedule._dz_has_nights():
                continue
            hours = defaultdict(float)
            for start, stop, line in schedule._work_intervals_batch(
                    localized(from_datetime), localized(to_datetime), record.resource_id, domain,
                    compute_leaves=self.env.context.get('compute_leaves', True))[record.resource_id.id]:
                hours[schedule._dz_shift_day(start, line[:1])] += (stop - start).total_seconds() / 3600
            result[record.id] = sorted(hours.items())
        return result


class ResourceCalendarAttendance(models.Model):
    _inherit = 'resource.calendar.attendance'

    dz_hour_end = fields.Float(
        string='Heure fin', compute='_compute_dz_end', inverse='_inverse_dz_hour_end',
        help="L'heure réelle de sortie : 06:00 pour une nuit qui finit à 6 h du matin.")
    dz_day_end = fields.Char(string='Jour fin', compute='_compute_dz_end')
    dz_night_of = fields.Char(
        string='Compte pour', compute='_compute_dz_night_of',
        help="Après une pause de nuit, ces heures sont encore celles de la nuit commencée la veille.")
    # Ce que la ligne du lendemain portait avant d'être réunie à celle-ci.
    dz_joined = fields.Json(copy=False)

    @api.depends('hour_to', 'dayofweek')
    def _compute_dz_end(self):
        for line in self:
            across = line.hour_to >= 24
            line.dz_hour_end = line.hour_to - 24 if across else line.hour_to
            line.dz_day_end = line._dz_day_name(across)

    def _inverse_dz_hour_end(self):
        for line in self.filtered('calendar_id.dz_night_shift'):
            line.hour_to = line._dz_hour_to()

    def _dz_hour_to(self):
        """Une fin avant le début, ou à la même heure (garde de 24 h), tombe le lendemain."""
        stop = min(max(self.dz_hour_end, 0.0), 24.0)
        return stop + 24 if stop < self.hour_from or stop == self.hour_from > 0 else stop

    @api.onchange('hour_from', 'hour_to', 'dz_hour_end')
    def _onchange_hours(self):
        if not self.calendar_id.dz_night_shift:
            return super()._onchange_hours()
        self.hour_from = min(max(self.hour_from, 0.0), 23.99)
        self.hour_to = self._dz_hour_to()
        self._compute_duration_days()

    @api.depends('dayofweek', 'hour_from', 'hour_to', 'day_period', 'week_type', 'calendar_id.two_weeks_calendar',
                 'calendar_id.attendance_ids.dayofweek', 'calendar_id.attendance_ids.hour_from',
                 'calendar_id.attendance_ids.hour_to', 'calendar_id.attendance_ids.day_period',
                 'calendar_id.attendance_ids.week_type')
    def _compute_dz_night_of(self):
        engine = self.env['hr.dz.work.entry.engine']
        self.dz_night_of = False
        for calendar in self.calendar_id:
            for day in (MONDAY + timedelta(days=n) for n in range(14 if calendar.two_weeks_calendar else 7)):
                for lunch in (False, True):
                    for line in engine._night_tail(calendar, day, lunch=lunch) & self:
                        line.dz_night_of = _("Nuit de %s", line._dz_day_name(-1).lower())

    def _dz_day_name(self, offset=0):
        """Le jour de cette ligne, ou celui d'avant ou d'après."""
        days = dict(self._fields['dayofweek']._description_selection(self.env))
        return days[str((int(self.dayofweek) + offset) % 7)] if self.dayofweek else ''

    def _dz_week_hour(self):
        """Début de la ligne, en heures depuis le premier lundi du planning."""
        week = int(self.week_type or 0) if self.calendar_id.two_weeks_calendar else 0
        return week * WEEK + int(self.dayofweek) * 24 + self.hour_from

    def _dz_next_week(self):
        """La nuit du dimanche finit le lundi de l'autre semaine."""
        return str(1 - int(self.week_type)) if self.dayofweek == '6' else self.week_type

    def _dz_followed_by(self, line):
        """`line` commence-t-elle à 0 h, le lendemain de celle-ci ?"""
        return line.hour_from == 0 and line.dayofweek == str((int(self.dayofweek) + 1) % 7) and (
            not self.calendar_id.two_weeks_calendar or line.week_type == self._dz_next_week())

    def _dz_join(self, following):
        """Réunit cette ligne, si elle va jusqu'à minuit, à celle qui la continue parmi
        `following` ; retourne la ligne reprise, ou rien."""
        if self.hour_to != 24:
            return self.browse()
        line = following.filtered(
            lambda line: 0 < line.hour_to <= self.hour_from and line.work_entry_type_id == self.work_entry_type_id)[:1]
        if line:
            self.dz_joined = {'name': line.name, 'day_period': line.day_period, 'sequence': line.sequence,
                              'days': [self.duration_days, line.duration_days], 'weeks': self.calendar_id.two_weeks_calendar}
            self.hour_to = 24 + line.hour_to
        return line

    def _dz_split(self, lines):
        """Coupe cette ligne à minuit ; retourne les valeurs de celle du lendemain."""
        two_weeks = self.calendar_id.two_weeks_calendar
        joined = self.dz_joined if self.dz_joined and self.dz_joined['weeks'] == two_weeks else {}
        week_type = self._dz_next_week() if two_weeks else self.week_type
        section = lines.filtered(lambda line: line._is_work_period() and line.week_type == week_type)
        vals = {
            'name': joined.get('name') or self.name, 'day_period': joined.get('day_period') or 'morning',
            'dayofweek': str((int(self.dayofweek) + 1) % 7), 'hour_from': 0, 'hour_to': self.hour_to - 24,
            'week_type': week_type, 'work_entry_type_id': self.work_entry_type_id.id,
            'sequence': joined.get('sequence') or min(section.mapped('sequence'), default=self.sequence)}
        if joined:
            vals['duration_days'] = joined['days'][1]
        self.hour_to, self.dz_joined = 24, False
        return vals
