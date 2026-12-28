"""
Jours à refaire parce que l'horaire prévu a changé après coup : jour férié saisi en
retard, période de Ramadan (hr_dz_ramadan). Une ligne par employé.

Un petit effectif est refait tout de suite, un grand en arrière-plan. Chaque
employé est traité à part : une erreur n'arrête pas les autres et reste
affichée. Le calcul lui-même est celui du moteur (schedule_changed) ; rien
n'est recalculé ici.
"""
import logging
from datetime import timedelta

import pytz

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.service.model import PG_CONCURRENCY_EXCEPTIONS_TO_RETRY
from odoo.tools import format_date

from .hr_work_entry_engine import DEFAULT_TZ

_logger = logging.getLogger(__name__)

# Employés par tranche : environ 0,25 s par journée pointée, soit une demi-minute pour
# un Ramadan entier. Une tranche doit finir bien avant la limite de temps du serveur.
CHUNK = 5


class HrDzDayRefresh(models.Model):
    _name = 'hr.dz.day.refresh'
    _description = 'Jours à recalculer'
    _order = 'state desc, id desc'

    # Journées (employés × jours) refaites tout de suite, soit une quinzaine de secondes.
    # Au-delà, l'enregistrement n'attend pas la fin du calcul.
    IMMEDIATE_LIMIT = 80

    employee_id = fields.Many2one('hr.employee', string='Employé', required=True, index=True, ondelete='cascade')
    company_id = fields.Many2one(related='employee_id.company_id', store=True, index=True, string='Société')
    reason = fields.Char(string='Motif', readonly=True)
    date_from = fields.Date(string='Du', required=True)
    date_to = fields.Date(string='Au', required=True)
    evening = fields.Boolean(help="L'horaire passe minuit, ou le passait : les pointages bruts sont réappariés.")
    state = fields.Selection([
        ('error', 'En erreur'), ('done', 'Fait'), ('todo', 'À faire'),
    ], string='État', default='todo', required=True, index=True)
    error = fields.Char(string='Erreur', readonly=True)
    closed_months = fields.Char(string='Bulletins déjà validés', readonly=True)

    @api.model
    def _last_day(self, version, today):
        """Dernier jour déjà calculé : aujourd'hui, ou plus loin pour qui est dispensé
        de pointage (ses prestations sont créées d'avance)."""
        if version.work_entry_source != 'attendance' and version.date_generated_to:
            return max(today, version.date_generated_to.date())
        return today

    @api.model
    def _add_holiday(self, company, calendar, start, stop, name):
        """Les employés suivis par ce férié (bornes en heure universelle), pour les jours
        déjà calculés. Refaire un jour de trop est sans effet : le débordement d'une heure
        sur le jour voisin n'est donc pas traité à part."""
        engine, today = self.env['hr.dz.work.entry.engine'], fields.Date.context_today(self)
        tz = pytz.timezone(DEFAULT_TZ)
        first = engine._local_date(start, tz)
        last = engine._local_date(max(start, stop - timedelta(seconds=1)), tz)
        lines = self.browse()
        for employee in self.env['hr.employee'].sudo().with_context(active_test=False).search(
                ([('company_id', '=', company.id)] if company else [])
                + ([('version_ids.resource_calendar_id', '=', calendar.id)] if calendar else [])):
            version = employee._get_version(first)
            until = min(last, self._last_day(version, today)) if version else last
            if first <= until and any(
                    v.contract_date_start and v.contract_date_start <= until
                    and (not v.contract_date_end or v.contract_date_end >= first) for v in employee.version_ids):
                lines |= self._add_days(employee, first, until, _("Jour férié : %s", name or ''))
        return lines

    @api.model
    def _add_days(self, employee, date_from, date_to, reason):
        line = self.search([
            ('employee_id', '=', employee.id), ('state', '=', 'todo'), ('reason', '=', reason),
            ('date_from', '<=', date_to), ('date_to', '>=', date_from)], limit=1)
        if line:        # pas encore refait : les jours s'ajoutent
            line.write({'date_from': min(date_from, line.date_from), 'date_to': max(date_to, line.date_to)})
            return line
        return self.create({
            'employee_id': employee.id, 'date_from': date_from, 'date_to': date_to, 'reason': reason})

    @api.model
    def _start(self, lines):
        if not lines:
            return
        if sum((line.date_to - line.date_from).days + 1 for line in lines) <= self.IMMEDIATE_LIMIT:
            lines.process()
        else:
            self.env.ref('hr_dz_work_entry.ir_cron_day_refresh').sudo()._trigger()

    def action_retry(self):
        self.check_access('read')
        lines = self.sudo()
        lines.write({'state': 'todo', 'error': False})
        lines._start(lines)

    # ── Traitement ───────────────────────────────────────────────────────────

    def process(self):
        engine, later = self.env['hr.dz.work.entry.engine'], self.browse()
        for line in self:
            try:
                with self.env.cr.savepoint():
                    if line.evening:
                        line._pair_raw_punches()
                    engine.schedule_changed(line.employee_id, line.date_from, line.date_to)
                    line._update_breaks()
                    line.write({'state': 'done', 'error': False, 'closed_months': line._closed_months()})
            except PG_CONCURRENCY_EXCEPTIONS_TO_RETRY as exc:
                # Passager (des pointages arrivent au même moment) : la ligne reste à faire.
                _logger.info("Horaire changé après coup — %s sera repris : %s", line.employee_id.name,
                             type(exc).__name__)
                later |= line
            except Exception as exc:  # biodoo: except-ok erreur affichée sur la ligne et journalisée
                _logger.exception("Horaire changé après coup — recalcul impossible pour %s (%s → %s)",
                                  line.employee_id.name, line.date_from, line.date_to)
                line.write({'state': 'error', 'error': exc.args[0] if isinstance(exc, UserError) else _(
                    "Erreur technique (%s) : voir le journal du serveur.", type(exc).__name__)})
        if later:
            self.env.ref('hr_dz_work_entry.ir_cron_day_refresh').sudo()._trigger()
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
        """La pause permise suit l'horaire du jour (aucune pendant le Ramadan)."""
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
