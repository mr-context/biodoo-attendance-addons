from odoo import SUPERUSER_ID, api

from odoo.addons.hr_dz_base.tools.sequences import share_between_companies


def migrate(cr, version):
    share_between_companies(api.Environment(cr, SUPERUSER_ID, {}), ['hr_dz_base.seq_hr_employee_matricule'])
