"""
Période de Ramadan : pendant ces dates, et seulement ces dates, les plannings
choisis suivent un horaire réduit — le même pour tous, ou un pour les hommes et
un pour les femmes.

Le planning n'est jamais modifié. Le moteur de prestations, seule définition
des heures prévues, demande ici l'horaire du jour qu'il calcule : la veille et le
lendemain restent des jours normaux, l'an dernier garde l'horaire de l'an
dernier, et un recalcul fait des mois plus tard donne le même résultat.

Créer, modifier ou supprimer une période refait les jours dont l'horaire change
(hr.dz.ramadan.refresh).
"""

from collections import defaultdict
from datetime import date, datetime, time, timedelta

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import format_date, ormcache

# Deux Ramadans sont séparés d'une année hégirienne.
HIJRI_YEAR = timedelta(days=354)
# Au-delà, c'est une erreur de saisie (année), pas un Ramadan.
MAX_DAYS = 40
# Un planning « de jour » tient entre ces deux heures : coché d'office.
DAY_START, DAY_STOP = 7.0, 19.0
# Semaine type de l'aperçu ; la date elle-même est sans importance.
A_SUNDAY = date(2026, 1, 4)
SCHEDULE_FIELDS = frozenset({
    'date_from', 'date_to', 'company_id', 'calendar_ids', 'mode', 'state',
    'hour_from', 'hour_to', 'hour_from_female', 'hour_to_female'})
NAMES_SHOWN = 10


def hour_label(hour):
    minutes = round((hour % 24) * 60)
    return '%02d:%02d' % divmod(minutes, 60)


def short_hour_label(hour):
    """8h, 13h30 : l'horaire d'origine tient sur une ligne de l'aperçu."""
    whole, minutes = divmod(round((hour % 24) * 60), 60)
    return '%dh%02d' % (whole, minutes) if minutes else '%dh' % whole


class HrDzRamadanPeriod(models.Model):
    _name = 'hr.dz.ramadan.period'
    _description = 'Période de Ramadan'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'date_from desc, id desc'
    _check_company_auto = True

    # Donné à l'enregistrement (« Ramadan 2027 ») s'il n'est pas saisi. Pas de calcul
    # pendant la frappe : un titre qui change vide le champ date d'Odoo à l'écran.
    name = fields.Char(string='Nom', required=True)
    company_id = fields.Many2one(
        'res.company', string='Société', required=True, index=True, default=lambda self: self.env.company)
    date_from = fields.Date(string='Premier jour', required=True, tracking=True)
    date_to = fields.Date(
        string='Dernier jour', required=True, tracking=True,
        help="Modifiable pendant le Ramadan (29 ou 30 jours). Le lendemain, l'horaire normal "
             "revient seul : il n'y a rien à désactiver.")
    calendar_ids = fields.Many2many(
        'resource.calendar', 'hr_dz_ramadan_period_calendar_rel', 'period_id', 'calendar_id',
        string='Plannings concernés', check_company=True, context={'active_test': False},
        domain="[('company_id', 'in', (False, company_id))]")
    mode = fields.Selection([
        ('same', 'Le même horaire pour tous'),
        ('by_sex', 'Un horaire pour les hommes, un pour les femmes'),
    ], string='Horaire', required=True, default='same', tracking=True)
    hour_from = fields.Float(string='Début', default=9.0, required=True, tracking=True)
    hour_to = fields.Float(string='Fin', default=16.0, required=True, tracking=True)
    hour_from_female = fields.Float(string='Début (femmes)', default=9.0, tracking=True)
    hour_to_female = fields.Float(string='Fin (femmes)', default=16.0, tracking=True)
    state = fields.Selection([
        ('to_check', 'À vérifier'),
        ('valid', 'Appliquée'),
    ], string='État', required=True, default='valid', tracking=True, copy=False,
        help="À vérifier : dates estimées ou reprises de l'ancien module, sans effet tant "
             "qu'un responsable ne les a pas appliquées.")
    phase = fields.Selection([
        ('coming', 'À venir'), ('running', 'En cours'), ('over', 'Terminée'),
    ], string='Moment', compute='_compute_phase')

    # Ce que l'écran montre avant l'enregistrement.
    hours_label = fields.Char(string='Horaire', compute='_compute_hours_label')
    preview_html = fields.Html(string='Horaire obtenu', compute='_compute_preview', sanitize=False)
    duration_info = fields.Char(compute='_compute_duration_info')
    uncovered_info = fields.Char(compute='_compute_uncovered', compute_sudo=True)
    missing_sex_count = fields.Integer(compute='_compute_missing_sex', compute_sudo=True)
    missing_sex_info = fields.Char(compute='_compute_missing_sex', compute_sudo=True)

    # Ce qu'il montre après : jours refaits, bulletins déjà validés, décisions à revoir.
    refresh_ids = fields.One2many('hr.dz.ramadan.refresh', 'period_id', string='Jours recalculés', copy=False)
    refresh_count = fields.Integer(compute='_compute_refresh')
    refresh_todo_count = fields.Integer(compute='_compute_refresh')
    refresh_error_count = fields.Integer(compute='_compute_refresh')
    closed_payslip_info = fields.Char(compute='_compute_refresh')
    payroll_by_hand = fields.Boolean(compute='_compute_refresh')
    review_count = fields.Integer(string='Décisions à revoir', compute='_compute_refresh')

    # ── Contrôles ────────────────────────────────────────────────────────────

    @api.constrains('date_from', 'date_to')
    def _check_dates(self):
        for period in self:
            if period.date_to < period.date_from:
                raise ValidationError(_("Le dernier jour doit suivre le premier."))
            days = (period.date_to - period.date_from).days + 1
            if days > MAX_DAYS:
                raise ValidationError(_(
                    "Cette période dure %(days)s jours, du %(start)s au %(stop)s. Un Ramadan en dure 29 ou 30 : "
                    "vérifiez l'année.", days=days, start=period.date_from.strftime('%d/%m/%Y'),
                    stop=period.date_to.strftime('%d/%m/%Y')))

    @api.constrains('mode', 'hour_from', 'hour_to', 'hour_from_female', 'hour_to_female')
    def _check_hours(self):
        for period in self:
            slots = [(period.hour_from, period.hour_to)]
            if period.mode == 'by_sex':
                slots.append((period.hour_from_female, period.hour_to_female))
            for start, stop in slots:
                if not (0 <= start < 24 and 0 <= stop <= 24):
                    raise ValidationError(_("Une heure va de 00:00 à 24:00."))
                if start == stop:
                    raise ValidationError(_("L'heure de fin doit être différente de l'heure de début."))

    @api.constrains('calendar_ids')
    def _check_calendars(self):
        for period in self:
            if not period.calendar_ids:
                raise ValidationError(_("Choisissez au moins un planning concerné."))

    @api.constrains('date_from', 'date_to', 'calendar_ids', 'company_id')
    def _check_overlap(self):
        for period in self:
            other = self.sudo().search([
                ('id', '!=', period.id), ('company_id', '=', period.company_id.id),
                ('date_from', '<=', period.date_to), ('date_to', '>=', period.date_from),
                ('calendar_ids', 'in', period.calendar_ids.ids)], limit=1)
            if other:
                shared = other.calendar_ids & period.calendar_ids
                raise ValidationError(_(
                    "« %(other)s » (du %(start)s au %(stop)s) couvre déjà ces dates pour : %(calendars)s. "
                    "Un planning ne suit qu'une période à la fois.",
                    other=other.name, start=other.date_from.strftime('%d/%m/%Y'),
                    stop=other.date_to.strftime('%d/%m/%Y'), calendars=', '.join(shared.mapped('name'))))

    # ── Valeurs proposées ────────────────────────────────────────────────────

    @api.model
    def _default_name(self, date_from):
        return _('Ramadan %s', fields.Date.to_date(date_from).year)

    @api.model
    def _used_calendars(self, company):
        """{planning: nombre d'employés} des plannings suivis dans la société."""
        groups = self.env['hr.employee'].sudo()._read_group(
            [('company_id', '=', company.id), ('resource_calendar_id', '!=', False)],
            ['resource_calendar_id'], ['__count'])
        return dict(groups)

    @api.model
    def _is_day_calendar(self, calendar):
        """Planning de jour, ou à horaires flexibles. Les équipes et les nuits
        restent à cocher à la main : leur horaire de Ramadan n'est pas le même."""
        if calendar.flexible_hours:
            return True
        lines = calendar.attendance_ids.filtered(lambda a: a.day_period != 'lunch')
        return bool(lines) and all(
            line.hour_from >= DAY_START and line.hour_to <= DAY_STOP for line in lines)

    @api.model
    def _default_calendars(self, company):
        calendars = self.env['resource.calendar'].sudo().search([('company_id', '=', company.id)])
        for calendar in self._used_calendars(company):
            calendars |= calendar
        return calendars.filtered(self._is_day_calendar).sudo(False)

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        if 'calendar_ids' in fields_list and not values.get('calendar_ids'):
            company = self.env['res.company'].browse(values.get('company_id')) or self.env.company
            values['calendar_ids'] = [fields.Command.set(self._default_calendars(company).ids)]
        return values

    @api.onchange('company_id')
    def _onchange_company_id(self):
        if self.company_id and any(
                c.company_id and c.company_id != self.company_id for c in self.calendar_ids):
            self.calendar_ids = self._default_calendars(self.company_id)

    def copy_data(self, default=None):
        """Préparer l'année suivante : dates décalées d'une année hégirienne, donc
        estimées au jour près — la copie reste « à vérifier »."""
        default = dict(default or {})
        result = []
        for period, vals in zip(self, super().copy_data(default), strict=True):
            if 'date_from' not in default and 'date_to' not in default:
                vals.update(date_from=period.date_from + HIJRI_YEAR, date_to=period.date_to + HIJRI_YEAR)
            if 'name' not in default:
                vals.pop('name', None)
            vals.setdefault('state', 'to_check')
            result.append(vals)
        return result

    # ── L'horaire du jour, demandé par le moteur ─────────────────────────────

    def _slots(self):
        """((début, fin) des hommes, (début, fin) des femmes)."""
        self.ensure_one()
        men = (self.hour_from, self.hour_to)
        return men, (self.hour_from_female, self.hour_to_female) if self.mode == 'by_sex' else men

    @api.model
    @ormcache('company_id', 'calendar_id')
    def _applied(self, company_id, calendar_id):
        """Périodes appliquées d'un planning dans une société. Gardé en mémoire :
        le moteur le demande pour chaque employé et chaque jour."""
        periods = self.sudo().with_context(active_test=False).search([
            ('company_id', '=', company_id), ('calendar_ids', 'in', [calendar_id]), ('state', '=', 'valid')])
        return tuple((p.date_from, p.date_to, *p._slots()) for p in periods)

    @api.model
    def _hours_on(self, employee, calendar, day):
        """(début, fin) de l'horaire de Ramadan de cet employé ce jour-là, sinon None.

        Le sexe est réservé aux RH : il est lu avec les droits système, un responsable
        des présences ou un employé sur son portail n'en a pas besoin. Non renseigné,
        l'employé suit l'horaire des hommes et l'écran de la période le signale.
        """
        employee, calendar = employee.sudo(), calendar._origin
        if not calendar:
            return None
        for start, stop, men, women in self._applied(employee.company_id.id, calendar.id):
            if start <= day <= stop:
                return women if men != women and employee.sex == 'female' else men
        return None

    @api.model
    def _fit(self, usual, hours, day):
        """Créneaux normaux d'un jour travaillé → créneau de Ramadan.

        - Une journée devient un seul créneau continu, sans pause déjeuner.
        - Elle n'est jamais allongée : une demi-journée garde sa durée, calée sur le
          début de l'horaire (matin) ou sur sa fin (après-midi).
        - Un poste de nuit garde ses heures, sauf si l'horaire de la période passe
          lui-même minuit (20 h - 2 h).
        """
        midnight = datetime.combine(day, time.min)
        next_midnight = midnight + timedelta(days=1)
        start, stop = midnight + timedelta(hours=hours[0]), midnight + timedelta(hours=hours[1])
        if stop <= start:
            stop += timedelta(days=1)
        night = max(b for _a, b in usual) > next_midnight
        if night and stop <= next_midnight:
            return usual
        worked = sum((b - a for a, b in usual), timedelta())
        if worked < stop - start:
            if not night and usual[0][0] >= midnight + timedelta(hours=12):
                start = stop - worked
            else:
                stop = start + worked
        return [(start, stop)]

    @staticmethod
    def _slot_hours(hours):
        """Durée d'un horaire (20 h - 2 h = 6 h)."""
        return (hours[1] - hours[0]) % 24 or 24.0

    # ── Affichage ────────────────────────────────────────────────────────────

    @api.depends('date_from', 'date_to')
    @api.depends_context('tz')
    def _compute_phase(self):
        today = fields.Date.context_today(self)
        for period in self:
            if not period.date_from or not period.date_to:
                period.phase = False
            else:
                period.phase = ('coming' if today < period.date_from
                                else 'over' if today > period.date_to else 'running')

    @api.depends('date_from', 'date_to')
    def _compute_duration_info(self):
        for period in self:
            period.duration_info = False
            if period.date_from and period.date_to and period.date_to >= period.date_from:
                days = (period.date_to - period.date_from).days + 1
                period.duration_info = _("%s jours", days) if days in (29, 30) else _(
                    "%s jours : un Ramadan en dure 29 ou 30, vérifiez les dates", days)

    @api.depends('mode', 'hour_from', 'hour_to', 'hour_from_female', 'hour_to_female')
    def _compute_hours_label(self):
        """« 09:00 – 16:00 », ou « hommes 09:00 – 16:00, femmes 09:00 – 15:00 »."""
        for period in self:
            men, women = period._slots()
            label = '%s – %s' % (hour_label(men[0]), hour_label(men[1]))
            if men != women:
                label = _("hommes %(men)s, femmes %(women)s", men=label,
                          women='%s – %s' % (hour_label(women[0]), hour_label(women[1])))
            period.hours_label = label

    @api.depends('calendar_ids', 'mode', 'hour_from', 'hour_to', 'hour_from_female', 'hour_to_female')
    def _compute_preview(self):
        for period in self:
            period.preview_html = period._preview() if period.calendar_ids else False

    def _preview(self):
        """Tableau planning × jours de la semaine, calculé par le code du moteur."""
        self.ensure_one()
        engine = self.env['hr.dz.work.entry.engine']
        men, women = self._slots()
        slots = [(False, men)] if men == women else [(_('Hommes'), men), (_('Femmes'), women)]
        # Semaine type : à partir du dimanche, comme la semaine algérienne.
        days = [A_SUNDAY + timedelta(days=n) for n in range(7)]
        week_type = self.env['resource.calendar.attendance'].get_week_type

        def label(interval, midnight, to_text=hour_label, dash=' – '):
            return dash.join(to_text((moment - midnight).total_seconds() / 3600) for moment in interval)

        rows = []
        for calendar in self.calendar_ids._origin:
            weeks = [(calendar.name, days)]
            if calendar.two_weeks_calendar:
                # Odoo change de semaine le lundi, le tableau commence un dimanche : chaque
                # jour est pris dans la semaine (1 ou 2) de sa ligne.
                weeks = [(_('%(name)s (semaine %(week)s)', name=calendar.name, week=index + 1),
                          [d if week_type(d) == index else d + timedelta(days=7) for d in days])
                         for index in range(2)]
            for title, week in weeks:
                for position, (who, hours) in enumerate(slots):
                    row = {'calendar': title if not position else '', 'who': who, 'cells': [], 'flexible': False}
                    if calendar.flexible_hours:
                        usual = calendar.hours_per_day
                        row['flexible'] = _(
                            "Horaires flexibles : ni retard ni absence. Heures sup. comptées au-delà de %(new)s par "
                            "jour (journée normale : %(old)s).", new=self._duration_label(min(usual, self._slot_hours(hours))),
                            old=self._duration_label(usual))
                        rows.append(row)
                        continue
                    for day in week:
                        midnight = datetime.combine(day, time.min)
                        usual = engine._usual_intervals(calendar, day)
                        planned = self._fit(usual, hours, day) if usual else []
                        row['cells'].append({
                            'text': label(planned[0], midnight) if len(planned) == 1 else ', '.join(
                                label(i, midnight) for i in planned) or _('Repos'),
                            'usual': ', '.join(label(i, midnight, short_hour_label, '-') for i in usual),
                            'rest': not usual, 'unchanged': bool(usual) and planned == usual,
                        })
                    rows.append(row)
        return self.env['ir.qweb']._render('hr_dz_ramadan.period_preview', {
            'rows': rows, 'by_sex': len(slots) > 1,
            'days': [format_date(self.env, day, date_format='EEEE').capitalize() for day in days]})

    @staticmethod
    def _duration_label(hours):
        whole, minutes = divmod(round(hours * 60), 60)
        return '%s h %02d' % (whole, minutes) if minutes else '%s h' % whole

    @api.depends('calendar_ids', 'company_id', 'date_from', 'date_to')
    def _compute_uncovered(self):
        """Plannings suivis dans la société et laissés à leur horaire normal."""
        for period in self:
            period.uncovered_info = False
            if not period.company_id:
                continue
            covered = period.calendar_ids._origin
            if period.date_from and period.date_to:
                covered |= self.with_context(active_test=False).search([
                    ('company_id', '=', period.company_id.id), ('id', '!=', period._origin.id),
                    ('date_from', '<=', period.date_to), ('date_to', '>=', period.date_from),
                ]).calendar_ids
            left = {c: n for c, n in self._used_calendars(period.company_id).items() if c not in covered}
            if left:
                period.uncovered_info = ', '.join(
                    _("%(name)s (%(count)s employé(s))", name=calendar.name, count=count)
                    for calendar, count in sorted(left.items(), key=lambda item: item[0].name))

    def _employees(self):
        """Employés en poste sur les plannings de la période."""
        self.ensure_one()
        return self.env['hr.employee'].sudo().search([
            ('company_id', '=', self.company_id.id),
            ('resource_calendar_id', 'in', self.calendar_ids._origin.ids)])

    def _employees_without_sex(self):
        self.ensure_one()
        men, women = self._slots()
        if men == women:
            return self.env['hr.employee']
        return self._employees().filtered(lambda e: e.sex not in ('male', 'female'))

    @api.depends('calendar_ids', 'company_id', 'mode', 'hour_from', 'hour_to', 'hour_from_female', 'hour_to_female')
    def _compute_missing_sex(self):
        for period in self:
            employees = period._employees_without_sex()
            period.missing_sex_count = len(employees)
            period.missing_sex_info = self._name_list(employees.mapped('name'))

    @api.model
    def _name_list(self, names):
        """« A, B, C et 12 autres », pour ne pas noyer l'écran."""
        names = sorted(names)
        if len(names) <= NAMES_SHOWN:
            return ', '.join(names)
        return _("%(names)s et %(count)s autres", names=', '.join(names[:NAMES_SHOWN]),
                 count=len(names) - NAMES_SHOWN)

    @api.depends('refresh_ids.state', 'refresh_ids.closed_months')
    def _compute_refresh(self):
        payroll = 'hr.payslip' in self.env
        for period in self:
            lines = period.sudo().refresh_ids
            period.refresh_count = len(lines)
            period.refresh_todo_count = len(lines.filtered(lambda r: r.state == 'todo'))
            period.refresh_error_count = len(lines.filtered(lambda r: r.state == 'error'))
            closed = lines.filtered('closed_months')
            period.closed_payslip_info = self._name_list(
                '%s (%s)' % (r.employee_id.name, r.closed_months) for r in closed)
            # Sans le recalcul automatique, personne ne refera les bulletins en brouillon.
            company = period.company_id.sudo()
            period.payroll_by_hand = bool(
                payroll and lines and not getattr(company, 'auto_payroll_pipeline', False))
            period.review_count = len(period.sudo()._decisions_to_review())

    def _decisions_to_review(self):
        self.ensure_one()
        lines = self.refresh_ids
        if not lines:
            return self.env['hr.attendance.deduction']
        return self.env['hr.attendance.deduction'].search([
            ('needs_review', '=', True), ('employee_id', 'in', lines.employee_id.ids),
            ('date', '>=', min(lines.mapped('date_from'))), ('date', '<=', max(lines.mapped('date_to')))])

    # ── Actions ──────────────────────────────────────────────────────────────

    def action_apply(self):
        """Les RH ont vérifié dates et horaires : la période prend effet."""
        self.write({'state': 'valid'})
        self.activity_unlink(['mail.mail_activity_data_todo'])

    def _ask_for_check(self):
        """Une activité pour un responsable : cette période attend d'être vérifiée."""
        self.ensure_one()
        group = self.env.ref('hr_attendance.group_hr_attendance_manager')
        user = group.sudo().all_user_ids.filtered(
            lambda u: u.active and not u.share and self.company_id in u.company_ids).sorted('id')[:1]
        self.activity_schedule(
            'mail.mail_activity_data_todo', user_id=(user or self.env.ref('base.user_admin')).id,
            summary=_("Ramadan : dates et horaires à vérifier"),
            note=_("Cette période reprend les horaires de l'ancien réglage « Mode Ramadan », avec des dates "
                   "estimées. Elle n'a aucun effet tant qu'elle n'est pas appliquée."))

    def action_retry(self):
        self.sudo().refresh_ids.filtered(lambda r: r.state == 'error').action_retry()

    def action_open_reviews(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _('Décisions à revoir'),
            'res_model': 'hr.attendance.deduction', 'view_mode': 'list,form',
            'context': {'dz_review': True},     # la colonne « À revoir parce que »
            'domain': [('id', 'in', self.sudo()._decisions_to_review().ids)]}

    def action_open_missing_sex(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _('Sexe non renseigné'),
            'res_model': 'hr.employee', 'view_mode': 'list,form',
            'domain': [('id', 'in', self._employees_without_sex().ids)]}

    # ── Jours à refaire ──────────────────────────────────────────────────────

    def _footprint(self):
        """{(société, planning): {jour: (hommes, femmes)}} : l'effet des périodes appliquées."""
        result = defaultdict(dict)
        for period in self.sudo().with_context(active_test=False):
            if period.state != 'valid':
                continue
            slots = period._slots()
            for calendar in period.calendar_ids:
                for n in range((period.date_to - period.date_from).days + 1):
                    result[period.company_id.id, calendar.id][period.date_from + timedelta(days=n)] = slots
        return result

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get('name') and vals.get('date_from'):
                vals['name'] = self._default_name(vals['date_from'])
        periods = super().create(vals_list)
        self.env.registry.clear_cache()
        for period in periods:
            period._refresh_changes({}, period._footprint())
        return periods

    def write(self, vals):
        if not SCHEDULE_FIELDS.intersection(vals):
            return super().write(vals)
        before = {period: period._footprint() for period in self}
        # Le nom automatique suit l'année ; un nom choisi par les RH reste.
        renamed = self.filtered(lambda p: p.name == p._default_name(p.date_from)) if (
            vals.get('date_from') and 'name' not in vals) else self.browse()
        result = super().write(vals)
        if renamed:
            super(HrDzRamadanPeriod, renamed).write({'name': self._default_name(vals['date_from'])})
        self.env.flush_all()
        self.env.registry.clear_cache()
        for period in self:
            period._refresh_changes(before[period], period._footprint())
        return result

    def unlink(self):
        before = [period._footprint() for period in self]
        result = super().unlink()
        self.env.registry.clear_cache()
        nothing = self.browse()
        for footprint in before:
            nothing._refresh_changes(footprint, {})
        return result

    def _refresh_changes(self, before, after):
        """Refait les jours dont l'horaire n'est plus le même, entrants ET sortants."""
        changed = defaultdict(dict)
        for key in before.keys() | after.keys():
            old, new = before.get(key, {}), after.get(key, {})
            for day in old.keys() | new.keys():
                if old.get(day) != new.get(day):
                    changed[key][day] = [slots for slots in (old.get(day), new.get(day)) if slots]
        if changed:
            self.env['hr.dz.ramadan.refresh'].sudo()._enqueue(self, changed)
