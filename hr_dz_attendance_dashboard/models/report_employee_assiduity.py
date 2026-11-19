# -*- coding: utf-8 -*-
from odoo import api, models
from odoo.exceptions import AccessError


class ReportEmployeeAssiduity(models.AbstractModel):
    _name = 'report.hr_dz_attendance_dashboard.report_employee_assiduity'
    _description = "Relevé d'assiduité"

    @api.model
    def _get_report_values(self, docids, data=None):
        if not self.env.user.has_group('hr_attendance.group_hr_attendance_officer'):
            raise AccessError(self.env._("Relevé d'assiduité réservé aux responsables des présences."))
        data = data or {}
        analysis = self.env['hr.dz.assiduity.analysis']
        date_from = analysis.parse_date(data.get('date_from'))
        date_to = analysis.parse_date(data.get('date_to'))
        # Avec des options (période), l'URL du rapport ne porte plus les ids
        # (web/.../reports/utils.js) : ils voyagent dans data.
        ids = docids or data.get('employee_ids') or self.env.context.get('active_ids') or []
        employees = self.env['hr.employee'].sudo().browse(ids).exists()
        # Chaque employé doit être dans le périmètre (responsable des présences
        # ou administrateur) ; l'analyse lit ensuite en sudo.
        analysis.check_employee_access(employees)
        return {
            'doc_ids': employees.ids,
            'doc_model': 'hr.employee',
            'docs': employees,
            'analyses': {emp.id: analysis.sudo().analyse(emp, date_from, date_to) for emp in employees},
        }
