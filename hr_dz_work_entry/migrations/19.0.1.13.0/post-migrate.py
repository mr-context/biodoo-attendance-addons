"""Équipes de nuit : reprend le réglage de l'ancien module hr_shift_crossday, et le retire."""
from odoo import SUPERUSER_ID, api

from odoo.addons.hr_dz_work_entry import _dz_adopt_crossday


def migrate(cr, version):
    _dz_adopt_crossday(api.Environment(cr, SUPERUSER_ID, {}))
