# -*- coding: utf-8 -*-
"""Colonne des méthodes d'identification d'une personne.

Chaque module FOURNIT ses entrées en surchargeant `_biodoo_methodes_sources`
(appeler super() et ajouter) :

    {'cle': 'face', 'domaine': 'pointage', 'state': 'green'|'orange'|'grey',
     'detail': "texte de l'infobulle",
     'actions': [{'id': 'pointage_face', 'label': "Photo pour les pointeuses", 'icon': 'fa-camera'}]}

et EXÉCUTE ses actions en surchargeant `_biodoo_methode_action(action_id)` (renvoyer
une action Odoo, ou super()). La colonne fusionne par méthode : le meilleur état,
le détail de chaque domaine, toutes les actions. Une méthode qu'aucun module ne
fournit n'apparaît pas."""
from odoo import _, api, fields, models
from odoo.exceptions import UserError

VERT, ORANGE, GRIS = 'green', 'orange', 'grey'
RANG = {VERT: 0, ORANGE: 1, GRIS: 2}

# Ordre d'affichage, libellé et icône de chaque méthode.
METHODES = [
    ('qr', 'QR imprimé', 'fa-qrcode'),
    ('qr_dynamic', 'QR dynamique (application)', 'fa-mobile'),
    ('finger', 'Empreinte', 'fa-hand-pointer-o'),
    ('face', 'Visage', 'fa-user-circle-o'),
    ('palm', 'Paume', 'fa-hand-paper-o'),
    ('card', 'Carte sans contact', 'fa-id-card-o'),
]

DOMAINES = {'pointage': 'Pointage', 'acces': 'Accès'}


def fusionner(entrees):
    """Entrées des fournisseurs → une ligne par méthode, dans l'ordre de METHODES."""
    par_cle = {}
    for e in entrees:
        par_cle.setdefault(e['cle'], []).append(e)
    colonne = []
    for cle, label, icon in METHODES:
        liste = par_cle.get(cle)
        if not liste:
            continue
        plusieurs = len({e.get('domaine') for e in liste}) > 1
        details = [("%s : %s" % (DOMAINES.get(e.get('domaine'), e.get('domaine')), e['detail'])
                    if plusieurs else e['detail']) for e in liste if e.get('detail')]
        actions = []
        for e in liste:
            for a in e.get('actions') or []:
                actions.append(dict(a, label=("%s — %s" % (DOMAINES.get(e.get('domaine'), ''), a['label'])
                                              if plusieurs else a['label'])))
        colonne.append({
            'cle': cle, 'label': label, 'icon': icon,
            'state': min((e['state'] for e in liste), key=lambda s: RANG.get(s, 3)),
            'detail': '\n'.join(details), 'actions': actions,
        })
    return colonne


class BiodooMethodesMixin(models.AbstractModel):
    _name = 'biodoo.methodes.mixin'
    _description = "Méthodes d'identification d'une personne"

    biodoo_methodes = fields.Json(string="Méthodes d'identification", compute='_compute_biodoo_methodes')

    @api.depends_context('uid')
    def _compute_biodoo_methodes(self):
        for rec in self:
            rec.biodoo_methodes = fusionner(rec._biodoo_methodes_sources()) if rec.id else []

    def _biodoo_methodes_sources(self):
        """Entrées des fournisseurs (à étendre avec super())."""
        self.ensure_one()
        return []

    def _biodoo_methode_action(self, action_id):
        """Action Odoo pour `action_id`, ou None si aucun fournisseur ne la connaît."""
        return None

    def action_biodoo_methode(self, cle, action_id):
        """Clic sur une icône. Seules les actions proposées à cet utilisateur
        pour cette personne sont exécutables."""
        self.ensure_one()
        proposees = {a['id'] for m in fusionner(self._biodoo_methodes_sources()) if m['cle'] == cle
                     for a in m['actions']}
        if action_id not in proposees:
            raise UserError(_("Cette action n'est pas disponible."))
        return completer_action(self._biodoo_methode_action(action_id))


def completer_action(action):
    """Une action renvoyée à un appel direct (pas à un bouton) doit porter ses
    vues : le client web ne les déduit pas de view_mode."""
    if not action:
        return False
    if action.get('type') == 'ir.actions.act_window' and not action.get('views'):
        action = dict(action, views=[(False, mode.strip()) for mode in
                                     (action.get('view_mode') or 'form').split(',')])
    return action


class HrEmployee(models.Model):
    _name = 'hr.employee'
    _inherit = ['hr.employee', 'biodoo.methodes.mixin']


class ResPartner(models.Model):
    _name = 'res.partner'
    _inherit = ['res.partner', 'biodoo.methodes.mixin']
