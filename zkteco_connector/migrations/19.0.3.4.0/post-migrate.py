"""Note le rattrapage des oublis de sortie (D18), fait par l'étape de fin. Odoo enregistre chaque
module dès qu'il est prêt : si la mise à jour est coupée après celui-ci, l'étape de fin n'est
jamais rejouée. La tâche des 15 minutes le fait alors (D84)."""
from datetime import timedelta

from odoo import SUPERUSER_ID, api, fields


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    start = (fields.Date.today().replace(day=1) - timedelta(days=1)).replace(day=1)
    env['ir.config_parameter'].set_param('zkteco_connector.lost_exits_from', fields.Date.to_string(start))
