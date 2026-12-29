from odoo import models


class IrSequence(models.Model):
    _inherit = 'ir.sequence'

    def get_next_char(self, number_next):
        """Le compte seul, sans préfixe ni suffixe : « 00042 » (numéro de contrat)."""
        if self.env.context.get('dz_number_only'):
            # Odoo donne un entier ou un couple (42,) : « % » accepte les deux.
            return '%%0%dd' % max(self.padding, 5) % number_next
        return super().get_next_char(number_next)
