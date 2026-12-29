# -*- coding: utf-8 -*-
"""Terminaux de contrôle d'accès (A&C, protocole Security PUSH) vus par le bridge.

Le bridge annonce un terminal A&C sur zkteco.ac.device.<sn> : à son
enregistrement (modèle, firmware, IP), à l'envoi de ses options (adresse MAC =
identité de licence) puis, à intervalle régulier, comme battement de présence.
La fiche est la même que celle d'une pointeuse (zkteco.device), avec
device_kind='ac' : même approbation, même place de licence, mais aucune
commande de pointeuse ne lui est jamais envoyée.

Les passages et l'état des portes (zkteco.ac.access / zkteco.ac.door) seront
traités avec le pilotage des portes.
"""
import logging

from odoo import api, models

_logger = logging.getLogger(__name__)


class ZktecoAcHandler(models.AbstractModel):
    _name = 'zkteco.ac.handler'
    _inherit = 'nats.handler'
    _description = 'ZKTeco A&C NATS Handler'

    # Pas de champ obligatoire : les bridges antérieurs au 29/11/2026 publiaient
    # la fiche sans SerialNumber — le numéro de série se lit alors dans le sujet.
    _nats_schema = {}

    _nats_subjects = [
        'zkteco.ac.device.>',
        'zkteco.ac.presence.>',
    ]

    _nats_state_subjects = _nats_subjects

    @api.model
    def handle_nats_event(self, subject: str, payload: dict):
        if '.device.' in subject:
            self._process_device_event(subject, payload)
        elif '.presence.' in subject:
            self._process_presence(subject, payload)

    @api.model
    def _process_presence(self, subject: str, payload: dict):
        sn = (payload.get('SerialNumber') or subject.rsplit('.', 1)[-1] or '').strip()
        if sn:
            self.env['zkteco.device']._apply_presence(sn, bool(payload.get('Online')), payload.get('At'))

    @api.model
    def _process_device_event(self, subject: str, payload: dict):
        sn = (payload.get('SerialNumber') or subject.rsplit('.', 1)[-1] or '').strip()
        if not sn:
            return
        device = self.env['zkteco.device']._upsert_device(sn, info=payload, kind='ac')
        _logger.debug("[zkteco_ac] terminal %s (%s)", sn, device.state)
