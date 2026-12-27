"""Décision des RH sur des heures sup., gardée à part de la ligne d'Odoo.

Odoo supprime puis recrée toutes les heures sup. de la semaine dès qu'un pointage de
cette semaine change : la ligne ne peut donc pas porter la mémoire de ce que les RH
ont décidé. La décision est écrite ici quand ils la prennent, et rendue à chaque
nouvelle ligne qui couvre les mêmes heures."""
from odoo import api, fields, models, _

EPSILON = 1e-4

COMPENSATIONS = [
    ('paid', 'Payée'),
    ('mixed', 'Majoration payée + repos'),
    ('recovered', 'Rendue en repos'),
]


class HrAttendanceOvertimeDecision(models.Model):
    _name = 'hr.attendance.overtime.decision'
    _description = 'Décision des RH sur des heures supplémentaires'
    _rec_name = 'employee_id'
    _order = 'date, time_start, id'

    employee_id = fields.Many2one('hr.employee', string='Employé', required=True, index=True, ondelete='cascade')
    company_id = fields.Many2one(related='employee_id.company_id', store=True, index=True, string='Société')
    date = fields.Date(string='Jour', required=True, index=True)
    time_start = fields.Datetime(string='Début')
    time_stop = fields.Datetime(string='Fin')
    amount_rate = fields.Float(string='Taux')
    duration = fields.Float(string='Heures constatées', help="Au moment de la décision.")
    manual_duration = fields.Float(string='Heures accordées')
    status = fields.Selection([
        ('to_approve', 'À approuver'), ('approved', 'Approuvées'), ('refused', 'Refusées'),
    ], string='Décision', required=True)
    dz_compensation = fields.Selection(COMPENSATIONS, string='Compensation')
    line_ids = fields.One2many('hr.attendance.overtime.line', 'dz_decision_id', string='Heures sup. concernées')
    outgrown = fields.Boolean(
        string='Dépassée', help="Les heures constatées dépassent maintenant celles que les RH avaient vues.")

    def _overlap(self, vals):
        """Durée commune (s) avec une ligne. Sans heures connues, le taux départage."""
        if not (self.time_start and self.time_stop and vals.get('time_start') and vals.get('time_stop')):
            return 1.0 if abs(self.amount_rate - vals.get('amount_rate', 1.0)) < EPSILON else 0.0
        start = max(self.time_start, fields.Datetime.to_datetime(vals['time_start']))
        return max(0.0, (min(self.time_stop, fields.Datetime.to_datetime(vals['time_stop'])) - start).total_seconds())

    def _best_for(self, vals):
        """La décision qui couvre le mieux cette ligne ; à égalité, celle du même
        taux, puis le refus : des heures refusées ne redeviennent pas payées seules."""
        covering = [(decision._overlap(vals), decision) for decision in self]
        covering = [(common, decision) for common, decision in covering if common > 0]
        if not covering:
            return self.browse()
        return max(covering, key=lambda item: (
            item[0], abs(item[1].amount_rate - vals.get('amount_rate', 1.0)) < EPSILON,
            item[1].status == 'refused'))[1]

    @api.model
    def _apply(self, vals_list):
        """Rend aux lignes qu'Odoo recrée ce que les RH avaient décidé."""
        decisions = self.sudo().search([
            ('employee_id', 'in', [vals['employee_id'] for vals in vals_list]),
            ('date', 'in', [vals['date'] for vals in vals_list])])
        by_day = decisions.grouped(lambda d: (d.employee_id.id, d.date))
        covered = {}
        for vals in vals_list:
            day = by_day.get((vals['employee_id'], fields.Date.to_date(vals['date'])))
            decision = day and day._best_for(vals)
            if decision:
                covered.setdefault(decision, []).append(vals)
        for decision, lines in covered.items():
            decision._give_to(lines)

    def _give_to(self, lines):
        """Une décision peut couvrir plusieurs lignes (heures coupées par un seuil)."""
        self.ensure_one()
        lines.sort(key=lambda vals: fields.Datetime.to_datetime(vals.get('time_start')) or fields.Datetime.now())
        found = sum(vals['duration'] for vals in lines)
        granted = found
        if self._is_corrected():
            # Durée corrigée par les RH : elle tient, sans dépasser les heures faites
            # quand ils l'avaient réduite.
            granted = self.manual_duration
            if granted < self.duration:
                granted = min(granted, found)
        status = self.status
        if status == 'to_approve' or (status == 'approved' and granted > self.manual_duration + EPSILON):
            status = False      # comme une nouvelle ligne : réglage de la société
        left = granted
        for vals in lines:
            vals['dz_decision_id'] = self.id
            vals['manual_duration'] = min(vals['duration'], left)
            left -= vals['manual_duration']
            if self.dz_compensation:
                vals['dz_compensation'] = self.dz_compensation
            if status:
                vals['status'] = status
        if left > EPSILON:
            lines[-1]['manual_duration'] += left
        self._tell_outgrown(found)

    def _is_corrected(self):
        return abs(self.manual_duration - self.duration) > EPSILON

    def _tell_outgrown(self, found):
        """Plus d'heures qu'au moment de la décision : dit une fois, sur la présence."""
        outgrown = found > self.duration + EPSILON
        if outgrown == self.outgrown:
            return
        self.outgrown = outgrown
        judged = self.status == 'refused' or self._is_corrected() or (
            self.status == 'approved' and self.company_id.attendance_overtime_validation == 'by_manager')
        if not (outgrown and judged):
            return
        attendance = self.env['hr.attendance'].sudo().search(
            [('employee_id', '=', self.employee_id.id), ('date', '=', self.date)], order='check_in desc', limit=1)
        said = dict(self._fields['status']._description_selection(self.env))[self.status].lower()
        attendance.message_post(body=_(
            "Heures sup. : %(before)s %(said)s par les RH, %(now)s constatées depuis la correction du "
            "pointage. À revoir.",
            before=self._hours_label(self.duration), said=said, now=self._hours_label(found)))

    @staticmethod
    def _hours_label(hours):
        minutes = round(hours * 60)
        return '%d h %02d' % divmod(minutes, 60) if minutes % 60 else '%d h' % (minutes // 60)
