# -*- coding: utf-8 -*-
import logging
import re
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# Effacer les pointages exige de les avoir relus : depuis moins d'une heure, et
# sur 30 jours (le rattrapage automatique de 3 jours ne suffit pas).
RELECTURE_VALABLE = timedelta(hours=1)
RELECTURE_JOURS = 30
TOUT_L_HISTORIQUE = 20 * 365

# Alertes du bridge qui veulent dire : des pointages ne sont pas arrivés.
ALERTES_BLOQUANTES = ('disque_plein', 'bus_bloque', 'mis_de_cote', 'pointage_illisible')


class ZktecoWipeWizard(models.TransientModel):
    _name = 'zkteco.wipe.wizard'
    _description = 'Vider le device ZKTeco'

    device_id     = fields.Many2one('zkteco.device', required=True, readonly=True)
    device_serial = fields.Char(related='device_id.serial_number', readonly=True)
    device_name   = fields.Char(related='device_id.device_name',   readonly=True)
    device_ip     = fields.Char(related='device_id.ip_address',    readonly=True)

    confirmation  = fields.Char(string='Tapez le N° Série pour confirmer')

    is_confirmed  = fields.Boolean(compute='_compute_confirmed')

    @api.depends('confirmation', 'device_serial')
    def _compute_confirmed(self):
        for w in self:
            w.is_confirmed = bool(
                w.confirmation and w.confirmation.strip() == w.device_serial
            )

    # ── effacement des pointages (vue view_zkteco_clear_logs_wizard_form) ──
    #
    # La réponse « OK » de la pointeuse à une relecture ne prouve pas qu'Odoo a ses
    # pointages : elle dit seulement qu'elle les a envoyés. Trois contrôles
    # indépendants, donc : le bridge a tout accepté pendant la relecture (sinon il
    # rend -9998), il est en état d'en recevoir, et Odoo en compte au moins autant
    # que la pointeuse. Limite : si les pointages ont été effacés sur la pointeuse
    # elle-même, Odoo l'ignore et son compte est trop grand ; restent les deux
    # premiers contrôles, sur 30 jours.

    pointages_device = fields.Integer(compute='_compute_pointages')
    pointages_odoo = fields.Integer(compute='_compute_pointages')
    manquants = fields.Integer(compute='_compute_pointages')
    compte_connu = fields.Boolean(compute='_compute_pointages')
    relecture_le = fields.Datetime(compute='_compute_pointages')
    accepte_perte = fields.Boolean(string='Effacer quand même')

    @api.depends('device_id')
    def _compute_pointages(self):
        for w in self:
            device = w.device_id
            relecture = w._derniere_relecture()
            w.relecture_le = relecture.result_at
            # Selon le firmware, le compte est dans l'un ou dans l'autre.
            w.pointages_device = max(device.attlog_count, device.transaction_count)
            w.pointages_odoo = w._compter_dans_odoo()
            w.compte_connu = bool(relecture and w.pointages_device and w._derniere_commande(
                'INFO', [('result_at', '>=', relecture.requested_at or relecture.result_at)]))
            w.manquants = max(0, w.pointages_device - w.pointages_odoo)

    def _derniere_commande(self, cmd, domaine=()):
        """Un code de retour positif est un succès : certains firmwares rendent le
        nombre d'enregistrements."""
        self.ensure_one()
        return self.env['zkteco.device.cmd.log'].sudo().search([
            ('device_id', '=', self.device_id.id), ('cmd', '=like', cmd),
            ('state', 'in', ('ok', 'error')), ('return_code', '>=', 0), *domaine],
            order='result_at desc')

    def _derniere_relecture(self):
        """La dernière relecture complète réussie, si elle est encore valable."""
        now = fields.Datetime.now()
        # Un jour de marge : la plage est exprimée à l'heure de la pointeuse.
        debut_max = (now - timedelta(days=RELECTURE_JOURS - 1)).strftime('%Y-%m-%d')

        def complete(commande):
            debut = re.match(r'QUERY_ATTLOG START=(\d{4}-\d{2}-\d{2})', commande.cmd)
            return debut and debut.group(1) <= debut_max

        return self._derniere_commande(
            'QUERY_ATTLOG START=%', [('result_at', '>=', now - RELECTURE_VALABLE)]).filtered(complete)[:1]

    def _compter_dans_odoo(self):
        """Pointages reçus de cette pointeuse depuis son dernier effacement : les
        plus anciens n'y sont plus, les compter masquerait ceux qui manquent."""
        domaine = [('device_id', '=', self.device_id.id), ('source', '=', 'device')]
        effacement = self._derniere_commande('CLEAR LOG')[:1]
        if effacement:
            domaine.append(('timestamp', '>', effacement.result_at))
        return self.env['zkteco.device.attlog'].sudo().search_count(domaine)

    def _verifier_bridge(self):
        """Refuse si le bridge n'est pas, maintenant, en état de recevoir les
        pointages de cette pointeuse."""
        from odoo.addons.core_nats.services.nats_service import get_service
        svc = get_service()
        statut = svc.request_sync('zkteco.ta.bridge.status', b'', timeout=3.0) if svc and svc.is_running else None
        if not isinstance(statut, dict):
            raise UserError(_("Le bridge ne répond pas : impossible de savoir s'il a reçu les pointages. "
                              "Vérifiez qu'il est démarré, puis recommencez."))
        if not statut.get('active'):
            raise UserError(_("La licence du bridge est inactive : il refuse les pointages, qui restent dans la "
                              "pointeuse. Les effacer les ferait perdre."))
        if not isinstance(statut.get('alertes'), list):
            raise UserError(_("Le bridge n'est pas à jour : il ne sait pas dire s'il lui manque des pointages. "
                              "Mettez-le à jour avant d'effacer."))
        for alerte in statut['alertes']:
            if (isinstance(alerte, dict) and alerte.get('code') in ALERTES_BLOQUANTES
                    and alerte.get('sn') in (None, '', self.device_id.serial_number)):
                raise UserError(_("Des pointages ne sont pas arrivés jusqu'à Odoo : %s",
                                  alerte.get('message') or alerte['code']))

    def action_relire_pointages(self, jours=RELECTURE_JOURS):
        """Relire, puis demander à la pointeuse combien elle en contient."""
        self.ensure_one()
        device = self.device_id
        device._send_command(device._cmd_query_attlog(jours))
        device._send_command('INFO')
        return device._notif(_('Pointages demandés'), _(
            "%s renvoie ses pointages. Rouvrez cette fenêtre une fois les commandes « OK ».", device.display_name))

    def action_relire_tout(self):
        return self.action_relire_pointages(TOUT_L_HISTORIQUE)

    def action_effacer_pointages(self):
        self.ensure_one()
        device = self.device_id
        if (self.confirmation or '').strip() != device.serial_number:
            raise UserError(_("Le N° Série saisi ne correspond pas."))
        if device.state != 'approved':
            raise UserError(_("La pointeuse n'est pas en ligne : l'ordre partirait plus tard et effacerait "
                              "des pointages qu'Odoo n'a pas encore reçus."))
        if not self._derniere_relecture():
            raise UserError(_("Relisez d'abord les pointages. Attendez que la commande soit « OK », puis effacez "
                              "dans l'heure. Si elle finit en erreur, une partie n'est pas arrivée."))
        self._verifier_bridge()
        if not self.accepte_perte:
            if not self.compte_connu:
                raise UserError(_("La pointeuse n'a pas dit combien de pointages elle contient depuis la relecture : "
                                  "impossible de comparer son compte à celui d'Odoo. Relisez-les encore une fois, ou "
                                  "cochez « Effacer quand même »."))
            if self.manquants:
                raise UserError(_("Il manque %(manquants)s pointage(s) dans Odoo : la pointeuse en contient "
                                  "%(device)s, Odoo en a reçu %(odoo)s. S'ils viennent d'être relus, attendez "
                                  "qu'Odoo les ait tous traités ; sinon, relisez tout l'historique.",
                                  manquants=self.manquants, device=self.pointages_device, odoo=self.pointages_odoo))
        device._send_command('CLEAR LOG')
        _logger.warning("[zkteco] effacement des pointages de %s demandé par %s (pointeuse : %s, Odoo : %s, "
                        "perte acceptée : %s)", device.serial_number, self.env.user.login,
                        self.pointages_device, self.pointages_odoo, self.accepte_perte)
        return device._notif(_('Effacement demandé'),
                             _('%s va effacer ses pointages. Odoo garde les siens.', device.display_name), 'warning')

    # ── vidage complet ────────────────────────────────────────────

    def action_wipe(self):
        self.ensure_one()
        if (self.confirmation or '').strip() != self.device_serial:
            raise UserError("Le N° Série saisi ne correspond pas.")

        device = self.device_id
        device._send_command('WIPE_USERS')
        _logger.info(f"[zkteco] wipe requested on {device.serial_number}")

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': 'Vidage lancé',
                'message': f'Suppression de tous les utilisateurs de {device.display_name or device.serial_number}.',
                'type': 'warning',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            },
        }