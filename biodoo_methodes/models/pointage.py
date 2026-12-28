# -*- coding: utf-8 -*-
"""Méthodes du POINTAGE (pointeuses ZKTeco) pour un employé : ce que les
pointeuses ont renvoyé (gabarits, photos, badges) et, au clic, les assistants
d'enrôlement de zkteco_connector, appelés tels quels."""
from odoo import models

from .methodes import GRIS, ORANGE, VERT

GROUPE_ENROLEMENT = 'zkteco_connector.group_zkteco_manager'


def _noms(devices):
    return ', '.join(devices.mapped('display_name'))


class HrEmployeePointage(models.Model):
    _inherit = 'hr.employee'

    def _biodoo_methodes_sources(self):
        entrees = super()._biodoo_methodes_sources()
        Device = self.env['zkteco.device'].sudo()
        if not Device.search_count([('device_kind', '=', 'ta'), ('state', 'in', ('approved', 'offline'))]):
            return entrees  # pas de pointeuse : rien du pointage
        peut = self.env.user.has_group(GROUPE_ENROLEMENT)

        def action(ident, label, icon):
            return [{'id': ident, 'label': label, 'icon': icon}] if peut else []

        badges = self.sudo().zkteco_device_user_ids.filtered(lambda u: u.device_id.device_kind == 'ta')
        gabarits = self.env['zkteco.device.biodata'].sudo().search([('employee_id', '=', self.id)])
        photos = self.env['zkteco.device.biophoto'].sudo().search([('employee_id', '=', self.id)])
        sans_pin = not self.zkteco_pin

        def entree(cle, state, detail, actions):
            entrees.append({'cle': cle, 'domaine': 'pointage', 'state': state, 'detail': detail,
                            'actions': actions})

        doigts = gabarits.filtered(lambda g: g.bio_type == '1')
        if doigts:
            entree('finger', VERT, "%d doigt(s) sur %s" % (len(set(doigts.mapped('finger_id'))),
                                                          _noms(doigts.device_user_id.device_id)),
                   action('pointage_fp', "Enrôler sur une pointeuse", 'fa-hand-pointer-o'))
        else:
            entree('finger', GRIS, "Pas de PIN de pointage" if sans_pin else "Aucune empreinte",
                   action('pointage_fp', "Enrôler sur une pointeuse", 'fa-hand-pointer-o'))

        visages = gabarits.filtered(lambda g: g.bio_type in ('2', '9'))
        if visages:
            entree('face', VERT, "Sur %s" % _noms(visages.device_user_id.device_id),
                   action('pointage_face', "Nouvelle photo pour les pointeuses", 'fa-camera'))
        elif photos:
            entree('face', ORANGE, "Photo envoyée, les pointeuses n'ont pas encore renvoyé leur gabarit",
                   action('pointage_face', "Nouvelle photo pour les pointeuses", 'fa-camera'))
        else:
            entree('face', GRIS, "Pas de PIN de pointage" if sans_pin else "Aucun visage",
                   action('pointage_face', "Photo pour les pointeuses", 'fa-camera'))

        paumes = gabarits.filtered(lambda g: g.bio_type in ('6', '8', '10'))
        if paumes:
            entree('palm', VERT, "Sur %s" % _noms(paumes.device_user_id.device_id), [])

        cartes = badges.filtered('card')
        if cartes:
            entree('card', VERT, "Badge %s" % ', '.join(sorted(set(cartes.mapped('card')))),
                   action('pointage_card', "Changer le badge des pointeuses", 'fa-id-card-o'))
        else:
            entree('card', GRIS, "Aucun badge", action('pointage_card', "Badge pour les pointeuses", 'fa-id-card-o'))
        return entrees

    def _biodoo_methode_action(self, action_id):
        if action_id == 'pointage_face':
            return self.action_zkteco_enroll_face()
        if action_id in ('pointage_fp', 'pointage_card'):
            act = self.action_zkteco_enroll()
            act['context'] = dict(act.get('context') or {},
                                  default_enroll_type='fp' if action_id == 'pointage_fp' else 'card')
            return act
        return super()._biodoo_methode_action(action_id)
