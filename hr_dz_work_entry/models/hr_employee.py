from datetime import timedelta

from odoo import models, fields
from odoo.tools.intervals import Intervals


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    attendance_policy_id = fields.Many2one(
        'hr.attendance.policy', string='Politique de présence',
        groups='hr.group_hr_user', index=True,
        domain="[('company_id', '=', company_id)]",
        help="Laisser vide pour suivre la politique par défaut de la société.")

    dz_work_entry_error = fields.Text(
        string='Erreur de calcul des prestations', readonly=True, copy=False,
        groups='hr.group_hr_user',
        help="Dernière erreur du calcul automatique des prestations de cet employé. "
             "Vide quand le dernier calcul a réussi.")
    dz_work_entry_error_date = fields.Datetime(string='Erreur du', readonly=True, copy=False,
                                               groups='hr.group_hr_user')

    def _dz_attendance_policy(self):
        """Politique qui s'applique : celle de l'employé, sinon celle de sa société."""
        self.ensure_one()
        employee = self.sudo()
        return employee.attendance_policy_id or (
            employee.company_id or self.env.company)._dz_attendance_policy()

    def _employee_attendance_intervals(self, start, stop, lunch=False):
        """Pause déjeuner qu'Odoo retire des heures travaillées : aucune les jours où
        l'horaire du planning est remplacé (Ramadan : un seul créneau continu)."""
        intervals = super()._employee_attendance_intervals(start, stop, lunch=lunch)
        if not lunch or not intervals:
            return intervals
        engine, employee = self.env['hr.dz.work.entry.engine'].sudo(), self.sudo()
        tz = engine._tz(employee)

        def replaced(pause):
            moment = pause.astimezone(tz).replace(tzinfo=None)
            # Une pause à 2 h du matin appartient à la nuit commencée la veille.
            for day in (moment.date(), moment.date() - timedelta(days=1)):
                calendar = engine._calendar(employee, employee._get_version(day))
                usual = engine._usual_intervals(calendar, day)
                if usual and usual[0][0] <= moment < max(b for _a, b in usual):
                    return engine._special_hours(employee, calendar, day) is not None
            return False

        kept = [item for item in intervals if not replaced(item[0])]
        return intervals if len(kept) == len(intervals) else Intervals(kept)
