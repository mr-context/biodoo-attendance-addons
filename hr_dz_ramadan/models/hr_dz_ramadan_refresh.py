"""
Jours à refaire quand une période de Ramadan change : une ligne par employé.

Un petit effectif est refait tout de suite, un grand en arrière-plan. Chaque
employé est traité à part : une erreur n'arrête pas les autres et reste
affichée sur la période. Le calcul lui-même est celui du moteur
(schedule_changed) ; rien n'est recalculé ici.
"""
import logging
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_date

_logger = logging.getLogger(__name__)

# Employés par tranche : environ 0,25 s par journée pointée, soit une demi-minute pour
# un Ramadan entier. Une tranche doit finir bien avant la limite de temps du serveur.
CHUNK = 5


class HrDzRamadanRefresh(models.Model):
    _name = 'hr.dz.ramadan.refresh'
    _description = 'Jours à recalculer (Ramadan)'
    _order = 'state desc, id'

    # Journées (employés × jours) refaites tout de suite, soit une quinzaine de secondes.
    # Au-delà, l'enregistrement de la période n'attend pas la fin du calcul.
    IMMEDIATE_LIMIT = 80

    period_id = fields.Many2one('hr.dz.ramadan.period', string='Période', index=True, ondelete='set null')
    employee_id = fields.Many2one('hr.employee', string='Employé', required=True, index=True, ondelete='cascade')
    company_id = fields.Many2one(related='employee_id.company_id', store=True, index=True, string='Société')
    date_from = fields.Date(string='Du', required=True)
    date_to = fields.Date(string='Au', required=True)
    evening = fields.Boolean(help="L'horaire passe minuit, ou le passait : les pointages bruts sont réappariés.")
    state = fields.Selection([
        ('error', 'En erreur'), ('done', 'Fait'), ('todo', 'À faire'),
    ], string='État', default='todo', required=True, index=True)
    error = fields.Char(string='Erreur', readonly=True)
    closed_months = fields.Char(string='Bulletins déjà validés', readonly=True)

    @api.model
    def _enqueue(self, period, changed):
        """`changed` : {(société, planning): {jour: [horaires avant / après]}}."""
        Employee = self.env['hr.employee'].sudo().with_context(active_test=False)
        today = fields.Date.context_today(self)
        lines = self.browse()
        calendars = {calendar_id for _company, calendar_id in changed}
        for company_id in {company_id for company_id, _calendar in changed}:
            for employee in Employee.search([
                    ('company_id', '=', company_id), ('version_ids.resource_calendar_id', 'in', list(calendars))]):
                days, evening = self._days_of(employee, company_id, changed, today)
                if days:
                    lines |= self._add(period, employee, min(days), max(days), evening)
        self._start(lines)
        return lines

    @api.model
    def _enqueue_sex_change(self, employees):
        """Ces employés passent de l'horaire des hommes à celui des femmes, ou l'inverse."""
        today = fields.Date.context_today(self)
        lines = self.browse()
        for employee in employees:
            for period in self.env['hr.dz.ramadan.period'].search([
                    ('company_id', '=', employee.company_id.id), ('state', '=', 'valid'), ('mode', '=', 'by_sex')]):
                changed = {key: {day: [slots] for day, slots in days.items() if slots[0] != slots[1]}
                           for key, days in period._footprint().items()}
                days, evening = self._days_of(employee, employee.company_id.id, changed, today)
                if days:
                    lines |= self._add(period, employee, min(days), max(days), evening)
        self._start(lines)

    @api.model
    def _days_of(self, employee, company_id, changed, today):
        """Jours de cet employé dont l'horaire change : passés, et à venir s'il est
        dispensé de pointage (ses prestations sont créées d'avance)."""
        versions = employee.version_ids.sorted('date_version', reverse=True)
        woman = employee.sex == 'female'
        days, evening = [], False
        for version in versions:
            for day, slots in changed.get((company_id, version.resource_calendar_id.id), {}).items():
                current = next((v for v in versions if v.date_version <= day), versions[-1])
                if current != version:
                    continue
                last = max(today, version.date_generated_to.date()) if (
                    version.work_entry_source != 'attendance' and version.date_generated_to) else today
                mine = {slot[1 if woman else 0] for slot in slots}
                if day > last or (len(slots) == 2 and len(mine) == 1):
                    continue
                days.append(day)
                evening = evening or any(0 < stop <= start for start, stop in mine)
        return days, evening

    @api.model
    def _add(self, period, employee, date_from, date_to, evening):
        line = period and self.search([('period_id', '=', period.id), ('employee_id', '=', employee.id)], limit=1)
        if line and line.state != 'done':       # pas encore refait : les jours s'ajoutent
            date_from, date_to = min(date_from, line.date_from), max(date_to, line.date_to)
            evening = evening or line.evening
        vals = {'date_from': date_from, 'date_to': date_to, 'evening': evening, 'state': 'todo', 'error': False}
        if line:
            line.write(vals)
            return line
        return self.create(dict(vals, period_id=period.id, employee_id=employee.id))

    @api.model
    def _start(self, lines):
        if not lines:
            return
        if sum((line.date_to - line.date_from).days + 1 for line in lines) <= self.IMMEDIATE_LIMIT:
            lines.process()
        else:
            self.env.ref('hr_dz_ramadan.ir_cron_ramadan_refresh').sudo()._trigger()

    def action_retry(self):
        self.write({'state': 'todo', 'error': False})
        self._start(self)

    # ── Traitement ───────────────────────────────────────────────────────────

    def process(self):
        engine = self.env['hr.dz.work.entry.engine']
        for line in self:
            try:
                with self.env.cr.savepoint():
                    if line.evening:
                        line._pair_raw_punches()
                    engine.schedule_changed(line.employee_id, line.date_from, line.date_to)
                    line._update_breaks()
                    line.write({'state': 'done', 'error': False, 'closed_months': line._closed_months()})
            except Exception as exc:  # biodoo: except-ok erreur affichée sur la période et journalisée
                _logger.exception("Ramadan — recalcul impossible pour %s (%s → %s)",
                                  line.employee_id.name, line.date_from, line.date_to)
                line.write({'state': 'error', 'error': exc.args[0] if isinstance(exc, UserError) else _(
                    "Erreur technique (%s) : voir le journal du serveur.", type(exc).__name__)})
        return True

    @api.model
    def _cron_process(self, limit=2000):
        """Par tranches enregistrées au fur et à mesure : un arrêt du serveur ne fait
        refaire que la tranche en cours."""
        cron = self.env['ir.cron']
        ids = self.search([('state', '=', 'todo')], limit=limit).ids
        for start in range(0, len(ids), CHUNK):
            self.browse(ids[start:start + CHUNK]).exists().try_lock_for_update().process()
            if not cron._commit_progress(CHUNK, remaining=max(len(ids) - start - CHUNK, 0)):
                break

    # ── Pointeuses et paie, si elles sont installées ─────────────────────────

    def _pair_raw_punches(self):
        """Un horaire qui passe minuit déplace la fin de la journée de travail : la
        sortie de 2 h revient à l'entrée de la veille au soir."""
        self.ensure_one()
        if 'zkteco.device.attlog' not in self.env:
            return
        Attlog = self.env['zkteco.device.attlog'].sudo()
        day, last = self.date_from - timedelta(days=1), self.date_to + timedelta(days=1)
        while day <= last:
            Attlog._resolve_one_day(self.employee_id, day)
            day += timedelta(days=1)

    def _update_breaks(self):
        """Pas de pause déjeuner pendant le Ramadan : la durée permise suit."""
        self.ensure_one()
        if 'zkteco.attendance.break' not in self.env:
            return
        self.env['zkteco.attendance.break'].sudo().search([
            ('employee_id', '=', self.employee_id.id),
            ('date', '>=', self.date_from), ('date', '<=', self.date_to)])._refresh_allowed()

    def _closed_months(self):
        """« novembre 2026 » : mois de cet employé dont le bulletin est déjà validé.
        Il n'est pas modifié ; les RH doivent savoir pour qui régulariser."""
        self.ensure_one()
        periods = self.env['hr.dz.work.entry.engine'].sudo()._closed_periods(
            self.employee_id, self.date_from, self.date_to)
        months = dict.fromkeys(format_date(self.env, start, date_format='MMMM y') for start, _stop in periods)
        return ', '.join(months) or False
