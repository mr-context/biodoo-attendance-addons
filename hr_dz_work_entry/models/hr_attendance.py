"""
Extension de hr.attendance pour le lien avec hr.work.entry.

Chaque pointage — ou heure supplémentaire approuvée, refusée, corrigée — créé,
modifié ou supprimé fait recalculer les prestations des jours touchés : une absence posée pendant qu'une pointeuse était hors ligne est
ainsi remplacée par la présence réelle dès la synchronisation.
"""

from collections import defaultdict
from datetime import timedelta

from odoo import api, models, fields
from odoo.fields import Domain

from .hr_attendance_overtime_decision import COMPENSATIONS, EPSILON

_SYNC_FIELDS = frozenset({'check_in', 'check_out', 'employee_id'})


class HrAttendance(models.Model):
    _inherit = 'hr.attendance'

    work_entry_ids = fields.Many2many(
        'hr.work.entry',
        'hr_attendance_work_entry_rel',
        'attendance_id',
        'work_entry_id',
        string='Prestations liées',
        readonly=True,
    )

    def _dz_touched_days(self):
        days = defaultdict(set)
        for att in self.sudo():
            if att.employee_id and att.check_in:
                days[att.employee_id].add(att.date)
        return days

    # ── Journée de travail ───────────────────────────────────────────────────

    @api.depends('check_in', 'employee_id')
    def _compute_date(self):
        """Le jour auquel appartient une présence, décidé ici et nulle part ailleurs :
        heures sup., absences, retards, prestations, paie et rapports lisent `date`. Une
        nuit coupée par une pause appartient tout entière au jour où elle commence."""
        super()._compute_date()
        engine = self.env['hr.dz.work.entry.engine'].sudo()
        for att in self:
            if att.employee_id and att.check_in:
                att.date = engine._work_day(att.employee_id.sudo()._origin, att.check_in, att.date)

    def _dz_arrivals(self):
        return {(att.employee_id, att.check_in, att.date) for att in self.sudo() if att.employee_id and att.check_in}

    @api.model
    def _dz_redate_followers(self, arrivals):
        """La reprise d'après la pause dépend du début de la nuit, et l'arrivée d'avant
        minuit de ce qui la précède : saisi après elles, corrigé ou supprimé, il change
        leur jour."""
        followers, engine = self.browse(), self.env['hr.dz.work.entry.engine'].sudo()
        for employee, check_in, day in arrivals:
            if engine._night_bounds(employee, day) or engine._early_bounds(employee, day + timedelta(days=1)):
                followers |= self.sudo().search([
                    ('employee_id', '=', employee.id), ('check_in', '>', check_in),
                    ('check_in', '<', check_in + timedelta(days=1))])
        followers._dz_redate()

    def _dz_redate(self):
        """Relit le jour de ces présences ; heures sup. et prestations suivent pour
        l'ancien jour et pour le nouveau."""
        former = {att: att.date for att in self}
        domain = self._get_overtimes_to_update_domain()
        self.env.add_to_compute(self._fields['date'], self)
        moved = self.filtered(lambda att: att.date != former[att])
        if moved:
            moved._update_overtime(Domain.OR([domain, moved._get_overtimes_to_update_domain()]))
            moved._dz_day_changed({att: former[att] for att in moved})

    def _dz_day_changed(self, former):
        """Point d'extension : ces présences ont changé de jour ({présence: jour d'avant})."""
        days = self._dz_touched_days()
        for att, day in former.items():
            days[att.employee_id].add(day)
        self.env['hr.dz.work.entry.engine'].sync_days(days)

    @staticmethod
    def _dz_merge(*mappings):
        merged = defaultdict(set)
        for mapping in mappings:
            for employee, days in mapping.items():
                merged[employee] |= days
        return merged

    # ── Heures supplémentaires ───────────────────────────────────────────────
    # Calculées ici, par journée de travail (`date`), et non par Odoo : au fil de la 19.0 il
    # s'est mis à couper les nuits à minuit, à lire les jours de repos sur l'horaire de la
    # société et à ne plus passer par les règles de hr_attendance_overtime_rule.py. Une mise à
    # jour d'Odoo ne doit pas changer une paie (D89).

    def _get_overtimes_to_update_domain(self):
        """Les semaines de travail de ces présences. Vaut pour les présences comme pour les
        heures sup. : les deux portent `date` et `employee_id`."""
        if not self:
            return Domain.FALSE
        first, last = self._get_week_date_range()
        return Domain([('date', '>=', first), ('date', '<=', last), ('employee_id', 'in', self.employee_id.ids)])

    def _update_overtime(self, attendance_domain=None):
        """Supprime puis recrée les heures sup. de la semaine. Les prestations ne sont
        refaites qu'une fois le remplacement terminé : entre les deux, le jour paraît sans
        heures sup. et un droit à récupération serait annulé à tort."""
        Line = self.env['hr.attendance.overtime.line'].with_context(dz_overtime_rebuild=True)
        own = self._get_overtimes_to_update_domain()
        domain = Domain.OR([attendance_domain or own, own])
        former = Line.search(domain)
        before = former._dz_days()
        former.unlink()
        attendances = (self | self.search(domain)).filtered('check_out')
        lines = Line.create(attendances._dz_overtime_vals())
        attendances.invalidate_recordset(['linked_overtime_ids'])
        for name in ('overtime_hours', 'validated_overtime_hours', 'overtime_status', 'expected_hours'):
            self.env.add_to_compute(self._fields[name], attendances)
        self.env['hr.dz.work.entry.engine'].sync_days(self._dz_merge(before, lines._dz_days()))

    def _dz_overtime_vals(self):
        """Les heures sup. de ces présences, selon le contrat en vigueur chaque jour. Celui-ci
        est lu jour par jour : _get_versions_by_employee_and_date d'Odoo n'avance que d'une
        version par date et s'arrête à la deuxième."""
        Rule, versions = self.env['hr.attendance.overtime.rule'], {}
        for att in self:
            days = versions.setdefault(att.employee_id, {})
            for day in (att.date, *Rule._get_period_keys(att.date).values()):
                if day not in days:
                    days[day] = att.employee_id.sudo()._get_version(day)

        def ruleset(att):
            """Aucun avant la semaine de l'embauche."""
            version = versions[att.employee_id][att.date]
            hired = version.date_version <= Rule._get_period_keys(att.date)['week'] if version else False
            return version.ruleset_id if hired else self.env['hr.attendance.overtime.ruleset']

        return [vals for (employee, rules), attendances in
                self.grouped(lambda att: (att.employee_id, ruleset(att))).items()
                for vals in rules.rule_ids._generate_overtime_vals(employee, attendances, versions)]

    def _linked_overtimes(self):
        return self.env['hr.attendance.overtime.line'].search([
            ('date', 'in', self.mapped('date')), ('employee_id', 'in', self.employee_id.ids)])

    def _dz_lines_by_day(self):
        return self._linked_overtimes().grouped(lambda line: (line.employee_id, line.date))

    def _compute_linked_overtime_ids(self):
        lines = self._dz_lines_by_day()
        for att in self:
            att.linked_overtime_ids = lines.get((att.employee_id, att.date), False)

    @api.depends('overtime_hours')
    def _compute_overtime_status(self):
        lines = self._dz_lines_by_day()
        for att in self:
            statuses = {line.status for line in lines.get((att.employee_id, att.date), ())}
            att.overtime_status = (
                False if not statuses else statuses.pop() if len(statuses) == 1 else 'to_approve')

    def _compute_overtime_hours(self):
        shares = self._dz_share_by_attendance(lambda line: line.duration)
        for att in self:
            att.overtime_hours = shares.get(att, 0.0)

    @api.depends('overtime_hours', 'overtime_status')
    def _compute_validated_overtime_hours(self):
        shares = self._dz_share_by_attendance(lambda line: line.manual_duration if line.status == 'approved' else 0.0)
        for att in self:
            att.validated_overtime_hours = shares.get(att, 0.0)

    def _dz_share_by_attendance(self, hours):
        """Les heures sup. d'une journée, réparties sur ses présences en partant de la dernière."""
        lines, shares = self._dz_lines_by_day(), {}
        if not lines:
            return shares
        day_mates = self | self.search([
            ('date', 'in', self.mapped('date')), ('employee_id', 'in', self.employee_id.ids)])
        for key, attendances in day_mates.grouped(lambda att: (att.employee_id, att.date)).items():
            left = sum(hours(line) for line in lines.get(key, ()))
            for att in attendances.sorted('check_in', reverse=True):
                shares[att] = min(left, att.worked_hours)
                left -= shares[att]
        return shares

    def _dz_hours_changed(self):
        """Les heures ont changé sans que l'entrée ni la sortie bougent (pause saisie,
        corrigée ou supprimée par les RH) : heures sup. et prestations sont refaites.
        Point d'extension : la paie y met le mois dans sa file."""
        self.filtered('check_out')._update_overtime()
        self.env['hr.dz.work.entry.engine'].sync_days(self._dz_touched_days())

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        self._dz_redate_followers(records._dz_arrivals())
        if not self.env.context.get('dz_skip_work_entry_sync'):
            self.env['hr.dz.work.entry.engine'].sync_days(records._dz_touched_days())
        return records

    def write(self, vals):
        sync = (not self.env.context.get('dz_skip_work_entry_sync')
                and _SYNC_FIELDS.intersection(vals))
        before = self._dz_touched_days() if sync else {}
        moving = bool(_SYNC_FIELDS.intersection(vals))
        arrivals = self._dz_arrivals() if moving else set()
        res = super().write(vals)
        if moving:
            self._dz_redate_followers(arrivals | self._dz_arrivals())
        if sync:
            self.env['hr.dz.work.entry.engine'].sync_days(
                self._dz_merge(before, self._dz_touched_days()))
        return res

    def unlink(self):
        sync = not self.env.context.get('dz_skip_work_entry_sync')
        before = self.exists()._dz_touched_days() if sync else {}
        arrivals = self.exists()._dz_arrivals()
        res = super().unlink()
        self._dz_redate_followers(arrivals)
        if sync:
            self.env['hr.dz.work.entry.engine'].sync_days(before)
        return res


class HrAttendanceOvertimeLine(models.Model):
    _inherit = 'hr.attendance.overtime.line'

    dz_compensation = fields.Selection(
        COMPENSATIONS, string='Compensation',
        help="Vide : selon la politique de présence de l'employé.\n"
             "Payée : heures sup. payées.\n"
             "Majoration payée + repos : seule la majoration est payée, le temps "
             "est rendu en repos.\n"
             "Rendue en repos : rien n'est payé, le repos inclut la majoration.\n"
             "Sans effet si la politique n'accorde pas de récupérations.")

    dz_decision_id = fields.Many2one(
        'hr.attendance.overtime.decision', string='Décision des RH', readonly=True, copy=False,
        index='btree_not_null', ondelete='set null')

    def _linked_attendances(self):
        """Toutes les présences de la journée, comme _dz_share_by_attendance."""
        return self.env['hr.attendance'].search([
            ('date', 'in', self.mapped('date')), ('employee_id', 'in', self.employee_id.ids)])

    def _dz_days(self):
        days = defaultdict(set)
        for line in self.sudo():
            if line.employee_id and line.date:
                days[line.employee_id].add(line.date)
        return days

    def _dz_is_decided(self):
        """Autre chose que ce que le réglage de la société donne à une ligne neuve."""
        self.ensure_one()
        by_manager = self.company_id.attendance_overtime_validation == 'by_manager'
        return (self.status == 'refused' or (self.status == 'approved' and by_manager)
                or bool(self.dz_compensation) or abs(self.manual_duration - self.duration) > EPSILON)

    def _dz_remember(self):
        """Garde la décision à part de la ligne. Le dernier mot des RH remplace ce
        qu'ils avaient dit avant des mêmes heures."""
        Decision = self.env['hr.attendance.overtime.decision'].sudo()
        lines = self.sudo()
        lines |= lines.dz_decision_id.line_ids
        fields_kept = ('time_start', 'time_stop', 'amount_rate', 'duration')
        former = Decision.search([
            ('employee_id', 'in', lines.employee_id.ids), ('date', 'in', lines.mapped('date'))])
        former.filtered(lambda d: any(
            line.employee_id == d.employee_id and line.date == d.date
            and d._overlap({name: line[name] for name in fields_kept}) for line in lines)).unlink()
        for line in lines:
            line.dz_decision_id = Decision.create({
                'employee_id': line.employee_id.id, 'date': line.date, 'status': line.status,
                'manual_duration': line.manual_duration, 'dz_compensation': line.dz_compensation,
                **{name: line[name] for name in fields_kept}})

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.context.get('dz_overtime_rebuild'):
            self.env['hr.attendance.overtime.decision']._apply(vals_list)
            return super().create(vals_list)
        lines = super().create(vals_list)
        self.env['hr.dz.work.entry.engine'].sync_days(lines._dz_days())
        return lines

    def write(self, vals):
        res = super().write(vals)
        if {'status', 'manual_duration', 'dz_compensation'} & set(vals):
            self._dz_remember()
        if {'status', 'manual_duration', 'amount_rate', 'date', 'dz_compensation'} & set(vals):
            self.env['hr.dz.work.entry.engine'].sync_days(self._dz_days())
        return res

    def unlink(self):
        if self.env.context.get('dz_overtime_rebuild'):
            # Décidées avant que les décisions soient gardées à part.
            self.sudo().filtered(lambda l: not l.dz_decision_id and l._dz_is_decided())._dz_remember()
            return super().unlink()
        days = self._dz_days()
        res = super().unlink()
        self.env['hr.dz.work.entry.engine'].sync_days(days)
        return res
