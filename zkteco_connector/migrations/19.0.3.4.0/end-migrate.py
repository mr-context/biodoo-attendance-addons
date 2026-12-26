"""Mise à jour 19.0.3.4.0 : les oublis de sortie retrouvent leur présence (D18).

Le moteur effaçait la présence d'une journée sans sortie dès le pointage suivant : la
journée devenait une absence. Les pointages bruts sont toujours là : les journées
concernées sont reconstruites depuis le 1er du mois précédent, la période que le calcul
de nuit des prestations revoit de toute façon. Une paie validée n'est jamais modifiée.

En « end » : tous les modules sont chargés, donc les anomalies, les prestations et la
paie suivent comme pour un pointage reçu normalement."""
from datetime import timedelta

from odoo import SUPERUSER_ID, api, fields


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    today = fields.Date.today()
    start = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
    env['zkteco.device.attlog'].search([
        ('state', '=', 'anomaly'), ('attendance_id', '=', False),
        ('employee_id', '!=', False), ('timestamp', '>=', start)])._resolve_days_for_logs()
