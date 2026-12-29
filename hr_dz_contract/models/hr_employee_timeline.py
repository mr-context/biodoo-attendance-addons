"""Le « + » de la frise, en haut de la fiche employé.

Odoo y ouvre une période vide : le salaire ou l'horaire changeait sans aucun papier. Quand un
contrat signé est en cours, il prépare un avenant, qui ouvrira la période une fois appliqué.
"""
from odoo import _, fields, models
from odoo.addons.hr.models.hr_version import format_date_abbr

# Champ d'une période → le mot de la frise. Jamais la valeur : tous ne peuvent pas lire le salaire.
CHANGES = {
    'resource_calendar_id': 'Horaire',
    'wage': 'Salaire',
    'job_id': 'Poste',
    'department_id': 'Département',
    'work_location_id': 'Lieu de travail',
}


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    def _dz_start_with_contract(self, day):
        """Fiche saisie après l'embauche : sa première période vaut depuis le début du contrat."""
        first = self.version_ids.sorted('date_version')[:1]
        start = first.sudo().contract_date_start
        if start and start <= day < first.date_version:
            first.date_version = start

    def _dz_amendable_period(self, date):
        """La période en vigueur à cette date, si un avenant peut la changer. Le premier jour du
        contrat, il n'y a rien avant : c'est le contrat lui-même qu'on corrige."""
        self.ensure_one()
        none = self.env['hr.version']
        if not self.version_ids or not self.env['hr.contract.avenant'].has_access('create'):
            return none
        period = self._get_version(date)
        contract = period.sudo()
        start, end = contract.contract_date_start, contract.contract_date_end
        inside = start and start < date and (not end or date <= end)
        return period if inside and contract.state == 'active' else none

    def dz_timeline_amendment(self, date):
        """« + » à cette date : l'avenant à remplir, ou False pour laisser faire Odoo. Rien n'est créé."""
        date = fields.Date.to_date(date)
        period = self._dz_amendable_period(date)
        if not period:
            return False
        return {
            'type': 'ir.actions.act_window', 'name': _("Nouvel avenant"), 'res_model': 'hr.contract.avenant',
            'views': [(self.env.ref('hr_dz_contract.hr_contract_avenant_view_form').id, 'form')], 'target': 'current',
            'context': {'default_version_id': period.id, 'default_date_effet': fields.Date.to_string(date)},
        }

    def dz_timeline_info(self):
        """Pour la frise : date, contrat et changements de chaque période, et ce que fera le « + »
        aujourd'hui. Les périodes d'un contrat portent le même numéro : la date les distingue."""
        self.ensure_one()
        periods, changes = self.version_ids.sorted('date_version'), {}
        readable = [name for name in CHANGES if periods._has_field_access(periods._fields[name], 'read')]
        for before, period in zip(periods, periods[1:]):
            words = [CHANGES[name] for name in readable if period[name] != before[name]]
            if words:
                changes[period.id] = ', '.join(words)
        return {
            'amend': bool(self._dz_amendable_period(fields.Date.context_today(self))),
            'changes': changes,
            'dates': {period.id: format_date_abbr(self.env, period.date_version) for period in periods},
            'references': {period.id: period.sudo().contract_reference or '' for period in periods},
        }
