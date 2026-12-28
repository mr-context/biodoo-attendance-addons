
from odoo import models, fields, api, _
from odoo.exceptions import UserError, ValidationError
from lxml import etree
import re


class HrEmployee(models.Model):
    _inherit = 'hr.employee'


    # =========================================================================
    # COMPLETION DU PROFIL
    # =========================================================================
    profile_completion = fields.Integer(
        string='Complétion du profil',
        compute='_compute_profile_completion',
        help="Part remplie de ce que les documents, les déclarations et la paie lisent sur la fiche "
             "de cet employé.",
    )

    def _dz_profile_fields(self):
        """Ce qu'il faut remplir pour CET employé : seulement ce qu'un document, une déclaration ou
        la paie lit. Chaque ligne est un tuple de champs dont un seul suffit. Ni case à cocher, ni
        nombre : « non » et zéro sont des réponses. Un module qui lit autre chose l'ajoute ici."""
        self.ensure_one()
        names = ['civilite_id', 'nom_famille', 'prenom', 'sex', 'birthday', 'place_of_birth', 'country_id',
                 'private_street', 'private_city', 'department_id', 'job_id', 'contract_date_start']
        names += ['passport_id', 'permit_no'] if self._dz_is_foreigner() else ['identification_id']
        if self.emp_declare:
            names.append('ssnid')
        return [(name,) for name in names]

    def _dz_is_foreigner(self):
        self.ensure_one()
        return bool(self.country_id) and self.country_id.code != 'DZ'

    def _dz_profile_status(self):
        """[(champs, rempli)]. Un champ que l'utilisateur n'a pas le droit de voir ne compte pas."""
        self.ensure_one()
        readable = [tuple(name for name in names if self._has_field_access(self._fields[name], 'read'))
                    for names in self._dz_profile_fields()]
        return [(names, any(self[name] for name in names)) for names in readable if names]

    def _compute_profile_completion(self):
        for employee in self:
            status = employee._dz_profile_status()
            employee.profile_completion = round(100 * sum(filled for _names, filled in status) / len(status)) if status else 0

    def action_show_profile_completion_missing(self):
        """Ouvre une fenêtre listant les champs manquants pour compléter le profil."""
        self.ensure_one()
        arch = etree.fromstring(self.get_view(view_type='form')['arch'])
        labels = self.fields_get(attributes=['string'])

        def label(name):
            # Le mot de la fiche : dans un groupe, le libellé donné par la vue remplace celui du champ.
            shown = arch.xpath("//group/field[@name='%s']/@string" % name)
            return shown[0] if shown else labels[name]['string']

        missing_lines = []
        for names, filled in self._dz_profile_status():
            if not filled:
                pages = arch.xpath("//field[@name='%s']/ancestor::page[1]/@string" % names[0])
                missing_lines.append((_(' ou ').join(label(name) for name in names),
                                      pages[0] if pages else _("Général")))
        wizard = self.env['hr.employee.profile.completion.wizard'].create({
            'employee_id': self.id,
            'line_ids': [
                (0, 0, {'name': name, 'tab': tab}) for name, tab in missing_lines
            ],
        })
        return {
            'type': 'ir.actions.act_window',
            'name': _('Complétion du profil'),
            'res_model': 'hr.employee.profile.completion.wizard',
            'view_mode': 'form',
            'res_id': wizard.id,
            'target': 'new',
        }

    # =========================================================================
    # IDENTIFICATION
    # =========================================================================
    civilite_id = fields.Many2one(
        'hr.civilite',
        string='Civilité',
        groups='hr.group_hr_user,base.group_system',
    )
    matricule = fields.Char(
        string='Matricule',
        readonly=True,
        copy=False,
        index=True,
        help='Matricule interne généré automatiquement',
        groups='hr.group_hr_user,base.group_system',
    )
    _unique_matricule = models.UniqueIndex(
        '(matricule, company_id) WHERE matricule IS NOT NULL',
        'Ce matricule est déjà attribué dans cette société.',
    )
    matricule_old = fields.Char(
        string='Ancien matricule',
        help='Matricule précédent (migration)',
        groups='hr.group_hr_user,base.group_system',
    )

    # =========================================================================
    # NOM / PRÉNOM SÉPARÉS (convention : NOM EN MAJUSCULES Prénom mixte)
    # =========================================================================
    nom_famille = fields.Char(
        string='Nom de famille',
        help='Extrait automatiquement du champ Nom — mots entièrement en MAJUSCULES.',
        groups='hr.group_hr_user,base.group_system',
    )
    prenom = fields.Char(
        string='Prénom',
        help='Extrait automatiquement du champ Nom — mots avec casse mixte.',
        groups='hr.group_hr_user,base.group_system',
    )

    @api.onchange('name')
    def _onchange_name_split(self):
        """Détecte automatiquement nom/prénom depuis la casse du nom complet."""
        if self.name:
            nom, prenom = self._compute_nom_prenom(self.name)
            self.nom_famille = nom
            self.prenom = prenom

    def _apply_name_split(self, vals):
        """Applique la détection nom/prénom si name est fourni et les champs ne sont pas déjà renseignés."""
        if 'name' in vals and vals['name']:
            if not vals.get('nom_famille') and not vals.get('prenom'):
                nom, prenom = self._compute_nom_prenom(vals['name'])
                if nom:
                    vals['nom_famille'] = nom
                if prenom:
                    vals['prenom'] = prenom
        return vals

    def write(self, vals):
        self._apply_name_split(vals)
        follows = self.browse()
        if 'commune_naissance_id' in vals and 'place_of_birth' not in vals:
            follows = self.filtered(lambda e: e._dz_birthplace_follows(e.commune_naissance_id))
        result = super().write(vals)
        if follows:
            follows.write({'place_of_birth': follows[0].commune_naissance_id.name})
        return result

    @api.model
    def _compute_nom_prenom(self, full_name):
        """Convention : mots entièrement en MAJUSCULES = nom de famille,
        premier mot en casse mixte et suite = prénom.
        Exemples :
          'BEN ALI Mohamed'    → ('BEN ALI', 'Mohamed')
          'BOUZID Ahmed Nadir' → ('BOUZID', 'Ahmed Nadir')
        """
        words = (full_name or '').strip().split()
        nom_parts, prenom_parts = [], []
        in_prenom = False
        for word in words:
            if not in_prenom and word.isalpha() and word == word.upper():
                nom_parts.append(word)
            else:
                in_prenom = True
                prenom_parts.append(word)
        return ' '.join(nom_parts), ' '.join(prenom_parts)

    # =========================================================================
    # ETAT CIVIL ALGERIEN
    # =========================================================================
    name_ar = fields.Char(
        string='الاسم بالعربية',
        help='Nom complet en arabe tel qu\'il figure sur l\'acte de naissance ou la CNI',
        groups='hr.group_hr_user,base.group_system',
    )
    prenom_pere = fields.Char(
        string='Prénom du père',
        groups='hr.group_hr_user,base.group_system',
    )
    nom_prenom_mere = fields.Char(
        string='Nom et prénom de la mère',
        groups='hr.group_hr_user,base.group_system',
    )
    acte_naissance_num = fields.Char(
        string='N° Acte de naissance',
        groups='hr.group_hr_user,base.group_system',
    )
    date_naissance_presumee = fields.Boolean(
        string='Date présumée',
        help='Cocher si la date de naissance est présumée',
        groups='hr.group_hr_user,base.group_system',
    )

    # =========================================================================
    # PIECE D'IDENTITE (complète les champs natifs)
    # =========================================================================
    # Odoo natif a: identification_id, passport_id, passport_expiration_date
    pi_delivre_par = fields.Char(
        string="Carte d'identité délivrée par",
        help='Daira ou Wilaya ayant délivré la pièce d\'identité',
        groups='hr.group_hr_user,base.group_system',
    )
    pi_date_expiration = fields.Date(
        string="Carte d'identité valable jusqu'au",
        help='Date d\'expiration de la pièce d\'identité',
        groups='hr.group_hr_user,base.group_system',
    )

    # =========================================================================
    # LOCALISATION NAISSANCE
    # =========================================================================
    # Odoo natif a: place_of_birth, country_of_birth
    # Odoo natif a: private_state_id, private_city pour résidence
    wilaya_naissance_id = fields.Many2one(
        'res.country.state',
        string='Wilaya de naissance',
        domain="[('country_id.code', '=', 'DZ')]",
        groups='hr.group_hr_user,base.group_system',
    )
    commune_naissance_id = fields.Many2one(
        'res.city',
        string='Commune de naissance',
        domain="[('state_id', '=', wilaya_naissance_id)]",
        groups='hr.group_hr_user,base.group_system',
    )
    # La dernière commune choisie sur la fiche ouverte, pas encore enregistrée : dit si le lieu de
    # naissance vient d'elle ou d'une saisie à la main.
    commune_naissance_vue_id = fields.Many2one(
        'res.city', string='Commune choisie', store=False, groups='hr.group_hr_user,base.group_system')

    # =========================================================================
    # SECURITE SOCIALE / CNAS
    # =========================================================================
    # Odoo natif a: ssnid (Social Security Number)
    date_affiliation_cnas = fields.Date(
        string='Date affiliation CNAS',
        help='Date de première affiliation à la sécurité sociale',
        groups='hr.group_hr_user,base.group_system',
    )
    emp_declare = fields.Boolean(
        string='Déclaré CNAS',
        default=True,
        help='Employé déclaré auprès de la CNAS',
        groups='hr.group_hr_user,base.group_system',
    )

    # =========================================================================
    # SITUATION FAMILIALE IRG
    # =========================================================================
    # Odoo natif a: marital, children, spouse_complete_name, spouse_birthdate
    conjoint_travaille = fields.Boolean(
        string='Conjoint travaille',
        help='Si coché, l\'employé perd l\'abattement IRG de marié',
        groups='hr.group_hr_user,base.group_system',
    )
    nb_enfants_charge = fields.Integer(
        string='Enfants à charge',
        help='Nombre d\'enfants à charge pour allocations familiales (CNAS)',
        groups='hr.group_hr_user,base.group_system',
    )
    nb_enfants_scolarises = fields.Integer(
        string='Enfants scolarisés',
        default=0,
        help='Nombre d\'enfants scolarisés pour la prime de scolarité (3 000 DA en septembre)',
        groups='hr.group_hr_user,base.group_system',
    )

    # =========================================================================
    # SERVICE NATIONAL
    # =========================================================================
    service_national_id = fields.Many2one(
        'hr.service.national',
        string='Service national',
        help='Situation vis-à-vis du service national (hommes)',
        groups='hr.group_hr_user,base.group_system',
    )

    # =========================================================================
    # HANDICAP
    # =========================================================================
    is_handicap = fields.Boolean(
        string='Travailleur handicapé',
        help='Ouvre droit à réduction IRG et quota légal 1%',
        groups='hr.group_hr_user,base.group_system',
    )
    handicap_taux = fields.Float(
        string='Taux handicap (%)',
        groups='hr.group_hr_user,base.group_system',
    )

    # =========================================================================
    # CSP / PLACEMENT
    # =========================================================================
    csp_id = fields.Many2one(
        'hr.csp',
        string='Catégorie Socio-Prof.',
        groups='hr.group_hr_user,base.group_system',
    )
    type_placement_id = fields.Many2one(
        'hr.type.placement',
        string='Type de placement',
        groups='hr.group_hr_user,base.group_system',
    )

    # =========================================================================
    # COMPTE BANCAIRE
    # =========================================================================
    # Odoo natif a: bank_account_ids → res.partner.bank
    compte_ccp = fields.Char(
        string='N° CCP',
        help='Numéro de compte CCP (Algérie Poste)',
        groups='hr.group_hr_user,base.group_system',
    )

    # =========================================================================
    # METHODES
    # =========================================================================

    @api.model_create_multi
    def create(self, vals_list):
        # Un seul create : découpage nom/prénom puis matricule.
        for vals in vals_list:
            self._apply_name_split(vals)
            if vals.get('commune_naissance_id') and not vals.get('place_of_birth'):
                vals['place_of_birth'] = self.env['res.city'].browse(vals['commune_naissance_id']).name
            if not vals.get('matricule'):
                vals['matricule'] = self._generate_matricule(vals)
        return super().create(vals_list)

    def _generate_matricule(self, vals=None):
        """Génère le matricule selon la configuration de la société"""
        company = self.env['res.company'].browse(
            vals.get('company_id', self.env.company.id) if vals else self.company_id.id or self.env.company.id
        )

        # Obtenir la séquence
        if company.employee_sequence_id:
            sequence = company.employee_sequence_id._next()
        else:
            sequence = self.env['ir.sequence'].with_company(company).next_by_code('hr.employee.matricule')
            if not sequence:
                raise UserError(_(
                    "Aucune séquence de matricule pour %s : choisissez-en une dans la fiche de la société "
                    "(Séquence Matricule).", company.name))

        pattern = company.matricule_pattern or 'prefix_seq'
        separator = company.matricule_separator or '-'
        prefix = company.matricule_employeur or ''

        if pattern == 'prefix_seq':
            # Format: Préfixe-Séquence (ex: 12345-00001)
            if prefix:
                return f"{prefix}{separator}{sequence}"
            else:
                return sequence
        elif pattern == 'seq_only':
            # Format: Séquence seule (ex: EMP00001)
            return sequence
        elif pattern == 'year_seq':
            # Format: Année/Séquence (ex: 2024/00001)
            from datetime import date
            year = fields.Date.context_today(self).year
            return f"{year}{separator}{sequence}"
        else:
            # Custom ou fallback
            if prefix:
                return f"{prefix}{separator}{sequence}"
            return sequence

    def action_regenerate_matricule(self):
        """Regénère le matricule (action manuelle si nécessaire)"""
        for employee in self:
            if not employee.matricule:
                employee.matricule = employee._generate_matricule()

    @api.constrains('ssnid')
    def _check_ssnid_format(self):
        """Validation du format du numéro de sécurité sociale algérien (12 chiffres)"""
        for employee in self:
            if employee.ssnid:
                # Nettoyer les espaces et tirets
                ssnid_clean = re.sub(r'[\s\-]', '', employee.ssnid)
                if not re.match(r'^\d{12}$', ssnid_clean):
                    raise ValidationError(
                        _('Le numéro de sécurité sociale doit contenir 12 chiffres.\n'
                          'Format: AA MM WW NNNN S C\n'
                          '(Année/Mois/Wilaya/Numéro/Sexe/Clé)')
                    )

    @api.onchange('wilaya_naissance_id')
    def _onchange_wilaya_naissance(self):
        """Réinitialise la commune si la wilaya change"""
        if self.wilaya_naissance_id != self.commune_naissance_id.state_id:
            self.commune_naissance_id = False

    @api.onchange('commune_naissance_id')
    def _onchange_commune_naissance(self):
        if self._dz_birthplace_follows(self._origin.commune_naissance_id | self.commune_naissance_vue_id):
            self.place_of_birth = self.commune_naissance_id.name
        self.commune_naissance_vue_id = self.commune_naissance_id

    def _dz_birthplace_follows(self, former):
        """Le lieu de naissance, imprimé sur les documents, suit la commune corrigée. Tapé à la main
        (né à l'étranger, lieu plus précis), il ne bouge pas."""
        self.ensure_one()
        return not self.place_of_birth or self.place_of_birth in former.mapped('name')

    @api.onchange('job_id')
    def _onchange_job_id_csp(self):
        """Auto-remplit la CSP depuis le poste"""
        if self.job_id and self.job_id.csp_id:
            self.csp_id = self.job_id.csp_id

    def action_print_attestation_travail(self):
        """Imprime l'attestation de travail"""
        self.ensure_one()
        return self.env.ref('hr_dz_base.action_report_attestation_travail').report_action(self)

    def action_print_certificat_travail(self):
        """Imprime le certificat de travail"""
        self.ensure_one()
        return self.env.ref('hr_dz_base.action_report_certificat_travail').report_action(self)
