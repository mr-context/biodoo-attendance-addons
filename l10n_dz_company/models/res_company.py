import logging

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

_logger = logging.getLogger(__name__)


class ResCompany(models.Model):
    _inherit = 'res.company'

    # =========================================================================
    # IDENTIFIANTS LEGAUX ALGERIE
    # =========================================================================

    nif = fields.Char(
        string='NIF',
        help="Numéro d'Identification Fiscale",
    )
    nis = fields.Char(
        string='NIS',
        help="Numéro d'Identification Statistique",
    )
    rc = fields.Char(
        string='Registre de Commerce',
        help='Numéro du Registre de Commerce (ex : 24/00-0123456B19)',
    )
    art_impot = fields.Char(
        string="Article d'imposition",
    )
    # Plus de « size=10 » : il coupait en silence un numéro plus long
    # (31045871225 devenait 3104587122). La longueur exacte n'est pas publiée
    # par la CNAS ; on exige seulement des chiffres.
    num_employeur_cnas = fields.Char(
        string='N° Employeur CNAS',
        help="Numéro d'employeur CNAS (chiffres uniquement)",
    )
    casnos_num = fields.Char(
        string='N° CASNOS',
        help='Numéro CASNOS (pour gérants associés)',
    )

    @api.constrains('num_employeur_cnas')
    def _check_num_employeur_cnas(self):
        for company in self:
            num = (company.num_employeur_cnas or '').replace(' ', '')
            if num and not num.isdigit():
                raise ValidationError(_(
                    "Le n° employeur CNAS ne doit contenir que des chiffres (saisi : %s).",
                    company.num_employeur_cnas))

    @api.model
    def _l10n_dz_set_currency(self):
        """Le dinar, comme le ferait un plan comptable l10n : la base est livrée
        en USD et un responsable RH n'a pas le droit de changer de devise.

        Active DZD et l'applique aux sociétés algériennes (ou sans pays) TANT
        QU'ELLES N'ONT AUCUNE ÉCRITURE COMPTABLE — changer la devise d'une
        société qui a déjà des écritures serait dangereux. Appelée à
        l'installation et à chaque mise à jour du module."""
        dzd = self.env.ref('base.DZD', raise_if_not_found=False)
        if not dzd:
            return
        if not dzd.active:
            dzd.sudo().active = True
        for company in self.sudo().search([('currency_id', '!=', dzd.id)]):
            if company.country_id and company.country_id.code != 'DZ':
                continue
            if 'account.move.line' in self.env and self.env['account.move.line'].sudo().search_count(
                    [('company_id', '=', company.id)], limit=1):
                continue
            company.currency_id = dzd
            _logger.info("l10n_dz_company : devise de %s passée en DZD", company.name)
