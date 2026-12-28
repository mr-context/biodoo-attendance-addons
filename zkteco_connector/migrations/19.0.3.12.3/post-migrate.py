"""Mise à jour 19.0.3.12.3 : rien n'est écrit sur une pointeuse qui n'a pas encore donné sa liste (D56).
Celles qui ne sont pas encore approuvées devront la donner ; les autres l'ont fait depuis longtemps."""


def migrate(cr, version):
    cr.execute("UPDATE zkteco_device SET users_awaited = TRUE "
               "WHERE state NOT IN ('approved', 'offline') AND users_awaited IS NOT TRUE")
