"""Numérotations livrées, communes à toutes les sociétés.

Une séquence créée sans société prend celle de l'installation : les autres sociétés
n'en trouvaient aucune et tous leurs numéros étaient identiques.
"""
import logging

_logger = logging.getLogger(__name__)


def share_between_companies(env, xmlids):
    """Rend communes les séquences livrées des bases déjà installées.

    Le compteur, le préfixe et la numérotation de la première société ne changent pas.
    Une séquence de même code propre à une société garde la priorité. Si la société de
    la séquence livrée en a une deuxième, rien ne change : la rendre commune ferait
    passer cette société sur l'autre compteur.
    """
    for xmlid in xmlids:
        sequence = env.ref(xmlid, raise_if_not_found=False)
        if not sequence or not sequence.company_id:
            continue
        if env['ir.sequence'].sudo().search_count([
                ('code', '=', sequence.code), ('id', '!=', sequence.id),
                ('company_id', 'in', (sequence.company_id.id, False))], limit=1):
            _logger.warning("Séquence %s non partagée : une autre porte le même code (%s).", xmlid, sequence.code)
            continue
        sequence.sudo().company_id = False
