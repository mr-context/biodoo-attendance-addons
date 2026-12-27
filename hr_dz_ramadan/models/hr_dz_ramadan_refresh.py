"""Jours à refaire quand une période de Ramadan change : qui, et quels jours. Le
traitement est commun à tous les horaires changés après coup (hr.dz.day.refresh)."""
from odoo import api, fields, models


class HrDzDayRefresh(models.Model):
    _inherit = 'hr.dz.day.refresh'

    period_id = fields.Many2one('hr.dz.ramadan.period', string='Période', index=True, ondelete='set null')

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
                last = self._last_day(version, today)
                mine = {slot[1 if woman else 0] for slot in slots}
                if day > last or (len(slots) == 2 and len(mine) == 1):
                    continue
                days.append(day)
                evening = evening or any(stop <= start or stop == 24 for start, stop in mine)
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
