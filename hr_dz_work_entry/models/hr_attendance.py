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

    def _update_overtime(self, attendance_domain=None):
        """Odoo supprime puis recrée les heures sup. de la semaine. Les prestations ne
        sont refaites qu'une fois le remplacement terminé : entre les deux, le jour
        paraît sans heures sup. et un droit à récupération serait annulé à tort."""
        Line = self.env['hr.attendance.overtime.line']
        own = self._get_overtimes_to_update_domain()
        domain = attendance_domain or own
        touched = Domain.OR([domain, own])
        before = Line.search(touched)._dz_days()
        res = super(HrAttendance, self.with_context(dz_overtime_rebuild=True))._update_overtime(domain)
        self.env['hr.dz.work.entry.engine'].sync_days(
            self._dz_merge(before, Line.search(touched)._dz_days()))
        return res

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
