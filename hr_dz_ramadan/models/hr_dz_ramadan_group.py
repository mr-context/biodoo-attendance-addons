"""
Groupe à horaire séparé : des employés choisis un par un (gardiens, accueil, équipe du
soir…) suivent pendant la période leur propre horaire. Il l'emporte sur celui de la
période, quels que soient leur planning et leur sexe.
"""
from contextlib import nullcontext

from odoo import api, fields, models


class HrDzRamadanGroup(models.Model):
    _name = 'hr.dz.ramadan.group'
    _description = 'Groupe à horaire séparé pendant le Ramadan'
    _order = 'id'
    _check_company_auto = True

    name = fields.Char(string='Groupe', required=True)
    period_id = fields.Many2one('hr.dz.ramadan.period', string='Période', required=True, index=True, ondelete='cascade')
    company_id = fields.Many2one(related='period_id.company_id', store=True, index=True)
    employee_ids = fields.Many2many(
        'hr.employee', 'hr_dz_ramadan_group_employee_rel', 'group_id', 'employee_id', string='Employés',
        check_company=True, domain="[('company_id', '=', company_id)]")
    hour_from = fields.Float(string='Début', required=True, default=9.0)
    hour_to = fields.Float(string='Fin', required=True, default=16.0)

    @api.constrains('hour_from', 'hour_to')
    def _check_hours(self):
        for group in self:
            group.period_id._check_slot(group.hour_from, group.hour_to)

    @api.constrains('employee_ids', 'period_id')
    def _check_employees(self):
        # Enregistré avec la période, c'est elle qui contrôle, une fois tous les groupes
        # écrits : déplacer un employé d'un groupe à l'autre est permis.
        if not self.env.context.get('dz_period_write'):
            self.period_id._check_group_employees()

    # ── Jours passés refaits quand un groupe change ──────────────────────────

    def _redo(self, periods):
        return nullcontext() if self.env.context.get('dz_period_write') else periods._redo_changed_days()

    @api.model_create_multi
    def create(self, vals_list):
        with self._redo(self.env['hr.dz.ramadan.period'].browse(
                {vals['period_id'] for vals in vals_list if vals.get('period_id')})):
            groups = super().create([
                {name: value for name, value in vals.items() if name != 'employee_ids'} for vals in vals_list])
            for group, vals in zip(groups, vals_list, strict=True):
                group._set_employees(vals)
            return groups

    def write(self, vals):
        periods = self.period_id | self.env['hr.dz.ramadan.period'].browse(vals.get('period_id') or [])
        with self._redo(periods):
            result = super().write({name: value for name, value in vals.items() if name != 'employee_ids'})
            self._set_employees(vals)
            return result

    def _set_employees(self, vals):
        """Un responsable des présences n'a pas accès aux fiches employés : Odoo lui refuserait
        de les choisir. Il a le droit d'écrire le groupe, et l'employé est de sa société
        (check_company) : cela suffit."""
        if 'employee_ids' in vals:
            self.check_access('write')
            super(HrDzRamadanGroup, self.sudo()).write({'employee_ids': vals['employee_ids']})

    def unlink(self):
        with self._redo(self.period_id):
            return super().unlink()
