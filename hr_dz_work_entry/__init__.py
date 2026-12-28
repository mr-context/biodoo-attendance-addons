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


def post_init_hook(env):
    _dz_setup(env)
    _dz_companies(env)._dz_set_algiers_hours()
