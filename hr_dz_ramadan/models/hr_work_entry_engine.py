from odoo import models


class HrDzWorkEntryEngine(models.AbstractModel):
    """Le moteur demande l'horaire du jour ; la période de Ramadan qui le couvre répond."""
    _inherit = 'hr.dz.work.entry.engine'

    def _special_intervals(self, employee, calendar, day, usual):
        Period = self.env['hr.dz.ramadan.period']
        hours = Period._hours_on(employee, calendar, day)
        if hours:
            return Period._fit(usual, hours, day)
        return super()._special_intervals(employee, calendar, day, usual)

    def _special_flexible_hours(self, employee, calendar, day):
        """Horaires flexibles : ni retard ni absence, seule la durée attendue baisse."""
        Period = self.env['hr.dz.ramadan.period']
        hours = Period._hours_on(employee, calendar, day)
        if hours and calendar.hours_per_day:
            return min(calendar.hours_per_day, Period._slot_hours(hours))
        return super()._special_flexible_hours(employee, calendar, day)
