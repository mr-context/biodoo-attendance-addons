# -*- coding: utf-8 -*-
import logging
import re
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..models.zkteco_device import DEBUT_POINTEUSES

_logger = logging.getLogger(__name__)

# Effacer les pointages exige de les avoir TOUS relus à l'instant : ceux faits
# depuis ne seraient pas vérifiés.
RELECTURE_VALABLE = timedelta(minutes=15)
ECART_HORLOGE = timedelta(minutes=5)
SUJET_POINTAGES = 'zkteco.ta.attendance.'

# Alertes du bridge qui veulent dire : des pointages n'arrivent pas dans Odoo.
ALERTES_BLOQUANTES = ('disque_plein', 'bus_bloque', 'mis_de_cote', 'lecture_arretee')


class ZktecoWipeWizard(models.TransientModel):
    _name = 'zkteco.wipe.wizard'
    _description = 'Vider la pointeuse'

    device_id     = fields.Many2one('zkteco.device', string='Pointeuse', required=True, readonly=True)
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
    # pointages : elle dit seulement qu'elle les a envoyés. L'ordre ne part donc que si
    # tout l'historique vient d'être relu, que le bridge a tout accepté (sinon il rend
    # -9998) et est en état d'en recevoir, et qu'Odoo a tout lu sur le bus. Le reste
    # (`reserves`) peut être accepté par la case « Effacer quand même » : des pointages
    # connus comme manquants, ou ce qu'on ne peut pas vérifier.
    #
    # Le compte de la pointeuse peut bloquer, pas prouver : des pointages effacés sur
    # l'appareil lui-même rendent celui d'Odoo trop grand.

    pointages_device = fields.Integer(string='Pointages dans la pointeuse', compute='_compute_pointages')
    pointages_odoo = fields.Integer(string='Pointages dans Odoo', compute='_compute_pointages')
    relecture_le = fields.Datetime(compute='_compute_pointages')
    reserves = fields.Text(compute='_compute_pointages')
    accepte_perte = fields.Boolean(string='Effacer quand même')

    @api.depends('device_id')
    def _compute_pointages(self):
        for w in self:
            w.relecture_le = w._derniere_relecture().result_at
            # Selon le firmware, le compte est dans l'un ou dans l'autre.
            w.pointages_device = max(w.device_id.attlog_count, w.device_id.transaction_count)
            w.pointages_odoo = w._compter_dans_odoo()
            w.reserves = w.relecture_le and '\n'.join(w._reserves(w._statut_bridge())) or False

    def _derniere_commande(self, cmd, domaine=()):
        """Un code de retour positif est un succès : certains firmwares rendent le
        nombre d'enregistrements."""
        self.ensure_one()
        return self.env['zkteco.device.cmd.log'].sudo().search([
            ('device_id', '=', self.device_id.id), ('cmd', '=like', cmd),
            ('state', 'in', ('ok', 'error')), ('return_code', '>=', 0), *domaine],
            order='result_at desc')

    def _derniere_relecture(self):
        """La dernière relecture réussie de tout l'historique, jusqu'à l'instant de la
        demande, si elle est encore valable."""
        device = self.device_id
        debut_max = device._debut_historique().strftime('%Y-%m-%dT%H:%M:%S')

        def complete(commande):
            plage = re.match(r'QUERY_ATTLOG START=(\S+) END=(\S+)$', commande.cmd)
            fin_min = device._heure_locale((commande.requested_at or commande.result_at) - ECART_HORLOGE)
            return plage and plage[1] <= debut_max and plage[2] >= fin_min.strftime('%Y-%m-%dT%H:%M:%S')

        return self._derniere_commande('QUERY_ATTLOG START=%', [
            ('result_at', '>=', fields.Datetime.now() - RELECTURE_VALABLE)]).filtered(complete)[:1]

    def _compter_dans_odoo(self):
        """Pointages reçus de cette pointeuse depuis son dernier effacement : les
        plus anciens n'y sont plus, les compter masquerait ceux qui manquent."""
        domaine = [('device_id', '=', self.device_id.id), ('source', '=', 'device')]
        effacement = self._derniere_commande('CLEAR LOG')[:1]
        if effacement:
            domaine.append(('timestamp', '>', effacement.result_at))
        return self.env['zkteco.device.attlog'].sudo().search_count(domaine)

    def _reserves(self, statut):
        """Ce qui manque ou ne peut pas être vérifié : une phrase par point."""
        device, relecture, reserves = self.device_id, self._derniere_relecture(), []
        if not self.pointages_device or not self._derniere_commande(
                'INFO', [('result_at', '>=', relecture.result_at)]):
            reserves.append(_("La pointeuse n'a pas dit combien de pointages elle contient depuis la relecture : "
                              "redemandez son compte."))
        elif self.pointages_device > self.pointages_odoo:
            reserves.append(_("Il manque %(manquants)s pointage(s) dans Odoo : la pointeuse en contient %(device)s, "
                              "Odoo en a reçu %(odoo)s.", manquants=self.pointages_device - self.pointages_odoo,
                              device=self.pointages_device, odoo=self.pointages_odoo))
        if device._debut_historique() != DEBUT_POINTEUSES:
            reserves.append(_("Le fuseau de la pointeuse a changé : ses pointages d'avant le %s n'ont pas été relus.",
                              device._debut_historique().strftime('%d/%m/%Y')))
        echecs = self.env['nats.dead.letter'].sudo().search_count([
            ('subject', '=', SUJET_POINTAGES + device.serial_number), ('state', '=', 'new')])
        if echecs:
            reserves.append(_("%s pointage(s) reçu(s) n'ont pas pu être enregistrés : voyez « Messages en échec ».", echecs))
        for alerte in self._alertes(statut):
            if alerte.get('code') == 'pointage_illisible':
                reserves.append(alerte.get('message') or alerte['code'])
        return reserves

    def _statut_bridge(self):
        from odoo.addons.core_nats.services.nats_service import get_service
        svc = get_service()
        return svc.request_sync('zkteco.ta.bridge.status', b'', timeout=3.0) if svc and svc.is_running else None

    def _alertes(self, statut):
        """Les alertes du bridge qui concernent le serveur ou cette pointeuse."""
        alertes = statut.get('alertes') if isinstance(statut, dict) else None
        return [a for a in alertes or [] if isinstance(a, dict)
                and a.get('sn') in (None, '', self.device_id.serial_number)]

    def _verifier_bridge(self, statut):
        """Refuse si les pointages de cette pointeuse n'arrivent pas, maintenant,
        jusqu'à Odoo."""
        if not isinstance(statut, dict):
            raise UserError(_("Le bridge ne répond pas : impossible de savoir s'il a reçu les pointages. "
                              "Vérifiez qu'il est démarré, puis recommencez."))
        if not statut.get('active'):
            raise UserError(_("La licence du bridge est inactive : il refuse les pointages, qui restent dans la "
                              "pointeuse. Les effacer les ferait perdre."))
        if not isinstance(statut.get('alertes'), list):
            raise UserError(_("Le bridge n'est pas à jour : il ne sait pas dire s'il lui manque des pointages. "
                              "Mettez-le à jour avant d'effacer."))
        for alerte in self._alertes(statut):
            if alerte.get('code') in ALERTES_BLOQUANTES:
                raise UserError(_("Des pointages ne sont pas arrivés jusqu'à Odoo : %s",
                                  alerte.get('message') or alerte['code']))
        from odoo.addons.core_nats.services.nats_service import get_service
        reste = get_service().non_lus(SUJET_POINTAGES + '>')
        if reste is None:
            raise UserError(_("Odoo n'a pas pu vérifier qu'il a lu tous les pointages reçus. Recommencez dans un instant."))
        if reste:
            raise UserError(_("Odoo n'a pas fini d'enregistrer les pointages reçus : il en reste %s. "
                              "Recommencez dans quelques minutes.", reste))

    def action_relire_pointages(self):
        """Tout relire, puis demander à la pointeuse combien elle en contient."""
        self.ensure_one()
        device = self.device_id
        if not device.device_timezone:
            raise UserError(_("Choisissez d'abord le fuseau de la pointeuse : les pointages relus seraient décalés."))
        if device._debut_historique() >= device._heure_locale(fields.Datetime.now()):
            raise UserError(_("Le fuseau de la pointeuse vient de changer : relus maintenant, ses pointages seraient "
                              "décalés. Recommencez demain."))
        device._send_command(device._cmd_query_attlog())
        device._send_command('INFO')
        return device._notif(_('Pointages demandés'), _(
            "%s renvoie tous ses pointages : cela peut durer. Rouvrez cette fenêtre une fois les commandes « OK ».",
            device.display_name))

    def action_demander_compte(self):
        self.ensure_one()
        self.device_id._send_command('INFO')
        return self.device_id._notif(_('Compte demandé'), _("Rouvrez cette fenêtre une fois la commande « OK »."))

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
                              "dans le quart d'heure. Si elle finit en erreur, une partie n'est pas arrivée."))
        statut = self._statut_bridge()
        self._verifier_bridge(statut)
        reserves = self._reserves(statut)
        if reserves and not self.accepte_perte:
            raise UserError('\n'.join(reserves + [
                _("Pour effacer malgré tout, rouvrez cette fenêtre et cochez « Effacer quand même ».")]))
        device._send_command('CLEAR LOG')
        _logger.warning("[zkteco] effacement des pointages de %s demandé par %s (pointeuse : %s, Odoo : %s, "
                        "réserves acceptées : %s)", device.serial_number, self.env.user.login,
                        self.pointages_device, self.pointages_odoo, ' / '.join(reserves) or 'aucune')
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