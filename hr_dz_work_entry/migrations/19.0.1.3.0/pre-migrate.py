"""Mise à jour 19.0.1.3.0 : un oubli de sortie n'est jamais une absence (D18).

Le réglage « Compter une absence si aucun segment n'est complet » disparaît : les
politiques qui l'employaient passent à « À trancher par les RH », où les heures
manquantes attendent leur décision."""
from odoo.tools.sql import column_exists


def migrate(cr, version):
    # Avant la 19.0.1.1.0, les politiques de présence n'existaient pas : rien à reprendre.
    if not column_exists(cr, 'hr_attendance_policy', 'missing_punch_rule'):
        return
    cr.execute("UPDATE hr_attendance_policy SET missing_punch_rule = 'hr' WHERE missing_punch_rule = 'absent'")
