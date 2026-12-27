from odoo import api, models


class HrAttendance(models.Model):
    """Présences en Gantt : planning et lignes des employés (mixin RH)."""
    _name = 'hr.attendance'
    _inherit = ['hr.attendance', 'hr.dz.gantt.employee.mixin']

    @api.depends('checkout_forgotten')
    def _compute_color(self):
        """Odoo attend 24 h avant de passer une présence ouverte en rouge ; la barre
        suit la même règle que « À corriger »."""
        super()._compute_color()
        for attendance in self.filtered(lambda att: not att.check_out):
            attendance.color = 1 if attendance.checkout_forgotten else 10
