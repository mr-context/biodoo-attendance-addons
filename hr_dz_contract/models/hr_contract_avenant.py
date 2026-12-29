
from odoo import models, fields, api, _
from odoo.exceptions import AccessError, ValidationError
from odoo.tools import format_date

# Ancienne valeur affichée et imprimée → champ du contrat.
OLD_VALUES = {
    'old_wage': 'wage',
    'old_job_id': 'job_id',
    'old_department_id': 'department_id',
    'old_resource_calendar_id': 'resource_calendar_id',
}


# Type → (nouvelle valeur → champ du contrat, ce qu'il faut remplir).
NEW_VALUES = {
    'wage': ({'new_wage': 'wage'}, "le nouveau salaire"),
    'job': ({'new_job_id': 'job_id', 'new_department_id': 'department_id'},
            "le nouveau poste ou le nouveau département"),
    'schedule': ({'new_resource_calendar_id': 'resource_calendar_id'}, "le nouvel horaire"),
}
# Types sans champ à remplir ici : l'avenant ouvre la période, la fiche dit quoi y compléter.
TO_COMPLETE = {
    'workplace': "l'adresse et le lieu de travail (onglet Travail)",
    'renewal': "la nouvelle date de fin du contrat",
    'other': "ce que dit le motif",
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
        groups='hr.group_hr_manager',       # comme le salaire du contrat
    )
    new_wage = fields.Monetary(
        string='Nouveau salaire',
        currency_field='currency_id',
        groups='hr.group_hr_manager',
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
        period = self._period_in_force()
        return {old: period[name] for old, name in OLD_VALUES.items()
                if period._has_field_access(period._fields[name], 'read')}

    def _period_in_force(self):
        """La période du contrat à la date d'effet."""
        self.ensure_one()
        period = self.version_id
        if period.employee_id and self.date_effet:
            period = period.employee_id._get_version(self.date_effet)
        return period

    def _store_old_values(self, given=()):
        for avenant in self:
            values = {old: value for old, value in avenant._old_values().items() if old not in given}
            avenant.write(avenant._convert_to_write(values))

    # =========================================================================
    # DROITS
    # =========================================================================
    # Un avenant de salaire se lit avec le droit du salaire : sinon son motif, ses messages, sa
    # pièce signée et son PDF donnaient le montant. Voir aussi la règle d'accès du modèle.
    def _reads_wage(self):
        Version = self.env['hr.version']
        return Version._has_field_access(Version._fields['wage'], 'read')

    @api.model
    def fields_get(self, allfields=None, attributes=None):
        """« Modification de salaire » n'est pas proposé à qui ne peut pas lire le salaire."""
        result = super().fields_get(allfields, attributes)
        kinds = result.get('avenant_type', {})
        if kinds.get('selection') and not self._reads_wage():
            kinds['selection'] = [(key, label) for key, label in kinds['selection'] if key != 'wage']
        return result

    def _check_wage_type(self, vals):
        if vals.get('avenant_type') == 'wage' and not self._reads_wage():
            raise AccessError(_(
                "Un avenant de salaire est réservé à ceux qui peuvent lire les salaires "
                "(droit « Employés / Administrateur »)."))

    # =========================================================================
    # CRUD
    # =========================================================================
    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self._check_wage_type(vals)
            if not vals.get('name'):
                company = self.env['hr.version'].browse(vals.get('version_id')).company_id or self.env.company
                vals['name'] = self.env['ir.sequence'].with_company(company).next_by_code('hr.contract.avenant')
        avenants = super().create(vals_list)
        for avenant, vals in zip(avenants, vals_list, strict=True):
            avenant._store_old_values(given=vals)
        return avenants

    def write(self, vals):
        self._check_wage_type(vals)
        result = super().write(vals)
        if 'version_id' in vals or 'date_effet' in vals:
            self.filtered(lambda a: a.state == 'draft')._store_old_values()
        return result

    # =========================================================================
    # ACTIONS
    # =========================================================================
    def action_confirm(self):
        """Confirmer l'avenant"""
        for avenant in self:
            if avenant.avenant_type in TO_COMPLETE and not (avenant.reason or '').strip():
                raise ValidationError(_(
                    "Avenant %(name)s, « %(type)s » : écrivez le motif. C'est lui qui dit ce qui change.",
                    name=avenant.name, type=dict(self._fields['avenant_type'].selection)[avenant.avenant_type]))
            avenant._changes()
        self._store_old_values()
        self.write({'state': 'confirmed'})

    def action_apply(self):
        """Appliquer l'avenant au contrat, à partir de sa date d'effet"""
        for avenant in self:
            if avenant.state != 'confirmed':
                raise ValidationError(_('L\'avenant doit être confirmé avant d\'être appliqué.'))

            vals = avenant._changes()
            to_complete = avenant.avenant_type in TO_COMPLETE
            if (vals or to_complete) and not avenant._prolongs_the_contract():
                avenant._apply_from_effective_date(vals)
            avenant.state = 'applied'
            if to_complete:
                message = avenant._tell_what_to_complete()
                if len(self) == 1:      # la fiche s'ouvre, avec ce qu'il reste à y remplir
                    return {
                        'type': 'ir.actions.client', 'tag': 'display_notification',
                        'params': {'message': message, 'type': 'warning', 'sticky': True,
                                   'next': avenant.action_open_employee()},
                    }

    def _changes(self):
        """Ce que l'avenant écrit sur le contrat : les champs de son type, ceux qu'on voit à l'écran.
        Refuse celui qui ne changerait rien : il passait à « Appliqué » sans que personne le sache."""
        self.ensure_one()
        if self.avenant_type not in NEW_VALUES:
            return {}
        fields_of_type, missing = NEW_VALUES[self.avenant_type]
        filled = {name: self[new] for new, name in fields_of_type.items() if self[new]}
        if not filled:
            raise ValidationError(_("Avenant %(name)s : indiquez %(missing)s.", name=self.name, missing=missing))
        period = self._period_in_force()
        if all(period[name] == value for name, value in filled.items()):
            raise ValidationError(_(
                "Avenant %(name)s : le contrat a déjà cette valeur au %(day)s, il n'y a rien à changer. "
                "Vérifiez %(missing)s, ou la date d'effet.",
                name=self.name, day=format_date(self.env, self.date_effet), missing=missing))
        return period._convert_to_write(filled)

    def _prolongs_the_contract(self):
        """Un renouvellement commence après la fin : c'est le contrat entier qui se prolonge, une
        période ouverte hors du contrat ne serait pas payée."""
        self.ensure_one()
        end = self.version_id.sudo().contract_date_end
        return self.avenant_type == 'renewal' and bool(end) and self.date_effet > end

    def _tell_what_to_complete(self):
        self.ensure_one()
        day = format_date(self.env, self.date_effet)
        where = _("sur cette fiche") if self._prolongs_the_contract() else _("sur cette fiche, période du %s", day)
        message = _(
            "Avenant %(name)s, « %(type)s », à partir du %(day)s. À compléter %(where)s : %(what)s. "
            "Motif : %(reason)s", name=self.name, day=day, where=where, what=TO_COMPLETE[self.avenant_type],
            type=dict(self._fields['avenant_type'].selection)[self.avenant_type], reason=self.reason)
        self.version_id.employee_id.message_post(body=message)
        return message

    def action_open_employee(self):
        """La fiche employé, à la période de l'avenant."""
        self.ensure_one()
        employee = self.version_id.employee_id
        return {
            'type': 'ir.actions.act_window', 'name': employee.name, 'res_model': 'hr.employee',
            'res_id': employee.id, 'views': [(False, 'form')], 'target': 'current',
            'context': {'version_id': employee._get_version(self.date_effet).id},
        }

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
