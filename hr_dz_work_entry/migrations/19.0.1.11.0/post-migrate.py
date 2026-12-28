"""Horaires restés en heure universelle : heure d'Alger. Les jours déjà calculés ne sont pas refaits."""
from odoo import SUPERUSER_ID, api

from odoo.addons.hr_dz_work_entry import _dz_companies


def migrate(cr, version):
    _dz_companies(api.Environment(cr, SUPERUSER_ID, {}))._dz_set_algiers_hours()
