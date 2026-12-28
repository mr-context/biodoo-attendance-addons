{
    'name': 'Algérie - Horaires de Ramadan',
    'version': '19.0.1.2.0',
    'category': 'Human Resources/Attendances',
    'summary': "Horaire réduit pendant le Ramadan, le même pour tous ou un pour les hommes et un pour les femmes",
    'description': """
Horaires de Ramadan
===================

Une période par an (début, fin, plannings concernés, horaire). Un groupe
d'employés peut avoir le sien (gardiens, équipe du soir). Pendant ces dates
seulement, les retards, les départs anticipés, les absences, les heures
supplémentaires et la paie suivent cet horaire. Le lendemain de la fin,
l'horaire normal revient seul.

Les dates peuvent suivre l'annonce officielle, reçue par le bridge : premier jour du
Ramadan, puis Aïd, dont les jours fériés sont créés. Une date saisie par les RH
n'est jamais remplacée ; un écart leur est signalé.

Les plannings ne sont jamais modifiés : le moteur de prestations
(hr_dz_work_entry) demande à la période l'horaire du jour calculé.
    """,
    'author': 'MESSAOUDI ABDERRAOUF',
    'website': 'https://www.smoothtechnology.net',
    'license': 'LGPL-3',
    'depends': [
        'hr_dz_work_entry',
        'hr_dz_attendance_anomaly',
    ],
    'data': [
        'data/mail_activity_type_data.xml',
        'security/hr_dz_ramadan_security.xml',
        'security/ir.model.access.csv',
        'views/hr_dz_ramadan_templates.xml',
        'views/hr_dz_ramadan_views.xml',
        'views/resource_calendar_views.xml',
    ],
    'post_init_hook': 'post_init_hook',
    'installable': True,
    'application': False,
    'auto_install': False,
}
