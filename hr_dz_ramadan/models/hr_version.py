from odoo import models


class HrVersion(models.Model):
    _inherit = 'hr.version'

    def write(self, vals):
        """Sexe renseigné après coup (l'écran de la période le demande) : les jours de
        Ramadan déjà passés de l'employé sont refaits sur le bon horaire."""
        if 'sex' not in vals:
            return super().write(vals)
        before = {employee: employee.sex for employee in self.sudo().employee_id}
        result = super().write(vals)
        changed = [e for e, sex in before.items() if (sex == 'female') != (e.sex == 'female')]
        if changed:
            self.env['hr.dz.ramadan.refresh'].sudo()._enqueue_sex_change(changed)
        return result
