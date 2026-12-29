"""Jours et heures du mois d'un contrat : ils divisent le salaire (absence, retard, heure sup.).

Une seule source, le planning, lu à chaque fois. Le contrat en gardait une copie, qui restait à
22 jours quand les RH ajoutaient le samedi au même planning. Seul un chiffre saisi exprès par
les RH le remplace, et il se voit comme tel.
"""
from collections import namedtuple

from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import float_compare, float_repr

Month = namedtuple('Month', 'days hours')


class HrVersion(models.Model):
    _inherit = 'hr.version'

    working_days_per_month = fields.Integer(
        string='Jours ouvrables / mois', compute='_compute_dz_month', compute_sudo=True,
        help="Lus dans le planning : 22 pour 5 jours par semaine, 26 pour 6. Le salaire est divisé par ce "
             "nombre pour retenir une journée d'absence.")
    monthly_hours = fields.Float(
        string='Heures mensuelles', compute='_compute_dz_month', compute_sudo=True, digits=(8, 2),
        help="Lues dans le planning : heures par semaine × 52 / 12, soit 173,33 pour 40 h.")
    dz_days_typed = fields.Integer(
        string='Jours saisis à part', groups='hr.group_hr_user', tracking=True,
        help="À laisser à 0 : le planning fait foi. Un autre nombre le remplace pour ce contrat seulement.")
    dz_hours_typed = fields.Float(
        string='Heures saisies à part', digits=(8, 2), groups='hr.group_hr_user', tracking=True,
        help="À laisser à 0 : le planning fait foi. Un autre nombre le remplace pour ce contrat seulement.")
    dz_typed_info = fields.Char(compute='_compute_dz_month', compute_sudo=True)
    dz_days_schedule = fields.Integer(string='Jours du planning', compute='_compute_dz_month', compute_sudo=True)
    dz_hours_schedule = fields.Float(
        string='Heures du planning', compute='_compute_dz_month', compute_sudo=True, digits=(8, 2))

    # ── Mise à jour : l'ancienne copie, quand elle ne correspond plus au planning ──
    dz_days_before = fields.Integer(string='Jours avant', readonly=True, groups='hr.group_hr_user')
    dz_hours_before = fields.Float(string='Heures avant', readonly=True, digits=(8, 2), groups='hr.group_hr_user')
    dz_month_review = fields.Selection(
        [('to_check', 'À vérifier'), ('decided', 'Décidé')], string='Jours et heures du mois', readonly=True,
        index='btree_not_null', groups='hr.group_hr_user')
    dz_old_number_hint = fields.Char(string='Origine probable', compute='_compute_dz_old_number', compute_sudo=True)
    dz_day_amount_before = fields.Float(
        string="Une journée d'absence, avant", compute='_compute_dz_old_number', compute_sudo=True, digits=(16, 2),
        groups='hr.group_hr_manager')
    dz_day_amount_schedule = fields.Float(
        string="Une journée d'absence, planning", compute='_compute_dz_old_number', compute_sudo=True, digits=(16, 2),
        groups='hr.group_hr_manager')

    # ── La source ────────────────────────────────────────────────────────────

    def _dz_month_without_schedule(self):
        """Contrat sans planning. La paie y met les nombres de la société."""
        return Month(22.0, 173.33)

    def _dz_month_schedule(self):
        """Ce que donne le planning, à défaut la société."""
        self.ensure_one()
        calendar, default = self.resource_calendar_id, self._dz_month_without_schedule()
        if not calendar:
            return default
        return Month(float(round(calendar._get_days_per_week() * 52 / 12)) or default.days,
                     round(calendar.hours_per_week * 52 / 12, 2) or default.hours)

    def _dz_month(self):
        """Jours et heures du mois de ce contrat. Paie, simulation, clôture et écrans passent par ici."""
        self.ensure_one()
        version, schedule = self.sudo(), self.sudo()._dz_month_schedule()
        return Month(float(version.dz_days_typed) or schedule.days, version.dz_hours_typed or schedule.hours)

    @staticmethod
    def _dz_hours_label(hours):
        return float_repr(hours, 2).replace('.', ',')

    @api.depends('dz_days_typed', 'dz_hours_typed', 'resource_calendar_id.hours_per_week',
                 'resource_calendar_id.two_weeks_calendar', 'resource_calendar_id.attendance_ids.dayofweek',
                 'resource_calendar_id.attendance_ids.hour_from', 'resource_calendar_id.attendance_ids.hour_to',
                 'resource_calendar_id.attendance_ids.day_period', 'resource_calendar_id.attendance_ids.week_type')
    def _compute_dz_month(self):
        for version in self:
            month, schedule = version._dz_month(), version._dz_month_schedule()
            version.working_days_per_month, version.monthly_hours = round(month.days), month.hours
            version.dz_days_schedule, version.dz_hours_schedule = round(schedule.days), schedule.hours
            typed = []
            if version.dz_days_typed:
                typed.append(_("%(typed)s jours saisis à part, le planning en donne %(schedule)s",
                               typed=version.dz_days_typed, schedule=round(schedule.days)))
            if version.dz_hours_typed:
                typed.append(_("%(typed)s h saisies à part, le planning en donne %(schedule)s",
                               typed=self._dz_hours_label(version.dz_hours_typed),
                               schedule=self._dz_hours_label(schedule.hours)))
            version.dz_typed_info = ' ; '.join(typed)

    @api.constrains('dz_days_typed', 'dz_hours_typed')
    def _check_dz_typed(self):
        for version in self:
            if not 0 <= version.dz_days_typed <= 31 or not 0 <= version.dz_hours_typed <= 744:
                raise ValidationError(_(
                    "Jours et heures saisis à part : de 0 à 31 jours et de 0 à 744 heures par mois. "
                    "0 : le planning fait foi."))

    # ── L'ancienne copie : montrée aux RH, jamais tranchée à leur place ─────

    def _dz_old_numbers_differ(self):
        """(les jours diffèrent, les heures diffèrent) de ce que donne le planning."""
        self.ensure_one()
        version, schedule = self.sudo(), self.sudo()._dz_month_schedule()
        return (bool(version.dz_days_before) and version.dz_days_before != round(schedule.days),
                bool(version.dz_hours_before)
                and float_compare(version.dz_hours_before, schedule.hours, precision_digits=2) != 0)

    def _dz_flag_old_numbers(self, always=None):
        """À la mise à jour : contrats en cours ou à venir (le mois dernier n'est pas toujours payé)
        dont l'ancien chiffre n'est pas celui du planning. `always` : quelle que soit la date."""
        since = fields.Date.context_today(self).replace(day=1) - relativedelta(months=1)
        always = always or self.browse()
        for version in self.sudo().filtered(lambda v: v.dz_month_review != 'decided' and v.employee_id):
            concerned = version in always or (
                version.contract_date_start and (not version.date_end or version.date_end >= since))
            differs = any(version._dz_old_numbers_differ())
            version.dz_month_review = 'to_check' if concerned and differs else False

    @api.depends('dz_days_before', 'wage', 'resource_calendar_id', 'working_days_per_month')
    def _compute_dz_old_number(self):
        for version in self:
            before, schedule = version.sudo().dz_days_before, version.sudo()._dz_month_schedule()
            wage = version.sudo().wage or 0.0
            version.dz_day_amount_before = wage / before if before else 0.0
            version.dz_day_amount_schedule = wage / schedule.days
            # Avant, une semaine de cinq nuits comptait six jours : ceux que la nuit touche, la nuit
            # saisie depuis en une ligne (22 h - 30 h) touche aussi le lendemain.
            lines = version.resource_calendar_id.attendance_ids.filtered(lambda a: not a.display_type)
            weeks = 2 if version.resource_calendar_id.two_weeks_calendar else 1
            touched = len({(a.week_type, (int(a.dayofweek) + n) % 7)
                           for a in lines for n in range(2 if a.hour_to > 24 else 1)}) / weeks
            if not version.resource_calendar_id:
                hint = _("Sans planning : nombre de la société")
            elif before and before != round(schedule.days) and before == round(touched * 52 / 12):
                hint = _("Ancien calcul des nuits")
            else:
                hint = _("Planning changé, ou saisie à la main")
            version.dz_old_number_hint = hint

    def action_dz_follow_schedule(self):
        """« Suivre le planning » : l'ancien chiffre reste noté, il ne sert plus."""
        for version in self.filtered(lambda v: v.dz_month_review == 'to_check'):
            version.dz_month_review = 'decided'
            version._dz_log_decision(_("suit le planning"))

    def action_dz_keep_old_numbers(self):
        """« Garder l'ancien chiffre » : il devient une saisie à part, visible sur le contrat."""
        for version in self.filtered(lambda v: v.dz_month_review == 'to_check'):
            days, hours = version._dz_old_numbers_differ()
            version.write({'dz_month_review': 'decided',
                           'dz_days_typed': version.dz_days_before if days else 0,
                           'dz_hours_typed': version.dz_hours_before if hours else 0.0})
            version._dz_log_decision(_("garde l'ancien chiffre"))

    def _dz_log_decision(self, decision):
        self.message_post(body=_(
            "Jours et heures du mois : %(decision)s. Avant : %(days_before)s jours et %(hours_before)s h. "
            "Maintenant : %(days)s jours et %(hours)s h.", decision=decision, days_before=self.dz_days_before,
            hours_before=self._dz_hours_label(self.dz_hours_before), days=self.working_days_per_month,
            hours=self._dz_hours_label(self.monthly_hours)))

    def write(self, vals):
        """Un chiffre saisi, ou un autre planning : la question ne se pose plus."""
        result = super().write(vals)
        if {'dz_days_typed', 'dz_hours_typed', 'resource_calendar_id'} & vals.keys() and 'dz_month_review' not in vals:
            decided = self.sudo().filtered(lambda v: v.dz_month_review == 'to_check')
            if decided:
                decided.dz_month_review = 'decided'
        return result
