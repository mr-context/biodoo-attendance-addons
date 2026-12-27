# -*- coding: utf-8 -*-
from odoo import models


class HrDzWorkEntryEngine(models.AbstractModel):
    _inherit = 'hr.dz.work.entry.engine'

    def _absence_decided_by_hr(self, employee, policy):
        """Mode manuel : l'absence va dans « Retenues à décider »."""
        return policy.absence_mode == 'manual'

    def _missing_punch_decided_by_hr(self, employee, policy):
        """Sortie oubliée « à trancher par les RH » : les heures manquantes
        vont dans « Retenues à décider »."""
        return policy.missing_punch_rule == 'hr'

    def _after_employee_sync(self, employee, date_from, date_to, today, facts):
        """Après le calcul des prestations, la politique de présence s'applique :

        - absences à traiter alignées sur la réalité (mode manuel) ;
        - sorties oubliées à trancher par les RH (si la politique le demande) ;
        - mode automatique : retards et départs des journées terminées retenus ;
        - une décision dont la prestation a disparu est reconstruite.
        """
        super()._after_employee_sync(employee, date_from, date_to, today, facts)
        Deduction = self.env['hr.attendance.deduction'].sudo()
        policy = employee._dz_attendance_policy()
        Deduction._sync_absences(employee, facts, policy)
        Deduction._sync_missing_punches(employee, facts, policy)
        Deduction._auto_validate_finished_days(employee, date_from, date_to, today)
        lost = Deduction.search([
            ('employee_id', '=', employee.id),
            '|', ('status', 'in', ('validated', 'justified')),
            '&', ('status', '=', 'refused'), ('deduction_type', '=', 'missing'),
            ('date', '>=', date_from), ('date', '<=', date_to),
            ('work_entry_id', '=', False),
        ])
        lost._sync_occurrence_entry()

    def _replay_attendances(self, employee, attendances, date_from, date_to):
        """Heures prévues, retards et départs rejugés sur le nouvel horaire, puis les
        retenues déjà posées confrontées au résultat."""
        attendances.with_context(dz_skip_work_entry_sync=True)._refresh_scheduled_times()
        super()._replay_attendances(employee, attendances, date_from, date_to)
        self.env['hr.attendance.deduction']._confront_with_schedule(employee, date_from, date_to)
