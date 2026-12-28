"""Jours à refaire quand une période de Ramadan change : qui, et quels jours. Le
traitement est commun à tous les horaires changés après coup (hr.dz.day.refresh)."""
from datetime import timedelta

from odoo import api, fields, models


class HrDzDayRefresh(models.Model):
    _inherit = 'hr.dz.day.refresh'

    period_id = fields.Many2one('hr.dz.ramadan.period', string='Période', index=True, ondelete='set null')

    @api.model
    def _enqueue(self, period, before, after):
        """Employés dont l'horaire change, entrants ET sortants. `before` et `after` : ce que
        la période imposait et ce qu'elle impose (Footprint), ou None."""
        effects = [effect for effect in (before, after) if effect]
        today = fields.Date.context_today(self)
        lines = self.browse()
        for employee in self.env['hr.employee'].sudo().with_context(active_test=False).search([
                ('company_id', 'in', [effect.company_id for effect in effects]),
                '|', ('version_ids.resource_calendar_id', 'in', [c for e in effects for c in e.calendars]),
                ('id', 'in', [e for effect in effects for e in effect.employees])]):
            days, evening = self._days_of(employee, before, after, today)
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
                effect = period._footprint()
                days, evening = self._days_of(employee, effect, effect, today, sex_changed=True)
                if days:
                    lines |= self._add(period, employee, min(days), max(days), evening)
        self._start(lines)

    @api.model
    def _days_of(self, employee, before, after, today, sex_changed=False):
        """Jours de cet employé dont l'horaire change : passés, et à venir s'il est
        dispensé de pointage (ses prestations sont créées d'avance)."""
        versions = employee.version_ids.sorted('date_version', reverse=True)
        woman = employee.sex == 'female'
        concerned = {effect.date_from + timedelta(days=n) for effect in (before, after) if effect
                     for n in range((effect.date_to - effect.date_from).days + 1)}
        days, evening = [], False
        for day in concerned:
            version = next((v for v in versions if v.date_version <= day), versions[-1])
            if day > self._last_day(version, today):
                continue
            old = before and before.hours(employee, version, day, woman != sex_changed)
            new = after and after.hours(employee, version, day, woman)
            if old != new:
                days.append(day)
                evening = evening or any(slot and (slot[1] <= slot[0] or slot[1] == 24) for slot in (old, new))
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
        return self.create(dict(vals, period_id=period.id, employee_id=employee.id, reason=period.name))
