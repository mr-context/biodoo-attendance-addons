import logging

from odoo import api, models, fields, _

from .hr_work_entry_engine import DEFAULT_TZ

_logger = logging.getLogger(__name__)


class ResCompany(models.Model):
    _inherit = 'res.company'

    attendance_policy_id = fields.Many2one(
        'hr.attendance.policy', string='Politique de présence par défaut',
        domain="[('company_id', '=', id)]",
        help="Règles d'absence, de retard, de départ anticipé et de pointage manquant "
             "pour les employés de la société qui n'ont pas de politique propre.")

    # Anciens réglages (avant les politiques de présence), conservés pour
    # reprendre leurs valeurs dans la politique par défaut créée à la mise à jour.
    late_sanction_enabled = fields.Boolean(string='Activer la sanction retard', default=False)
    late_sanction_mode = fields.Selection([
        ('minutes', 'Minutes exactes de retard'),
        ('half_day', 'Demi-journée'),
        ('full_day', 'Journée entière'),
    ], string='Mode de déduction', default='minutes')

    def _dz_is_algerian(self):
        """Pays Algérie, ou jamais rempli (l'installation Windows ne le demande pas). La comptabilité
        d'Odoo écrit alors « États-Unis » avec son plan comptable général : personne ne l'a choisi."""
        self.ensure_one()
        code = self.sudo().country_id.code
        by_default = 'chart_template' in self._fields and self.sudo().chart_template == 'generic_coa'
        return code in (False, 'DZ') or (code == 'US' and by_default)

    def _dz_default_tz(self):
        """Fuseau d'un nouvel horaire ou d'un nouvel employé : celui de l'utilisateur, sinon Alger."""
        return (self.env.context.get('tz') or self.env.user.tz or (self._dz_is_algerian() and DEFAULT_TZ)
                or self.env.ref('base.user_admin').sudo().tz or 'UTC')

    def _prepare_resource_calendar_values(self):
        values = super()._prepare_resource_calendar_values()
        return dict(values, tz=DEFAULT_TZ if self._dz_is_algerian() else self._dz_default_tz())

    def _dz_set_algiers_hours(self):
        """Horaires et employés restés en heure universelle (« 8 h » y vaut 9 h à Alger) dans les
        sociétés algériennes. Un autre fuseau a été choisi par quelqu'un : il reste.

        Les jours déjà calculés gardent leurs heures et leurs retards : `outils/recalculer_mois.py`
        dit lesquels changeraient, puis les refait."""
        companies = self.sudo().filtered(lambda company: company._dz_is_algerian())
        others = self.sudo().with_context(active_test=False).search([]).filtered(
            lambda company: not company._dz_is_algerian())
        owners = companies.ids if others else companies.ids + [False]   # sans société : horaire commun
        fixed = 0
        for model in ('resource.calendar', 'resource.resource'):
            records = self.env[model].sudo().with_context(active_test=False).search([
                ('tz', '=', 'UTC'), ('company_id', 'in', owners)])
            if records:
                records.write({'tz': DEFAULT_TZ})
                fixed += len(records)
                _logger.info("hr_dz_work_entry : %d fiche(s) %s passée(s) de l'heure universelle à l'heure d'Alger",
                             len(records), model)
        companies.partner_id.filtered(lambda partner: partner.tz in (False, 'UTC')).write({'tz': DEFAULT_TZ})
        if fixed and self.env['hr.attendance'].sudo().search_count(
                [('employee_id.company_id', 'in', companies.ids)], limit=1):
            _logger.warning(
                "hr_dz_work_entry : les jours déjà calculés avec une heure de décalage ne sont pas refaits. "
                "outils/recalculer_mois.py dit lesquels changeraient, puis les refait si on le demande.")

    def _dz_legacy_policy_values(self):
        """Valeurs de la politique par défaut, reprises des anciens réglages
        (les tolérances venaient de hr_dz_attendance_anomaly)."""
        self.ensure_one()
        sanction = self.late_sanction_enabled
        return {
            'name': _('Politique standard'),
            'company_id': self.id,
            'late_tolerance_minutes': getattr(self, 'late_tolerance_minutes', 5) or 5,
            'early_tolerance_minutes': getattr(self, 'early_tolerance_minutes', 5) or 5,
            'late_rule': 'per_occurrence',
            'late_cost': (self.late_sanction_mode or 'minutes') if sanction else 'minutes',
            # Avant : les retenues n'étaient validées automatiquement (pipeline
            # paie) que si la sanction était activée.
            'mode': 'auto' if sanction else 'manual',
        }

    def _dz_ensure_attendance_policy(self):
        """Crée la politique par défaut des sociétés qui n'en ont pas."""
        Policy = self.env['hr.attendance.policy'].sudo()
        for company in self.sudo().filtered(lambda c: not c.attendance_policy_id):
            company.attendance_policy_id = Policy.create(company._dz_legacy_policy_values())

    def _dz_attendance_policy(self):
        """Politique par défaut ; à défaut, une politique virtuelle aux valeurs
        par défaut — jamais d'écriture pendant un calcul."""
        self.ensure_one()
        return self.attendance_policy_id or self.env['hr.attendance.policy'].new(
            self._dz_legacy_policy_values())

    @api.model_create_multi
    def create(self, vals_list):
        companies = super().create(vals_list)
        companies._dz_ensure_attendance_policy()
        companies._dz_set_algiers_hours()
        return companies
