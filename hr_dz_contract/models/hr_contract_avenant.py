
from odoo import models, fields, api, _
from odoo.exceptions import ValidationError
from odoo.tools import format_date

# Ancienne valeur affichée et imprimée → champ du contrat.
OLD_VALUES = {
    'old_wage': 'wage',
    'old_job_id': 'job_id',
    'old_department_id': 'department_id',
    'old_resource_calendar_id': 'resource_calendar_id',
}


class HrContractAvenant(models.Model):
    _name = 'hr.contract.avenant'
    _description = 'Avenant au contrat'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'date_effet desc, id desc'

    name = fields.Char(
        string='Référence',
        readonly=True,
        copy=False,
        index=True,
    )
    version_id = fields.Many2one(
        'hr.version',
        string='Version contrat',
        required=True,
        ondelete='cascade',
    )
    # Alias pour compatibilité
    contract_id = fields.Many2one(
        related='version_id',
        string='Contrat',
    )
    employee_id = fields.Many2one(
        related='version_id.employee_id',
        store=True,
        string='Employé',
    )
    company_id = fields.Many2one(
        related='version_id.company_id',
        store=True,
    )

    # Dates
    date_etablissement = fields.Date(
        string='Date d\'établissement',
        default=fields.Date.context_today,
        required=True,
    )
    date_effet = fields.Date(
        string='Date d\'effet',
        required=True,
        tracking=True,
        help="Le changement vaut à partir de ce jour. Les jours d'avant gardent l'ancien salaire, "
             "l'ancien poste et l'ancien horaire.",
    )

    # Type de modification
    avenant_type = fields.Selection([
        ('wage', 'Modification de salaire'),
        ('job', 'Changement de poste'),
        ('schedule', 'Modification d\'horaire'),
        ('workplace', 'Changement de lieu de travail'),
        ('renewal', 'Renouvellement'),
        ('other', 'Autre'),
    ], string='Type d\'avenant', required=True, tracking=True)

    # État
    state = fields.Selection([
        ('draft', 'Brouillon'),
        ('confirmed', 'Confirmé'),
        ('applied', 'Appliqué'),
        ('cancelled', 'Annulé'),
    ], string='État', default='draft', tracking=True)

    # Modifications
    # -- Salaire
    old_wage = fields.Monetary(
        string='Ancien salaire',
        currency_field='currency_id',
    )
    new_wage = fields.Monetary(
        string='Nouveau salaire',
        currency_field='currency_id',
    )
    currency_id = fields.Many2one(
        related='version_id.currency_id',
    )

    # -- Poste
    old_job_id = fields.Many2one(
        'hr.job',
        string='Ancien poste',
    )
    new_job_id = fields.Many2one(
        'hr.job',
        string='Nouveau poste',
    )

    # -- Département
    old_department_id = fields.Many2one(
        'hr.department',
        string='Ancien département',
    )
    new_department_id = fields.Many2one(
        'hr.department',
        string='Nouveau département',
    )

    # -- Horaire
    old_resource_calendar_id = fields.Many2one(
        'resource.calendar',
        string='Ancien horaire',
    )
    new_resource_calendar_id = fields.Many2one(
        'resource.calendar',
        string='Nouvel horaire',
    )

    # Motif
    reason = fields.Text(
        string='Motif',
    )
    notes = fields.Html(
        string='Clauses additionnelles',
    )

    # =========================================================================
    # ONCHANGE
    # =========================================================================
    @api.onchange('version_id', 'date_effet', 'avenant_type')
    def _onchange_old_values(self):
        self.update(self._old_values())

    def _old_values(self):
        """Ce que dit le contrat à la date d'effet, avant l'avenant. Le salaire reste vide
        pour qui n'a pas le droit de le lire."""
        self.ensure_one()
        period = self.version_id
        if period.employee_id and self.date_effet:
            period = period.employee_id._get_version(self.date_effet)
        return {old: period[name] for old, name in OLD_VALUES.items()
                if period._has_field_access(period._fields[name], 'read')}

    def _store_old_values(self, given=()):
        for avenant in self:
            values = {old: value for old, value in avenant._old_values().items() if old not in given}
            avenant.write(avenant._convert_to_write(values))

    # =========================================================================
    # CRUD
    # =========================================================================
    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get('name'):
                company = self.env['hr.version'].browse(vals.get('version_id')).company_id or self.env.company
                vals['name'] = self.env['ir.sequence'].with_company(company).next_by_code('hr.contract.avenant')
        avenants = super().create(vals_list)
        for avenant, vals in zip(avenants, vals_list, strict=True):
            avenant._store_old_values(given=vals)
        return avenants

    def write(self, vals):
        result = super().write(vals)
        if 'version_id' in vals or 'date_effet' in vals:
            self.filtered(lambda a: a.state == 'draft')._store_old_values()
        return result

    # =========================================================================
    # ACTIONS
    # =========================================================================
    def action_confirm(self):
        """Confirmer l'avenant"""
        self._store_old_values()
        self.write({'state': 'confirmed'})

    def action_apply(self):
        """Appliquer l'avenant au contrat, à partir de sa date d'effet"""
        for avenant in self:
            if avenant.state != 'confirmed':
                raise ValidationError(_('L\'avenant doit être confirmé avant d\'être appliqué.'))

            vals = {}

            if avenant.avenant_type == 'wage' and avenant.new_wage:
                vals['wage'] = avenant.new_wage

            if avenant.avenant_type == 'job' and avenant.new_job_id:
                vals['job_id'] = avenant.new_job_id.id

            if avenant.new_department_id:
                vals['department_id'] = avenant.new_department_id.id

            if avenant.avenant_type == 'schedule' and avenant.new_resource_calendar_id:
                vals['resource_calendar_id'] = avenant.new_resource_calendar_id.id

            if vals:
                avenant._apply_from_effective_date(vals)

            avenant.state = 'applied'

    def _apply_from_effective_date(self, vals):
        """Ouvre une période du contrat à la date d'effet, comme le bouton « + » de la fiche
        employé : les jours d'avant ne changent pas.

        Une période déjà prévue plus tard dans le même contrat reçoit aussi le changement,
        sauf si elle avait déjà modifié la même chose (une autre augmentation, par exemple).
        """
        self.ensure_one()
        self._check_effective_date()
        employee, effect = self.version_id.employee_id, self.date_effet
        first = employee.version_ids.sorted('date_version')[:1]
        contract_start = first.sudo().contract_date_start
        if contract_start and contract_start <= effect < first.date_version:
            # Fiche saisie après l'embauche : sa première période vaut depuis le début du contrat.
            first.date_version = contract_start
        former = employee._get_version(effect)
        before = {name: former[name] for name in vals}
        # Les valeurs s'écrivent après la création : l'intitulé du poste et les heures du mois suivent.
        period = employee.create_version({'date_version': effect})
        later = (period._dz_contract_periods() - period).filtered(lambda v: v.date_version > effect)
        period.write(vals)
        for name, value in vals.items():
            for version in later.sorted('date_version'):
                if version[name] != before[name]:
                    break
                version[name] = value
        self._after_apply(period, schedule='resource_calendar_id' in vals)

    def _after_apply(self, period, schedule):
        """Date d'effet passée : les jours déjà travaillés suivent le nouvel horaire, et les RH
        savent quels bulletins validés restent à régulariser (ils ne changent pas)."""
        body = _("Appliqué à partir du %s.", format_date(self.env, self.date_effet))
        if 'hr.dz.day.refresh' in self.env:     # présences installées
            Refresh = self.env['hr.dz.day.refresh'].sudo()
            employee, today = period.employee_id, fields.Date.context_today(self)
            last = max(Refresh._last_day(period.sudo(), today), self.date_effet)
            months = Refresh.new({
                'employee_id': employee.id, 'date_from': self.date_effet, 'date_to': last})._closed_months()
            if months:
                body += ' ' + _("Bulletins déjà validés, qui ne changent pas : %s. Une régularisation se fait "
                                "sur le mois suivant.", months)
            if schedule and self.date_effet <= today:
                Refresh._start(Refresh._add_days(employee, self.date_effet, last, _("Avenant %s", self.name)))
        if schedule and period.dz_typed_info:
            body += ' ' + _("Le contrat garde sa saisie à part : %s.", period.dz_typed_info)
        self.message_post(body=body)

    def _check_effective_date(self):
        contract, effect = self.version_id.sudo(), self.date_effet
        start, end = contract.contract_date_start, contract.contract_date_end
        if (start and effect < start) or (end and effect > end):
            raise ValidationError(_(
                "Avenant %(name)s : la date d'effet (%(effect)s) est en dehors du contrat (du %(start)s au %(end)s).",
                name=self.name, effect=format_date(self.env, effect),
                start=format_date(self.env, start) if start else '…',
                end=format_date(self.env, end) if end else '…'))

    def action_cancel(self):
        """Annuler l'avenant"""
        self.write({'state': 'cancelled'})

    def action_draft(self):
        """Remettre en brouillon"""
        self.write({'state': 'draft'})
