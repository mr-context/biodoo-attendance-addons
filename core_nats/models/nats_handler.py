# -*- coding: utf-8 -*-
"""
nats.handler — AbstractModel that connector modules inherit.

Usage in a connector module:

    class MyConnectorHandler(models.AbstractModel):
        _name = 'my.connector.handler'
        _inherit = 'nats.handler'
        _nats_subjects = ['my.connector.event']

        @api.model
        def handle_nats_event(self, subject, payload):
            # business logic here
            pass

The _register_hook auto-registers the model into the NATS handler registry.
The service picks it up at startup (or immediately if already running).
"""
import json
import logging

from odoo import api, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class NatsHandler(models.AbstractModel):
    _name = 'nats.handler'
    _description = 'NATS Event Handler'

    # Override in subclasses: list of NATS subjects to subscribe to.
    _nats_subjects: list[str] = []

    # Champs obligatoires par sujet : {motif de sujet: {champ: type ou tuple}}.
    # Un message qui ne les a pas est mis à l'écart (« Messages en échec »)
    # au lieu d'être rejoué indéfiniment.
    _nats_schema: dict = {}

    # Sujets qui donnent un état (battement, présence) : seul le dernier message compte.
    # En échec, il remplace le précédent dans « Messages en échec » au lieu de s'y ajouter
    # à chaque battement.
    _nats_state_subjects: list[str] = []

    # Questions avec réponse : {sujet: nom de méthode}. La méthode reçoit
    # (subject, payload) et rend un dict, envoyé en réponse (requête-réponse NATS,
    # hors JetStream). Exemple : biodoo_access décide d'un passage demandé par un
    # terminal en identification à distance.
    _nats_responders: dict = {}

    @api.model
    def _nats_validate(self, subject: str, payload) -> str | None:
        """→ None si le message est exploitable, sinon la raison du refus."""
        if not isinstance(payload, dict):
            return 'Message non structuré (objet JSON attendu)'
        from odoo.addons.core_nats.services.nats_service import nats_subject_matches
        for pattern, required in self._nats_schema.items():
            if not nats_subject_matches(pattern, subject):
                continue
            for name, kind in required.items():
                if name not in payload or payload[name] in (None, ''):
                    return 'Champ obligatoire manquant : %s' % name
                if not isinstance(payload[name], kind):
                    return 'Champ %s de type inattendu (%s)' % (name, type(payload[name]).__name__)
        return None

    @api.model
    def _register_hook(self):
        super()._register_hook()
        if self._name == 'nats.handler':
            return
        from odoo.addons.core_nats.services.nats_service import register_handler_subject, register_responder
        for subject, method in (getattr(self, '_nats_responders', None) or {}).items():
            register_responder(subject, self._name, method)
        subjects = getattr(self, '_nats_subjects', [])
        if not subjects:
            return
        register_handler_subject(self._name, subjects)

    @api.model
    def _nats_set_aside(self, subject: str, payload: dict, reason: str):
        """Pour un traitement qui garde ce qu'il a déjà fait (le pointage brut) alors que la
        suite a échoué : le message va dans « Messages en échec », enregistré avec ce qui est gardé.
        Relancé depuis cet écran, il y reste."""
        if self.env.context.get('nats_replay'):
            raise UserError(reason)
        self.env['nats.dead.letter'].sudo()._set_aside(subject, json.dumps(payload), reason, 1)

    @api.model
    def handle_nats_event(self, subject: str, payload: dict):
        """Dispatch entry point — override in each concrete handler."""
        _logger.warning(
            f"handle_nats_event not implemented in {self._name} (subject='{subject}')"
        )
