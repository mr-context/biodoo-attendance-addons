
from odoo import models, fields


class ResCompany(models.Model):
    _inherit = 'res.company'

    # =========================================================================
    # CONFIGURATION SEQUENCE CONTRATS
    # =========================================================================
    contract_sequence_id = fields.Many2one(
        'ir.sequence',
        string='Séquence des contrats',
        help='Séquence utilisée pour générer le numéro de contrat',
    )
    contract_pattern = fields.Selection([
        ('prefix_seq', 'Préfixe-Séquence (ex: CTR-2024-00001)'),
        ('year_seq', 'Année-Séquence (ex: 2024-00001)'),
        ('type_seq', 'Type-Séquence (ex: CDI-00001)'),
        ('seq_only', 'Séquence seule (ex: 00001)'),
    ], string='Format N° Contrat', default='prefix_seq',
       help='Format du numéro de contrat'
    )
    contract_prefix = fields.Char(
        string='Préfixe des contrats',
        default='CTR',
        help='Préfixe utilisé pour la codification des contrats'
    )
    contract_separator = fields.Char(
        string='Séparateur',
        default='-',
        help='Séparateur entre les parties du numéro de contrat'
    )
