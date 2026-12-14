# -*- coding: utf-8 -*-
{
    'name': "Méthodes d'identification",
    'version': '19.0.1.0.0',
    'category': 'Human Resources/Attendances',
    'summary': "Colonne cliquable des méthodes d'identification (visage, empreinte, carte…) d'une personne",
    'description': """
Une colonne d'icônes sur les cartes (employés, contacts, membres) : une pastille
par méthode — verte quand un terminal l'a acceptée, orange en attente ou refusée,
grise sinon — et, au clic, l'enrôlement de cette méthode.

Chaque module fournit ses méthodes : le pointage (pointeuses ZKTeco) ici même,
le contrôle d'accès dans biodoo_access. Chacun vit sans l'autre ; installés
ensemble, la colonne les réunit.
""",
    'author': 'MESSAOUDI ABDERRAOUF',
    'website': 'https://www.smoothtechnology.net',
    'license': 'OPL-1',
    'depends': ['zkteco_connector'],
    'data': [
        'views/employee_views.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'biodoo_methodes/static/src/**/*',
        ],
    },
    'auto_install': True,
    'installable': True,
}
