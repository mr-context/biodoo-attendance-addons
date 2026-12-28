from odoo.tools.sql import column_exists

from . import models
from . import wizard


def _dz_setup(env):
    """Politique de présence par défaut pour chaque société ; règles d'heures
    supplémentaires algériennes à la place des règles par défaut d'Odoo (taux 1),
    pour que les heures supplémentaires restent majorées."""
    env['res.company'].search([])._dz_ensure_attendance_policy()
    env['hr.version']._dz_adopt_dz_overtime_ruleset()


def _dz_companies(env):
    return env['res.company'].with_context(active_test=False).search([])


def _dz_adopt_crossday(env):
    """L'ancien module « HR Shift Cross-Day » faisait la même chose : son réglage est repris,
    puis il est désinstallé (sinon, deux boutons et deux colonnes « Heure fin »)."""
    old = env['ir.module.module'].search([('name', '=', 'hr_shift_crossday'), ('state', 'in', ('installed', 'to upgrade'))])
    if not old:
        return
    env['resource.calendar'].flush_model()
    if column_exists(env.cr, 'resource_calendar', 'is_crossday'):
        env.cr.execute("UPDATE resource_calendar SET dz_night_shift = TRUE WHERE is_crossday")
        env['resource.calendar'].invalidate_model(['dz_night_shift'])
    if not old.downstream_dependencies():
        old.button_uninstall()


def post_init_hook(env):
    _dz_adopt_crossday(env)
    _dz_setup(env)
    _dz_companies(env)._dz_set_algiers_hours()
