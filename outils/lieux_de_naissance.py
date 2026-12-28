"""Liste les fiches dont le lieu de naissance imprimé n'est pas la commune choisie (D58).

Avant cette correction, changer la commune de naissance laissait l'ancien lieu, imprimé sur
l'attestation, le certificat de travail, le contrat et l'ATS. La mise à jour ne corrige rien
seule : un lieu tapé à la main (né à l'étranger, lieu plus précis) ressemble à un oubli.

LECTURE SEULE : rien n'est modifié. Pour corriger une fiche, videz son lieu de naissance, puis
choisissez de nouveau la commune.

    À VÉRIFIER D'ABORD   le lieu est le nom d'une autre commune connue : sans doute l'ancienne
    PEUT-ÊTRE VOULU      le lieu n'est pas une commune connue : sans doute tapé à la main

À lancer avec le shell d'Odoo, depuis odooVx/odoo19 :

    .venv/bin/python odoo-bin shell -c odoo.conf -d MA_BASE --no-http \\
        < biodoo_attendance/outils/lieux_de_naissance.py
"""


def lister(env):
    """[(à vérifier d'abord, employé)]"""
    employees = env['hr.employee'].sudo().with_context(active_test=False).search([
        ('commune_naissance_id', '!=', False), ('place_of_birth', '!=', False)])
    cities = set(env['res.city'].sudo().search([]).mapped('name'))
    return [(employee.place_of_birth in cities, employee) for employee in employees
            if employee.place_of_birth != employee.commune_naissance_id.name]


def afficher(env):
    found = lister(env)
    for title, first in (("À VÉRIFIER D'ABORD", True), ('PEUT-ÊTRE VOULU', False)):
        lines = [employee for known, employee in found if known == first]
        print('\n%s : %d fiche(s)' % (title, len(lines)))
        for e in sorted(lines, key=lambda e: (e.company_id.name, e.name)):
            print('  %s | %s %s | imprimé : %s | commune : %s' % (
                e.company_id.name, e.matricule or '-', e.name, e.place_of_birth, e.commune_naissance_id.name))


if 'env' in globals():
    afficher(env)  # noqa: F821 (fourni par le shell d'Odoo)
