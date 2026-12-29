
from datetime import date

from dateutil.relativedelta import relativedelta
from markupsafe import Markup

from odoo import models, fields, api, _
from odoo.exceptions import ValidationError
from odoo.tools import format_date


class HrContractRenewalWizard(models.TransientModel):
    _name = 'hr.contract.renewal.wizard'
    _description = 'Renouvellement de contrat CDD'

    version_id = fields.Many2one(
        'hr.version',
        string='Version actuelle',
        required=True,
    )
    employee_id = fields.Many2one(
        related='version_id.employee_id',
        string='Employé',
    )
    current_date_end = fields.Date(
        related='version_id.contract_date_end',
        string='Fin contrat actuel',
    )
    current_renewal_count = fields.Integer(
        related='version_id.renewal_count',
        string='Renouvellements effectués',
    )

    # Nouveau contrat
    new_date_start = fields.Date(
        string='Début nouveau contrat',
        required=True,
    )
    new_duration_months = fields.Integer(
        string='Durée (mois)',
        required=True,
        default=12,
    )
    new_date_end = fields.Date(
        string='Fin nouveau contrat',
        compute='_compute_new_date_end',
    )
    new_wage = fields.Monetary(
        string='Nouveau salaire',
        currency_field='currency_id',
        groups='hr.group_hr_manager',
    )
    currency_id = fields.Many2one(
        related='version_id.currency_id',
    )
    keep_same_wage = fields.Boolean(
        string='Garder le même salaire',
        default=True,
    )

    # Options
    with_trial_period = fields.Boolean(
        string='Avec période d\'essai',
        default=False,
        help='Généralement non pour un renouvellement',
    )
    close_current_contract = fields.Boolean(
        string='Clôturer le contrat actuel',
        default=True,
        help='Définit la date de fin du contrat actuel',
    )

    reason = fields.Text(
        string='Motif du renouvellement',
    )

    @api.onchange('version_id')
    def _onchange_version_id(self):
        # Date de début = lendemain de la fin du contrat actuel
        if self.version_id.contract_date_end:
            self.new_date_start = self.version_id.contract_date_end + relativedelta(days=1)
            # La date posée ici ne relance pas toujours la ligne du dessous : le salaire de la
            # première période s'affichait à l'ouverture.
            self._onchange_keep_same_wage()

    @api.depends('new_date_start', 'new_duration_months')
    def _compute_new_date_end(self):
        for wizard in self:
            if wizard.new_date_start and wizard.new_duration_months:
                wizard.new_date_end = wizard.new_date_start + relativedelta(
                    months=wizard.new_duration_months
                ) - relativedelta(days=1)
            else:
                wizard.new_date_end = False

    @api.onchange('keep_same_wage', 'version_id', 'new_date_start')
    def _onchange_keep_same_wage(self):
        if self.keep_same_wage and self.version_id:
            self.new_wage = self._period_in_force().wage

    def _period_in_force(self):
        """La période que le nouveau contrat reprend : celle du jour où il commence, pas forcément
        celle d'où l'on a cliqué (une augmentation a pu en ouvrir une autre)."""
        self.ensure_one()
        if not self.new_date_start:
            return self.version_id
        return self.version_id.employee_id._get_version(self.new_date_start)

    def _new_contract_vals(self, current):
        """Ce qui appartient à UN contrat, donc jamais repris de l'ancien. Tout le reste suit tout seul,
        même un champ ajouté plus tard : Odoo recopie la période en vigueur."""
        kind = current.contract_type_id
        trial = self.with_trial_period and kind.has_trial_period
        count = current.renewal_count + 1
        return {
            'name': _('%s (Renouvellement %s)') % (current.employee_id.name, count),
            'contract_date_start': self.new_date_start,
            'contract_date_end': self.new_date_end,
            'duration_months': self.new_duration_months,
            'date_etablissement': fields.Date.context_today(self),
            'parent_version_id': (current.parent_version_id or self.version_id).id,
            'renewal_count': count,
            'trial_duration_months': kind.default_trial_months if trial else 0,
            'trial_date_end': trial and self.new_date_start + relativedelta(
                months=kind.default_trial_months) - relativedelta(days=1),
            'trial_state': 'pending',
            'trial_extension_count': 0,
            'trial_notified': False,
            'contract_end_notified': False,
        }

    def _check_renewal(self, current, former):
        """Tout ce qui empêche de renouveler, dit avant d'écrire quoi que ce soit."""
        start, end = self.new_date_start, self.new_date_end
        if not end or end < start:
            raise ValidationError(_("Indiquez la durée du nouveau contrat, en mois."))
        if start <= former.contract_date_start:
            raise ValidationError(_(
                "Le nouveau contrat doit commencer après le début du contrat actuel (%s).",
                format_date(self.env, former.contract_date_start)))
        others = current.employee_id.version_ids.filtered(
            lambda v: v.contract_date_start and v.contract_date_start != former.contract_date_start
            and v.contract_date_start <= end and (v.contract_date_end or date.max) >= start)
        if others:
            other = others[0]
            raise ValidationError(_(
                "Le contrat %(name)s couvre déjà cette période (du %(start)s au %(end)s). "
                "Le contrat actuel est peut-être déjà renouvelé.",
                name=other.display_name, start=format_date(self.env, other.contract_date_start),
                end=format_date(self.env, other.contract_date_end) if other.contract_date_end else '…'))
        if (former.contract_date_end or date.max) >= start and not self.close_current_contract:
            raise ValidationError(_(
                "Le contrat actuel n'est pas fini le %s. Cochez « Clôturer le contrat actuel » : il "
                "s'arrêtera la veille du nouveau.", format_date(self.env, start)))

        kind = current.contract_type_id
        if 0 < kind.max_renewals <= current.renewal_count:
            raise ValidationError(_('Nombre maximum de renouvellements atteint (%s).') % kind.max_renewals)
        # Durée totale approximative
        total_months = self.new_duration_months + (current.duration_months or 12)
        if 0 < kind.max_duration_months < total_months:
            raise ValidationError(_(
                'La durée totale des contrats (%s mois) dépasse la limite légale (%s mois).'
            ) % (total_months, kind.max_duration_months))

    def action_renew(self):
        """Nouveau contrat à partir de la période en vigueur, en attente de signature."""
        self.ensure_one()
        former, employee, start = self.version_id, self.version_id.employee_id, self.new_date_start
        employee._dz_start_with_contract(start)
        current = self._period_in_force()
        self._check_renewal(current, former)
        contract_vals, wage, former_start = self._new_contract_vals(current), current.wage, former.contract_date_start
        periods = former._dz_contract_periods()
        waiting = periods.avenant_ids.filtered(
            lambda a: a.state in ('draft', 'confirmed') and a.avenant_type != 'renewal' and a.date_effet >= start)
        if (former.contract_date_end or date.max) >= start:
            periods.with_context(sync_contract_dates=True).write({'contract_date_end': start - relativedelta(days=1)})

        renewed = employee.create_version({
            'date_version': start, 'contract_date_start': start, 'contract_date_end': self.new_date_end})
        # Une période déjà prévue pendant le nouveau contrat en fait partie, avec ce qu'elle change.
        later = employee.version_ids.filtered(
            lambda v: start < v.date_version <= self.new_date_end
            and v.contract_date_start in (False, former_start))
        (renewed | later).with_context(sync_contract_dates=True, dz_same_contract=True).write(dict(
            contract_vals, state='pending', contract_reference=renewed._generate_contract_reference()))
        if not self.keep_same_wage and self.new_wage:
            renewed.wage = self.new_wage
            later._dz_carry_on({'wage': self.new_wage}, {'wage': wage})
        waiting.version_id = renewed
        validated = renewed._dz_redo_days(start, _("Contrat %s", renewed.contract_reference), redo=True)
        return self._tell(former, renewed, validated)

    def _tell(self, former, renewed, validated):
        said = _(
            "Contrat renouvelé : %(name)s, du %(start)s au %(end)s, en attente de signature.",
            name=renewed.contract_reference, start=format_date(self.env, renewed.contract_date_start),
            end=format_date(self.env, renewed.contract_date_end))
        note = said
        if validated:
            note += ' ' + _("Bulletins déjà validés, qui ne changent pas : %s.", validated)
        if self.reason:
            note += Markup('<br/>') + _("Motif : %s", self.reason)
        former.message_post(body=note, subject=_('Renouvellement de contrat'))
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {
                'type': 'success', 'sticky': True,
                'message': said + ' ' + _("Imprimez-le, puis cliquez sur « Signer le contrat » une fois signé."),
                'next': {
                    'type': 'ir.actions.act_window', 'name': _('Contrat'), 'res_model': 'hr.version',
                    'res_id': renewed.id, 'target': 'current', 'context': {'version_id': renewed.id},
                    'views': [(self.env.ref('hr_dz_contract.hr_version_contract_view_form').id, 'form')],
                },
            },
        }
