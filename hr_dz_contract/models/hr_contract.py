"""
Extension du modèle hr.version pour la gestion des contrats algériens.

Note: Dans Odoo 19, hr.contract n'existe plus. Les contrats sont gérés
via hr.version qui contient toutes les informations contractuelles.
"""

from odoo import models, fields, api, _
from odoo.exceptions import ValidationError
from odoo.fields import Domain
from dateutil.relativedelta import relativedelta


class HrVersion(models.Model):
    """Extension de hr.version pour les contrats algériens"""
    _inherit = 'hr.version'

    # contract_type_id existe déjà dans hr.version (Odoo 19)

    # =========================================================================
    # STATUT DU CONTRAT
    # =========================================================================
    state = fields.Selection([
        ('draft', 'Brouillon'),
        ('pending', 'En attente signature'),
        ('active', 'Actif'),
        ('expired', 'Expiré'),
        ('terminated', 'Résilié'),
    ], string='Statut', default='draft', tracking=True, index=True,
       help="Brouillon : version technique créée automatiquement, pas un vrai contrat")

    is_real_contract = fields.Boolean(
        string='Contrat réel',
        compute='_compute_is_real_contract',
        store=True,
        help="Indique si c'est un vrai contrat (pas un brouillon technique)"
    )

    @api.depends('state')
    def _compute_is_real_contract(self):
        for version in self:
            version.is_real_contract = version.state not in ('draft', False)

    @api.depends('contract_reference', 'employee_id', 'date_version')
    def _compute_display_name(self):
        """Affiche le numéro de contrat au lieu de la date"""
        for version in self:
            # Le n° de contrat est réservé à « Employés / Administrateur », mais le
            # NOM du contrat s'affiche sur toute fiche employé : sans sudo, la fiche
            # plantait pour un RH (stagiaire, chargée de dossiers). Un numéro de
            # contrat n'est pas une donnée sensible.
            reference = version.sudo().contract_reference
            if reference:
                version.display_name = reference
            elif version.employee_id:
                version.display_name = f"{version.employee_id.name} - {version.date_version}"
            else:
                version.display_name = version.name or str(version.date_version)

    @api.model
    def _search_display_name(self, operator, value):
        """On cherche par ce qu'on lit : le numéro du contrat ou le nom de l'employé. Odoo cherchait
        dans le nom du modèle de contrat, vide ici : rien ne sortait."""
        if operator in Domain.NEGATIVE_OPERATORS:
            return ~self._search_display_name(Domain.NEGATIVE_OPERATORS[operator], value)
        # sudo : le numéro est réservé aux administrateurs, mais tous les RH le lisent dans le nom.
        numbered = self.sudo()._search([('contract_reference', operator, value)])
        return (Domain(super()._search_display_name(operator, value))
                | Domain('employee_id.name', operator, value) | Domain('id', 'in', numbered))

    def action_confirm(self):
        """Confirme le brouillon ou le pending en contrat actif"""
        for version in self:
            if version.state in ('draft', 'pending'):
                vals = {'state': 'active'}
                # Generer le numero de contrat si pas encore fait
                if not version.contract_reference:
                    vals['contract_reference'] = version._generate_contract_reference()
                version.write(vals)

    def action_set_pending(self):
        """Met en attente de signature"""
        # Generer le numero de contrat
        for version in self:
            vals = {'state': 'pending'}
            if not version.contract_reference:
                vals['contract_reference'] = version._generate_contract_reference()
            version.write(vals)

    def action_sign(self):
        """Signe le contrat - passe de pending a active"""
        for version in self:
            if version.state != 'pending':
                raise ValidationError(_('Seuls les contrats en attente de signature peuvent etre signes.'))

            version.write({'state': 'active'})

            # Log dans le chatter
            version.message_post(
                body=_('Contrat signe le %s par %s') % (
                    fields.Date.context_today(self),
                    self.env.user.name,
                ),
                subject=_('Signature du contrat'),
            )

    def action_print_contract(self):
        """Imprimer le contrat"""
        self.ensure_one()
        return self.env.ref('hr_dz_contract.action_report_contract_version').report_action(self)

    def action_terminate(self):
        """Resilie le contrat"""
        self.write({'state': 'terminated'})

    def action_set_expired(self):
        """Marque comme expire"""
        self.write({'state': 'expired'})

    # =========================================================================
    # REFERENCES
    # =========================================================================
    contract_reference = fields.Char(
        string='N° Contrat',
        readonly=True,
        copy=False,
        index=True,
        groups="hr.group_hr_manager",
    )
    date_etablissement = fields.Date(
        string='Date d\'établissement',
        default=fields.Date.context_today,
        tracking=True,
        groups="hr.group_hr_manager",
    )

    # =========================================================================
    # DUREE CONTRAT (CDD)
    # =========================================================================
    is_cdd = fields.Boolean(
        string='Durée déterminée',
        compute='_compute_is_cdd',
        store=True,
    )
    duration_months = fields.Integer(
        string='Durée (mois)',
        tracking=True,
        groups="hr.group_hr_manager",
    )
    renewal_count = fields.Integer(
        string='N° Renouvellement',
        default=0,
        readonly=True,
        groups="hr.group_hr_manager",
    )
    parent_version_id = fields.Many2one(
        'hr.version',
        string='Contrat initial',
        help='Pour les renouvellements, référence au contrat d\'origine',
        groups="hr.group_hr_manager",
    )

    # =========================================================================
    # PERIODE D'ESSAI (extension)
    # =========================================================================
    # Redefinir trial_date_end pour enlever la restriction groups du core
    trial_date_end = fields.Date(
        string='Fin période d\'essai',
        help='Date de fin de la période d\'essai',
        tracking=True,
        groups='',  # Enleve la restriction du core
    )
    trial_duration_months = fields.Integer(
        string='Durée essai (mois)',
        default=3,
        help='Durée légale : 0 à 6 mois selon la catégorie professionnelle (Loi 90-11, Art. 20).',
    )

    @api.constrains('trial_duration_months')
    def _check_trial_duration(self):
        for version in self:
            if version.trial_duration_months < 0 or version.trial_duration_months > 6:
                raise ValidationError(
                    _('Durée période d\'essai : 0 à 6 mois maximum (Loi algérienne 90-11, Art. 20).')
                )
    trial_state = fields.Selection([
        ('pending', 'En attente'),
        ('ongoing', 'En cours'),
        ('extended', 'Prolongée'),
        ('confirmed', 'Confirmé'),
        ('failed', 'Non concluante'),
    ], string='État période d\'essai', default='pending', tracking=True)
    trial_extension_count = fields.Integer(
        string='Prolongations essai',
        default=0,
    )
    trial_notified = fields.Boolean(
        string='Notification envoyée',
        default=False,
    )
    contract_end_notified = fields.Boolean(
        string='Notification fin contrat envoyée',
        default=False,
    )
    has_trial_period = fields.Boolean(
        string='Avec période d\'essai',
        compute='_compute_has_trial_period',
        store=True,
    )
    trial_warning_level = fields.Selection([
        ('none', 'Aucun'),
        ('ongoing', 'En cours'),
        ('warning', 'Fin proche'),
        ('danger', 'Dépassée'),
    ], string='Alerte essai', compute='_compute_trial_warning_level')

    @api.depends('trial_date_end', 'trial_state', 'state')
    def _compute_trial_warning_level(self):
        today = fields.Date.context_today(self)
        for version in self:
            if version.state not in ('active', 'pending') or not version.trial_date_end:
                version.trial_warning_level = 'none'
            elif version.trial_state == 'confirmed':
                version.trial_warning_level = 'none'
            elif today > version.trial_date_end:
                version.trial_warning_level = 'danger'  # Depassee sans decision
            elif (version.trial_date_end - today).days <= 7:
                version.trial_warning_level = 'warning'  # Moins de 7 jours
            else:
                version.trial_warning_level = 'ongoing'  # En cours normal

    # =========================================================================
    # PREAVIS
    # =========================================================================
    notice_period = fields.Integer(
        string='Préavis',
    )
    notice_period_uom = fields.Selection([
        ('days', 'Jours'),
        ('weeks', 'Semaines'),
        ('months', 'Mois'),
    ], string='Unité préavis', default='months')

    # =========================================================================
    # AVENANTS
    # =========================================================================
    avenant_ids = fields.One2many(
        'hr.contract.avenant',
        'version_id',
        string='Avenants',
    )
    avenant_count = fields.Integer(
        compute='_compute_avenant_count',
        string='Nb Avenants',
    )

    # =========================================================================
    # MODELE ET ARTICLES
    # =========================================================================
    modele_id = fields.Many2one(
        'hr.contract.modele',
        string='Modèle de contrat',
        groups="hr.group_hr_manager",
    )
    article_line_ids = fields.One2many(
        'hr.contract.article.line',
        'version_id',
        string='Articles du contrat',
        copy=True,
    )

    # =========================================================================
    # SALAIRE ET INDEMNITÉS
    # =========================================================================
    wage_type = fields.Selection([
        ('gross', 'Brut'),
        ('net', 'Net'),
        ('base', 'Salaire de base'),
    ], string='Type salaire', default='gross',
       groups="hr.group_hr_manager")

    # Même droit que le salaire. Une nouvelle période les copie en droits système : rien ne se perd
    # quand un RH qui ne les voit pas la prépare.
    transport_allowance_enabled = fields.Boolean(
        string='Indemnité transport activée',
        default=True,
        help='Décocher pour désactiver l\'indemnité de transport sur ce contrat.',
        groups='hr.group_hr_manager',
    )
    daily_transport_allowance = fields.Float(
        string='Indemnité transport / jour',
        default=200.0,
        help='Montant journalier de l\'indemnité de transport (par jour de présence)',
        groups='hr.group_hr_manager',
    )
    meal_allowance_enabled = fields.Boolean(
        string='Indemnité panier activée',
        default=True,
        help='Décocher pour désactiver l\'indemnité de panier sur ce contrat.',
        groups='hr.group_hr_manager',
    )
    daily_meal_allowance = fields.Float(
        string='Indemnité panier / jour',
        default=400.0,
        help='Montant journalier de l\'indemnité de panier (par jour de présence)',
        groups='hr.group_hr_manager',
    )
    prime_line_ids = fields.One2many(
        'hr.version.prime.line',
        'version_id',
        string='Primes contractuelles',
        copy=True,
        groups='hr.group_hr_manager',
    )

    # =========================================================================
    # HORAIRES / SHIFT
    # =========================================================================
    # Sur aucun écran : aucun calcul ne lit ces deux champs, les présences suivent l'horaire et la grille.
    work_schedule_type = fields.Selection([
        ('normal', 'Normal (jour)'),
        ('shift', 'Posté (3x8, 2x12...)'),
        ('night', 'Nuit fixe'),
        ('flexible', 'Flexible'),
    ], string='Type d\'horaire', default='normal',
       groups="hr.group_hr_manager")
    is_overnight_shift = fields.Boolean(
        string='Shift chevauchant minuit',
        help="Ex. 22h - 6h. Pour information : aucun calcul ne le lit.",
        groups="hr.group_hr_manager",
    )

    # =========================================================================
    # METHODES COMPUTE
    # =========================================================================
    @api.depends('contract_type_id', 'contract_type_id.is_cdd')
    def _compute_is_cdd(self):
        for version in self:
            version.is_cdd = version.contract_type_id.is_cdd if version.contract_type_id else False

    @api.depends('trial_date_end')
    def _compute_has_trial_period(self):
        for version in self:
            version.has_trial_period = bool(version.trial_date_end)

    @api.depends('avenant_ids')
    def _compute_avenant_count(self):
        for version in self:
            version.avenant_count = len(version._dz_contract_periods().avenant_ids)

    # =========================================================================
    # PÉRIODES D'UN MÊME CONTRAT
    # =========================================================================
    def _dz_contract_periods(self):
        """Toutes les périodes du même contrat : un changement daté (avenant, bouton « + »)
        en ouvre une nouvelle, sans changer de contrat."""
        self.ensure_one()
        start = self.sudo().contract_date_start
        if not start:
            return self
        return self | self.employee_id.version_ids.filtered(lambda v: v.sudo().contract_date_start == start)

    def _dz_carry_on(self, vals, before):
        """Un changement continue dans ces périodes, prévues plus tard, tant qu'elles n'avaient pas
        déjà modifié la même chose (une autre augmentation, par exemple)."""
        for name, value in vals.items():
            for version in self.sorted('date_version'):
                if version[name] != before[name]:
                    break
                version[name] = value

    def _dz_redo_days(self, since, reason, redo):
        """Les mois déjà validés depuis `since` (« novembre 2026 ») : ils ne changent pas. Avec
        `redo`, les autres jours déjà travaillés sont recalculés sur cette période."""
        self.ensure_one()
        if 'hr.dz.day.refresh' not in self.env:     # sans les présences
            return False
        Refresh, today = self.env['hr.dz.day.refresh'].sudo(), fields.Date.context_today(self)
        last = max(Refresh._last_day(self.sudo(), today), since)
        if redo and since <= today:
            Refresh._start(Refresh._add_days(self.employee_id, since, last, reason))
        return Refresh.new({'employee_id': self.employee_id.id, 'date_from': since, 'date_to': last})._closed_months()

    def _dz_one_per_contract(self):
        """Une seule période par contrat, celle d'aujourd'hui si elle y est : une alerte de
        contrat ne se répète pas pour chaque période."""
        today, kept = fields.Date.context_today(self), self.browse()
        for versions in self.grouped(lambda v: (v.employee_id, v.sudo().contract_date_start or v.id)).values():
            versions = versions.sorted('date_version')
            kept |= versions.filtered(lambda v: v.date_version <= today)[-1:] or versions[:1]
        return kept

    # =========================================================================
    # ONCHANGE
    # =========================================================================
    @api.onchange('contract_type_id')
    def _onchange_contract_type_id_dz(self):
        if self.contract_type_id and self.contract_type_id.has_trial_period:
            self.trial_duration_months = self.contract_type_id.default_trial_months
            if self.contract_date_start:
                self.trial_date_end = self.contract_date_start + relativedelta(
                    months=self.trial_duration_months
                ) - relativedelta(days=1)

    @api.onchange('contract_date_start', 'duration_months')
    def _onchange_duration(self):
        if self.contract_date_start and self.duration_months and self.is_cdd:
            self.contract_date_end = self.contract_date_start + relativedelta(
                months=self.duration_months
            ) - relativedelta(days=1)

    @api.onchange('contract_date_start', 'trial_duration_months')
    def _onchange_trial_period(self):
        if self.contract_date_start and self.trial_duration_months:
            self.trial_date_end = self.contract_date_start + relativedelta(
                months=self.trial_duration_months
            ) - relativedelta(days=1)

    @api.onchange('date_etablissement')
    def _onchange_date_etablissement(self):
        """Synchroniser date_etablissement avec contract_date_start si vide"""
        if self.date_etablissement and not self.contract_date_start:
            self.contract_date_start = self.date_etablissement

    @api.onchange('contract_date_start')
    def _onchange_contract_date_start_sync(self):
        """Synchroniser contract_date_start avec date_etablissement si vide"""
        if self.contract_date_start and not self.date_etablissement:
            self.date_etablissement = self.contract_date_start

    @api.onchange('job_id')
    def _onchange_job_id_notice(self):
        """Recupere le preavis depuis le poste si disponible"""
        if self.job_id:
            if hasattr(self.job_id, 'preavis_duree') and self.job_id.preavis_duree:
                self.notice_period = self.job_id.preavis_duree
            if hasattr(self.job_id, 'preavis_uom') and self.job_id.preavis_uom:
                # Les cles sont maintenant alignees (days, weeks, months)
                if self.job_id.preavis_uom in ('days', 'weeks', 'months'):
                    self.notice_period_uom = self.job_id.preavis_uom

    @api.onchange('modele_id')
    def _onchange_modele_id(self):
        """Remplit les articles depuis le modèle sélectionné"""
        if self.modele_id:
            # Mettre à jour le type de contrat
            if self.modele_id.contract_type_id:
                self.contract_type_id = self.modele_id.contract_type_id
            # Remplir les articles
            self._fill_articles_from_modele()

    def _fill_articles_from_modele(self):
        """Copie les articles du modèle vers le contrat"""
        if not self.modele_id:
            return
        # Supprimer les articles existants
        self.article_line_ids = [(5, 0, 0)]
        # Ajouter les articles du modèle
        lines = []
        for modele_line in self.modele_id.article_line_ids:
            lines.append((0, 0, {
                'article_id': modele_line.article_id.id,
                'sequence': modele_line.sequence,
            }))
        self.article_line_ids = lines

    def get_contract_variables(self):
        """Retourne les variables pour les placeholders des articles"""
        self.ensure_one()

        # Formatage du salaire en lettres (simplifié)
        def number_to_words(n):
            # Simplifié - à améliorer avec une vraie conversion
            return str(n)

        return {
            'civilite': self.employee_id.civilite_id.name if hasattr(self.employee_id, 'civilite_id') and self.employee_id.civilite_id else '',
            'employe': self.employee_id.name if self.employee_id else '',
            'poste': self.job_id.name if self.job_id else '',
            'type_contrat': self.contract_type_id.name if self.contract_type_id else '',
            'date_debut': self.contract_date_start.strftime('%d/%m/%Y') if self.contract_date_start else '',
            'date_fin': self.contract_date_end.strftime('%d/%m/%Y') if self.contract_date_end else '',
            'salaire': '{:,.2f}'.format(self.wage).replace(',', ' ') if self.wage else '0',
            'salaire_lettres': number_to_words(self.wage) if self.wage else '',
            'duree_essai': str(self.trial_duration_months) if self.trial_duration_months else '',
            'duree_preavis': str(self.notice_period) if self.notice_period else '',
            'departement': self.department_id.name if self.department_id else '',
            'duree_contrat_mois': str(self.duration_months) if self.duration_months else '',
            'societe': self.company_id.name if self.company_id else '',
            'adresse_societe': self.company_id.street if self.company_id else '',
            'nif': self.company_id.nif if hasattr(self.company_id, 'nif') and self.company_id.nif else '',
            'nis': self.company_id.nis if hasattr(self.company_id, 'nis') and self.company_id.nis else '',
            'rc': self.company_id.rc if hasattr(self.company_id, 'rc') and self.company_id.rc else '',
        }

    # =========================================================================
    # CRUD
    # =========================================================================
    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            contract = self._dz_contract_continued_by(vals)
            if contract:
                vals.setdefault('state', contract.state)
                vals.setdefault('contract_reference', contract.contract_reference)
                continue
            state = vals.get('state', 'draft')
            # Generer le numero seulement si explicitement actif et avec date
            if state not in ('draft', False) and vals.get('contract_date_start') and not vals.get('contract_reference'):
                vals['contract_reference'] = self._generate_contract_reference(vals)

        versions = super().create(vals_list)
        for version in versions:
            if version.state not in ('draft', False):
                version._update_trial_state()
        return versions

    def _dz_contract_continued_by(self, vals):
        """Le contrat dont `vals` ouvre une nouvelle période (avenant, bouton « + »). Odoo ne
        recopie ni le statut ni le numéro : la période passait pour un brouillon."""
        if not vals.get('employee_id') or not vals.get('contract_date_start'):
            return self.sudo().browse()
        return self.sudo().search([
            ('employee_id', '=', vals['employee_id']), ('contract_date_start', '=', vals['contract_date_start']),
            ('state', 'not in', ('draft', False))], order='date_version desc', limit=1)

    def _generate_contract_reference(self, vals=None):
        """Le prochain numéro, à la forme réglée sur la société de l'employé. Un numéro déjà porté par
        un contrat de cette société (repris d'un ancien logiciel, par exemple) est sauté."""
        vals = vals or {}
        employee = self.env['hr.employee'].browse(vals.get('employee_id'))
        company = (self.env['res.company'].browse(vals.get('company_id')) or employee.sudo().company_id
                   or self.company_id or self.env.company)
        kind = self.env['hr.contract.type'].browse(vals.get('contract_type_id')) or self.contract_type_id
        Contract = self.env['hr.version'].sudo().with_context(active_test=False)
        while True:
            number = self._dz_next_number(company, kind)
            if not Contract.search_count([
                    ('contract_reference', '=', number), ('company_id', 'in', (company.id, False))], limit=1):
                return number

    def _dz_next_number(self, company, kind):
        # Séquence choisie par le client : utilisée telle quelle, elle a sa propre forme.
        if company.contract_sequence_id:
            return company.contract_sequence_id._next()
        Sequence = self.env['ir.sequence'].sudo()
        code = 'hr.contract.dz'
        sequence = Sequence.search(
            [('code', '=', code), ('company_id', 'in', (company.id, False))], order='company_id', limit=1)
        if not sequence:
            sequence = Sequence.create({'name': 'Contrat de travail', 'code': code, 'company_id': False})
        # La société donne la forme, la séquence ne donne que le compte : son préfixe se doublait.
        count = sequence.with_context(dz_number_only=True)._next()
        year = str(fields.Date.context_today(self).year)
        parts = {
            'prefix_seq': [company.contract_prefix or 'CTR', year],
            'year_seq': [year],
            'type_seq': [kind.code or 'CTR'],
        }.get(company.contract_pattern, [])
        return (company.contract_separator or '-').join(parts + [count])

    # =========================================================================
    # ACTIONS
    # =========================================================================
    def action_view_avenants(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Avenants'),
            'res_model': 'hr.contract.avenant',
            'view_mode': 'list,form',
            'domain': [('version_id', 'in', self._dz_contract_periods().ids)],
            'context': {'default_version_id': self.id},
        }

    def action_open_trial_wizard(self):
        """Ouvrir le wizard de confirmation/prolongation d'essai"""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Période d\'essai'),
            'res_model': 'hr.trial.confirmation.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_version_id': self.id},
        }

    def action_open_renewal_wizard(self):
        """Ouvrir le wizard de renouvellement"""
        self.ensure_one()
        if not self.is_cdd:
            raise ValidationError(_('Seuls les CDD peuvent être renouvelés.'))
        return {
            'type': 'ir.actions.act_window',
            'name': _('Renouvellement de contrat'),
            'res_model': 'hr.contract.renewal.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_version_id': self.id},
        }

    # =========================================================================
    # PERIODE D'ESSAI
    # =========================================================================
    def _update_trial_state(self):
        """Met à jour l'état de la période d'essai"""
        today = fields.Date.context_today(self)
        for version in self:
            if not version.trial_date_end:
                version.trial_state = 'pending'
                continue

            if version.trial_state == 'confirmed':
                continue

            if version.contract_date_start and version.trial_date_end:
                if today < version.contract_date_start:
                    version.trial_state = 'pending'
                elif today <= version.trial_date_end:
                    if version.trial_extension_count > 0:
                        version.trial_state = 'extended'
                    else:
                        version.trial_state = 'ongoing'
                else:
                    if version.trial_state not in ('confirmed', 'failed'):
                        version.trial_state = 'confirmed'

    def confirm_trial_period(self):
        """Confirme la période d'essai"""
        self.ensure_one()
        self._dz_contract_periods().trial_state = 'confirmed'

    def extend_trial_period(self, months):
        """Prolonge la période d'essai"""
        self.ensure_one()
        if not self.trial_date_end:
            return
        new_end = self.trial_date_end + relativedelta(months=months)
        self._dz_contract_periods().write({
            'trial_date_end': new_end,
            'trial_extension_count': self.trial_extension_count + 1,
            'trial_state': 'extended',
        })

    def fail_trial_period(self):
        """Marque la période d'essai comme non concluante"""
        self.ensure_one()
        self._dz_contract_periods().trial_state = 'failed'

    # =========================================================================
    # CRON - ALERTES
    # =========================================================================
    @api.model
    def _cron_trial_period_alerts(self):
        """Envoie des alertes 7 jours avant la fin de période d'essai"""
        today = fields.Date.context_today(self)
        alert_date = today + relativedelta(days=7)

        versions = self.search([
            ('contract_date_start', '!=', False),
            ('trial_date_end', '>=', today),
            ('trial_date_end', '<=', alert_date),
            ('trial_state', 'in', ['ongoing', 'extended']),
            ('trial_notified', '=', False),
        ])

        for version in versions._dz_one_per_contract():
            version._send_trial_alert()
        versions.trial_notified = True

    def _send_trial_alert(self):
        """Envoie une alerte de fin de période d'essai"""
        self.ensure_one()
        if not self.employee_id:
            return
        self.activity_schedule(
            'mail.mail_activity_data_todo',
            date_deadline=self.trial_date_end,
            summary=_('Fin de période d\'essai: %s') % self.employee_id.name,
            note=_('La période d\'essai de %s se termine le %s. '
                   'Veuillez confirmer ou prolonger.') % (
                self.employee_id.name, self.trial_date_end),
            user_id=self._dz_alert_user().id,
        )

    def _dz_alert_user(self):
        """Destinataire d'une alerte de contrat : le responsable RH du contrat,
        sinon un responsable RH de la société — jamais l'utilisateur système
        de la tâche planifiée (personne ne verrait l'alerte)."""
        self.ensure_one()
        if self.hr_responsible_id and not self.hr_responsible_id._is_superuser():
            return self.hr_responsible_id
        company = self.company_id or self.env.company
        managers = self.env.ref('hr.group_hr_manager').sudo().all_user_ids.filtered(
            lambda u: company in u.company_ids and u.active and not u._is_superuser() and u.share is False)
        return managers[:1] or self.env.ref('base.user_admin')

    @api.model
    def _cron_contract_end_alerts(self):
        """Envoie des alertes 30 jours avant la fin de contrat CDD"""
        today = fields.Date.context_today(self)
        alert_date = today + relativedelta(days=30)

        versions = self.search([
            ('contract_date_start', '!=', False),
            ('contract_date_end', '>=', today),
            ('contract_date_end', '<=', alert_date),
            ('is_cdd', '=', True),
            ('contract_end_notified', '=', False),
        ])

        for version in versions._dz_one_per_contract():
            if version.employee_id:
                version.activity_schedule(
                    'mail.mail_activity_data_todo',
                    date_deadline=version.contract_date_end,
                    summary=_('Fin de contrat CDD: %s') % version.employee_id.name,
                    note=_('Le contrat CDD de %s se termine le %s. '
                           'Renouveler ou préparer la sortie.') % (
                        version.employee_id.name, version.contract_date_end),
                    user_id=version._dz_alert_user().id,
                )
        versions.filtered('employee_id').contract_end_notified = True

        # CDD échus sans renouvellement ni sortie : l'employé est toujours
        # actif alors que son contrat est terminé (pointages, paie…).
        expired = self.search([
            ('contract_date_end', '<', today),
            ('contract_date_end', '>=', today - relativedelta(days=60)),
            ('employee_id.active', '=', True),
            ('employee_id.current_version_id', '!=', False),
        ]).filtered(lambda v: v == v.employee_id.current_version_id)
        summary = _('CDD échu sans décision')
        for version in expired:
            if version.activity_ids.filtered(lambda a: a.summary == summary):
                continue
            version.activity_schedule(
                'mail.mail_activity_data_todo',
                date_deadline=today,
                summary=summary,
                note=_('Le contrat de %s a pris fin le %s et aucun renouvellement '
                       'ni sortie n\'a été saisi. Il reste actif (pointages, paie).') % (
                    version.employee_id.name, version.contract_date_end),
                user_id=version._dz_alert_user().id,
            )

    # =========================================================================
    # SURCHARGE CONTRAINTES ODOO - Permettre suppression/archivage
    # =========================================================================
    def unlink(self):
        """Permet la suppression des contrats meme si c'est le dernier

        Note: Odoo natif empeche la suppression du dernier contrat d'un employe.
        Cette surcharge permet plus de flexibilite pour la gestion algerienne.
        """
        # Sauvegarder les employes avant suppression pour nettoyer current_version_id
        employees = self.mapped('employee_id')
        result = super(HrVersion, self).unlink()
        # Mettre a jour current_version_id si necessaire
        for employee in employees:
            if employee.exists():
                remaining = employee.version_ids.filtered('active')
                if remaining:
                    employee.sudo().current_version_id = remaining[0]
                elif not employee.current_version_id or not employee.current_version_id.exists():
                    # Creer un nouveau brouillon pour eviter les erreurs hr.employee.public
                    new_version = self.sudo().create({
                        'employee_id': employee.id,
                        'company_id': employee.company_id.id,
                        'date_version': self._unique_date_for(employee),
                        'state': 'draft',
                    })
                    employee.sudo().current_version_id = new_version.id
        return result

    def _unique_date_for(self, employee):
        """Retourne une date_version unique pour l'employe (today, ou today+N si déjà prise)."""
        from datetime import timedelta
        candidate = fields.Date.today()
        existing_dates = set(
            self.sudo().search([
                ('employee_id', '=', employee.id),
                ('active', '=', True),
            ]).mapped('date_version')
        )
        while candidate in existing_dates:
            candidate += timedelta(days=1)
        return candidate

    def write(self, vals):
        """Surcharge write() pour:
        - Mettre a jour l'etat de periode d'essai
        - Permettre l'archivage des contrats meme si c'est le dernier
        """
        # Cas special: archivage - creer le brouillon AVANT pour satisfaire
        # la contrainte native "Cannot archive the only active record of an employee"
        if 'active' in vals and not vals['active']:
            employees = self.mapped('employee_id')
            for version in self:
                if len(version.employee_id.version_ids.filtered('active')) == 1:
                    new_version = self.sudo().create({
                        'employee_id': version.employee_id.id,
                        'company_id': version.employee_id.company_id.id,
                        'date_version': self._unique_date_for(version.employee_id),
                        'state': 'draft',
                    })
                    version.employee_id.sudo().current_version_id = new_version.id
            result = super().write(vals)
            # Mettre a jour current_version_id si une autre version active existe
            for employee in employees:
                if employee.exists():
                    remaining = employee.version_ids.filtered('active')
                    if remaining:
                        employee.sudo().current_version_id = remaining[0]
            return result

        # Cas special: changement d'employe - creer un brouillon pour l'employe
        # original avant de reassigner, pour satisfaire la contrainte native
        if 'employee_id' in vals:
            for version in self.filtered(
                lambda v: v.employee_id.id != vals['employee_id']
                and len(v.employee_id.version_ids.filtered('active')) == 1
            ):
                self.sudo().create({
                    'employee_id': version.employee_id.id,
                    'company_id': version.employee_id.company_id.id,
                    'date_version': self._unique_date_for(version.employee_id),
                    'state': 'draft',
                })

        result = super().write(vals)

        # Le statut est celui du contrat entier : signé ou résilié pour toutes ses périodes.
        if vals.get('state') and not self.env.context.get('dz_same_contract'):
            for version in self:
                (version._dz_contract_periods() - self).with_context(dz_same_contract=True).write(
                    {'state': vals['state']})

        # Mettre a jour l'etat de periode d'essai si date debut change
        if 'contract_date_start' in vals:
            for version in self:
                version._update_trial_state()

        return result
