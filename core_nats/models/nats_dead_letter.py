"""Messages NATS mis à l'écart : malformés, ou en échec après plusieurs essais.

Au lieu de boucler sans fin (et de bloquer les suivants), un message qui ne
passe pas est rangé ici. L'administrateur voit pourquoi, corrige la cause
(PIN non rattaché, pointeuse non approuvée…) puis le relance.
"""
import json
import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class NatsDeadLetter(models.Model):
    _name = 'nats.dead.letter'
    _description = 'Message NATS en échec'
    _order = 'create_date desc, id desc'

    subject = fields.Char(string='Sujet', required=True, readonly=True, index=True)
    payload = fields.Text(string='Contenu', readonly=True)
    reason = fields.Char(string='Raison', readonly=True)
    deliveries = fields.Integer(string='Essais', readonly=True)
    state = fields.Selection([
        ('new', 'À traiter'), ('replayed', 'Relancé avec succès'), ('ignored', 'Ignoré'),
    ], string='État', default='new', required=True, index=True)
    last_error = fields.Char(string='Dernière erreur au relancement', readonly=True)

    @api.model
    def _set_aside(self, subject, payload, reason, deliveries):
        """Range un message. Le même, reçu de nouveau (la pointeuse renvoie ce qu'elle garde),
        n'y est pas deux fois ; un état remplace le précédent."""
        from odoo.addons.core_nats.services.nats_service import _handler_registry, nats_subject_matches
        # PostgreSQL refuse l'octet nul.
        payload, reason = payload.replace('\x00', '\ufffd')[:100000], reason.replace('\x00', '\ufffd')[:500]
        is_state = any(
            nats_subject_matches(pattern, subject)
            for name in list(_handler_registry) if name in self.env
            for pattern in self.env[name]._nats_state_subjects)
        known = self.search([('subject', '=', subject), ('state', '=', 'new')]
                            + ([] if is_state else [('payload', '=', payload)]), limit=1)
        if known:
            known.write({'payload': payload, 'reason': reason, 'deliveries': known.deliveries + deliveries})
            return known
        return self.create({'subject': subject, 'payload': payload, 'reason': reason, 'deliveries': deliveries})

    def action_replay(self):
        """Relance le traitement du message dans Odoo (après correction de la cause)."""
        from odoo.addons.core_nats.services.nats_service import (
            _PG_RETRY_ERRORS, _handler_registry, error_text, nats_subject_matches)
        for letter in self.filtered(lambda l: l.state == 'new'):
            try:
                payload = json.loads(letter.payload or '{}')
            except ValueError:
                letter.last_error = _('Contenu illisible : ne peut pas être relancé.')
                continue
            models_ = [model for model, subjects in list(_handler_registry.items()) if model in self.env
                       and any(nats_subject_matches(pattern, letter.subject) for pattern in subjects)]
            if not models_:
                letter.last_error = _('Aucun traitement ne correspond à ce sujet.')
                continue
            try:
                with self.env.cr.savepoint():
                    for model in models_:
                        reason = self.env[model]._nats_validate(letter.subject, payload)
                        if reason:
                            raise UserError(reason)
                        self.env[model].sudo().with_context(nats_replay=True).handle_nats_event(letter.subject, payload)
            except _PG_RETRY_ERRORS:
                raise       # Odoo refait la demande tout seul
            except Exception as exc:  # biodoo: except-ok erreur affichée sur le message, qui reste à traiter
                _logger.warning("NATS : relance de '%s' en échec", letter.subject, exc_info=True)
                letter.last_error = error_text(exc)
                continue
            letter.write({'state': 'replayed', 'last_error': False})

    def action_ignore(self):
        self.write({'state': 'ignored'})
