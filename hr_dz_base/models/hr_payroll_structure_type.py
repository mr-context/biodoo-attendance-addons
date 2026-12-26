from odoo import api, models


class HrPayrollStructureType(models.Model):
    _inherit = 'hr.payroll.structure.type'

    @api.model
    def _dz_french_names(self):
        """Odoo livre « Employee » et « Worker », sans traduction possible. Un nom déjà
        changé par le client n'est pas touché."""
        for name, french in (('Employee', 'Employé'), ('Worker', 'Ouvrier')):
            self.search([('name', '=', name)]).name = french
