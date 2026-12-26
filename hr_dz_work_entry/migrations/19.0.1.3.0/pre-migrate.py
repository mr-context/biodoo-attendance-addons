"""Mise à jour 19.0.1.3.0 : un oubli de sortie n'est jamais une absence (D18).

Le réglage « Compter une absence si aucun segment n'est complet » disparaît : les
politiques qui l'employaient passent à « À trancher par les RH », où les heures
manquantes attendent leur décision."""


def migrate(cr, version):
    cr.execute("UPDATE hr_attendance_policy SET missing_punch_rule = 'hr' WHERE missing_punch_rule = 'absent'")
