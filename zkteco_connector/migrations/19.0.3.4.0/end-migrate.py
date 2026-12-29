"""Mise à jour 19.0.3.4.0 : les oublis de sortie retrouvent leur présence (D18).

Le moteur effaçait la présence d'une journée sans sortie dès le pointage suivant : la
journée devenait une absence. Les pointages bruts sont toujours là : les journées
concernées sont reconstruites depuis le 1er du mois précédent, la période que le calcul
de nuit des prestations revoit de toute façon. Une paie validée n'est jamais modifiée.

En « end » : tous les modules sont chargés, donc les anomalies, les prestations et la
paie suivent comme pour un pointage reçu normalement."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    api.Environment(cr, SUPERUSER_ID, {})['zkteco.device.attlog']._rebuild_lost_exits()
