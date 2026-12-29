import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Contrats dont l'ancien chiffre n'est pas celui du planning : les RH choisissent."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    env['hr.version'].search(['|', ('dz_days_before', '!=', 0), ('dz_hours_before', '!=', 0)])._dz_flag_old_numbers()
    count = env['hr.version'].search_count([('dz_month_review', '=', 'to_check')])
    if count:
        _logger.info("%s contrat(s) à vérifier : Employés → Configuration → Algérie → Jours et heures à vérifier.", count)
