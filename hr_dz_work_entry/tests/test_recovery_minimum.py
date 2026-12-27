"""Forfait : à partir de combien d'heures un jour de repos travaillé donne un repos.

De vrais pointages, avec les règles d'heures sup. algériennes : la première heure
d'un vendredi doit arriver jusqu'au droit, ou être payée si elle est sous le minimum."""
from datetime import date, datetime, timedelta

from freezegun import freeze_time

from odoo.exceptions import ValidationError
from odoo.tests.common import TransactionCase, tagged

VENDREDI, SAMEDI, LUNDI = date(2026, 10, 9), date(2026, 10, 10), date(2026, 10, 5)


@tagged('post_install', '-at_install', 'dz_recovery_minimum')
class TestRecoveryMinimum(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        clock = freeze_time('2026-10-15 12:00:00')
        clock.start()
        cls.addClassCleanup(clock.stop)
        cls.company = cls.env['res.company'].create({
            'name': 'Forfait', 'attendance_overtime_validation': 'no_validation'})
        cls.env.user.write({'company_ids': [(4, cls.company.id)], 'company_id': cls.company.id})
        cls.env = cls.env(context=dict(cls.env.context, allowed_company_ids=cls.company.ids))
        cls.calendar = cls.env['resource.calendar'].create({
            'name': 'Dimanche-jeudi', 'tz': 'Africa/Algiers', 'company_id': cls.company.id,
            'attendance_ids': [(5, 0, 0)] + [
                (0, 0, {'name': 'Jour', 'dayofweek': day, 'hour_from': 8, 'hour_to': 16, 'day_period': 'morning'})
                for day in '60123']})
        cls.employee = cls.env['hr.employee'].create({
            'name': 'Salarié', 'tz': 'Africa/Algiers', 'company_id': cls.company.id,
            'resource_calendar_id': cls.calendar.id})
        cls.employee.version_id.write({
            'date_version': date(2026, 1, 1), 'contract_date_start': date(2026, 1, 1),
            'resource_calendar_id': cls.calendar.id, 'work_entry_source': 'attendance'})
        cls.policy = cls.env['hr.attendance.policy'].create({
            'name': 'Forfait', 'company_id': cls.company.id, 'recovery_enabled': True,
            'recovery_basis': 'flat'})
        cls.employee.attendance_policy_id = cls.policy

    def _set(self, minimum, full):
        self.policy.write({'recovery_flat_minimum': minimum, 'recovery_flat_threshold': full})

    def _work(self, hours, day=VENDREDI):
        """Un vrai pointage à partir de 8 h (Alger), sans toucher aux heures sup."""
        start = datetime(day.year, day.month, day.day, 7)
        return self.env['hr.attendance'].create({
            'employee_id': self.employee.id, 'check_in': start, 'check_out': start + timedelta(hours=hours)})

    def _line(self, day=VENDREDI):
        return self.env['hr.attendance.overtime.line'].search(
            [('employee_id', '=', self.employee.id), ('date', '=', day)])

    def _right(self, day=VENDREDI):
        return self.env['hr.dz.recovery'].search([
            ('employee_id', '=', self.employee.id), ('date', '=', day), ('state', '!=', 'cancelled')])

    def _result(self, day=VENDREDI):
        """(jours de repos gagnés, prestations du jour)"""
        entries = self.env['hr.work.entry'].search([('employee_id', '=', self.employee.id), ('date', '=', day)])
        return (sum(self._right(day).mapped('hours')) / 8, {e.code: round(e.duration, 2) for e in entries})

    # ── Les trois réglages ───────────────────────────────────────────────────

    def _check_grid(self, minimum, full, expected):
        self._set(minimum, full)
        for hours, days in expected.items():
            with self.subTest(heures=hours):
                attendance = self._work(hours)
                # Payées avec leur majoration, ou majoration payée et temps rendu :
                # jamais les deux.
                self.assertEqual(self._result(), (days, {'MAJ50' if days else 'OT50': hours}))
                attendance.unlink()
                self.assertEqual(self._result(), (0, {}))

    def test_une_journee_des_la_premiere_heure(self):
        self._check_grid(1, 1, {0.5: 0, 1: 1, 3: 1, 7: 1})

    def test_demi_journee_entre_les_deux_seuils(self):
        self._check_grid(1, 4, {0.5: 0, 1: 0.5, 3: 0.5, 7: 1})

    def test_rien_avant_quatre_heures(self):
        self._check_grid(4, 4, {0.5: 0, 1: 0, 3: 0, 4: 1, 7: 1})

    def test_politique_existante_inchangee(self):
        self.assertEqual(self.policy.recovery_flat_minimum, 0.0)
        self.assertEqual(self.policy.recovery_flat_threshold, 4.0)
        self._work(0.5)
        self.assertEqual(self._result(), (0.5, {'MAJ50': 0.5}))

    def test_temps_reel_ignore_le_minimum(self):
        self._set(4, 4)
        self.policy.recovery_basis = 'worked'
        self._work(3)
        self.assertEqual(self._result(), (3 / 8, {'MAJ50': 3}))

    def test_deux_passages_du_meme_jour_s_additionnent(self):
        """40 min le matin et 40 min le soir : 1 h 20 travaillées, au-dessus d'une heure."""
        self._set(1, 4)
        for hour in (7, 17):
            start = datetime(2026, 10, 9, hour)
            self.env['hr.attendance'].create({
                'employee_id': self.employee.id, 'check_in': start, 'check_out': start + timedelta(minutes=40)})
        self.assertEqual(self._result()[0], 0.5)

    # ── Autres jours ─────────────────────────────────────────────────────────

    def test_jour_ferie(self):
        self.env['resource.calendar.leaves'].create({
            'name': 'Férié', 'company_id': self.company.id, 'resource_id': False,
            'work_entry_type_id': self.env['hr.work.entry.type'].search([], limit=1).id,
            'date_from': datetime(2026, 10, 4, 23), 'date_to': datetime(2026, 10, 5, 22, 59, 59)})
        self._set(2, 4)
        attendance = self._work(1, LUNDI)
        days, entries = self._result(LUNDI)
        self.assertEqual((days, entries.get('OT50')), (0, 1))
        attendance.check_out = datetime(2026, 10, 5, 10)
        days, entries = self._result(LUNDI)
        self.assertEqual((days, entries.get('MAJ50'), entries.get('OT50')), (0.5, 3, None))

    def test_heures_sup_d_un_jour_ouvre_non_concernees(self):
        self._set(4, 4)
        self.policy.recovery_overtime_mode = 'mixed'
        self._work(9, LUNDI)
        self.assertEqual(self._result(LUNDI), (1 / 8, {'WORK100': 8, 'MAJ50': 1}))

    # ── Choix des RH, droits déjà utilisés ───────────────────────────────────

    def test_choix_des_rh_prioritaire(self):
        self._set(1, 4)
        self._work(0.5)
        self._line().dz_compensation = 'mixed'
        self.assertEqual(self._result(), (0.5, {'MAJ50': 0.5}))
        self._line().dz_compensation = False
        self.assertEqual(self._result(), (0, {'OT50': 0.5}))
        self._work(7, SAMEDI)
        self._line(SAMEDI).dz_compensation = 'paid'
        self.assertEqual(self._result(SAMEDI), (0, {'OT50': 7}))

    def test_validation_en_attente_puis_accordee(self):
        """Heures sup. soumises à un responsable : rien avant son accord, tout après."""
        self.company.attendance_overtime_validation = 'by_manager'
        self._set(1, 1)
        self._work(1)
        self.assertEqual(self._result()[0], 0)
        self._line().action_approve()
        self.assertEqual(self._result(), (1, {'MAJ50': 1}))

    def test_seuil_change_les_droits_pris_ou_regles_ne_bougent_pas(self):
        """Un droit libre suit le nouveau réglage ; un droit pris ou payé reste, et
        ses heures ne sont pas payées une seconde fois."""
        self._set(0, 4)
        days = [date(2026, 10, 2), date(2026, 10, 3), VENDREDI, SAMEDI]
        for day in days:
            self._work(3, day)
        # Une journée prise le 14 : elle use les deux demi-journées qui expirent d'abord.
        leave = self.env['hr.leave'].create({
            'employee_id': self.employee.id, 'holiday_status_id': self.env['hr.dz.recovery']._leave_type().id,
            'request_date_from': date(2026, 10, 14), 'request_date_to': date(2026, 10, 14)})
        leave.sudo().action_approve()
        if leave.state != 'validate':
            leave.sudo().action_validate()
        self.env.invalidate_all()
        first, second, settled, free = (self._right(day) for day in days)
        self.assertEqual([right.taken_hours for right in (first, second, settled, free)], [4, 4, 0, 0])
        settled.action_pay()
        kept = first | second | settled
        before = [(right.hours, right.state, right.needs_review) for right in kept]
        self._set(4, 4)
        self.env['hr.dz.work.entry.engine'].sync(self.employee, date(2026, 10, 1), date(2026, 10, 12))
        self.assertEqual([(right.hours, right.state, right.needs_review) for right in kept], before)
        for right in kept:
            self.assertEqual(self._result(right.date)[1], {'MAJ50': 3}, "heures rendues, donc pas payées")
        self.assertEqual((free.state, self._result(SAMEDI)), ('cancelled', (0, {'OT50': 3})))

    # ── Réglage ──────────────────────────────────────────────────────────────

    def test_minimum_plus_grand_que_la_journee_refuse(self):
        with self.assertRaisesRegex(ValidationError, 'journée entière'):
            self._set(5, 4)
        self.policy.write({'recovery_basis': 'worked'})
        self._set(5, 4)

    def test_regle_dite_en_une_phrase(self):
        for minimum, full, sentence in (
                (1, 4, "Un jour de repos travaillé : rien sous 1 h, une demi-journée dès 1 h, une journée dès 4 h."),
                (1, 1, "Un jour de repos travaillé : rien sous 1 h, une journée dès 1 h."),
                (0, 4, "Un jour de repos travaillé : une demi-journée dès la première minute, une journée dès 4 h."),
                (0, 0, "Un jour de repos travaillé : une journée dès la première minute."),
                (1.5, 4, "Un jour de repos travaillé : rien sous 1 h 30, une demi-journée dès 1 h 30, une journée dès 4 h.")):
            self._set(minimum, full)
            self.assertEqual(self.policy.recovery_rule_label, sentence)
        self.policy.recovery_basis = 'worked'
        self.assertFalse(self.policy.recovery_rule_label)
