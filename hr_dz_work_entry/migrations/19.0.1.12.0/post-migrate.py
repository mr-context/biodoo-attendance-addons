"""Plannings de nuit : moyenne de 8 h par jour pour une nuit de 22 h à 6 h, au lieu de 6 h 40."""
import logging

from odoo import SUPERUSER_ID, api
from odoo.tools import float_compare, float_round

_logger = logging.getLogger(__name__)


def _odoo_average(calendar):
    """Ce qu'Odoo calculait : la semaine divisée par les jours touchés."""
    touched = {(line.week_type, line.dayofweek) for line in calendar._get_global_attendances()}
    return calendar._get_hours_per_week() * (2 if calendar.two_weeks_calendar else 1) / len(touched) if touched else 0.0


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {'active_test': False})
    changed = env['resource.calendar']
    for calendar in env['resource.calendar'].search([
            ('flexible_hours', '=', False), ('attendance_ids.hour_to', '>=', 24)]):
        average = float_round(calendar._get_hours_per_day(), precision_digits=2)
        by_hand = float_compare(calendar.hours_per_day, _odoo_average(calendar), precision_digits=2)
        if not by_hand and float_compare(calendar.hours_per_day, average, precision_digits=2):
            _logger.info("Planning « %s » : %s h par jour au lieu de %s.", calendar.name, average, calendar.hours_per_day)
            calendar.hours_per_day = average
            changed |= calendar
    if changed:
        # Repos encore à prendre : les mêmes heures, en jours justes.
        env['hr.dz.recovery'].search([
            ('state', 'in', ('active', 'to_decide')),
            ('employee_id.version_ids.resource_calendar_id', 'in', changed.ids)])._ensure_allocation()
