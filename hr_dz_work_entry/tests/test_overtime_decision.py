"""Une décision des RH sur des heures sup. survit aux recalculs.

Odoo supprime puis recrée toutes les heures sup. de la semaine dès qu'un pointage
de cette semaine change : un refus redevenait « approuvé », une durée corrigée ou
un choix de compensation disparaissaient."""
from datetime import date, datetime

from odoo.tests.common import TransactionCase, new_test_user, tagged

LUNDI, MARDI = date(2026, 10, 5), date(2026, 10, 6)


def at(day, hour, minute=0):
    """Heure d'Alger → UTC naïf."""
    return datetime(day.year, day.month, day.day, hour - 1, minute)


@tagged('post_install', '-at_install', 'dz_overtime_decision')
class TestOvertimeDecision(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env['res.company'].create({
            'name': 'Décisions', 'attendance_overtime_validation': 'no_validation'})
        cls.env.user.write({'company_ids': [(4, cls.company.id)], 'company_id': cls.company.id})
        cls.env = cls.env(context=dict(cls.env.context, allowed_company_ids=cls.company.ids))
        cls.company = cls.company.with_env(cls.env)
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

    def _punch(self, day, start, stop):
        return self.env['hr.attendance'].create({
            'employee_id': self.employee.id, 'check_in': at(day, start), 'check_out': at(day, stop)})

    def _lines(self, day=LUNDI):
        return self.env['hr.attendance.overtime.line'].search(
            [('employee_id', '=', self.employee.id), ('date', '=', day)])

    def _paid(self, day=LUNDI):
        """Heures sup. qui partent en paie ce jour-là."""
        return round(sum(self.env['hr.work.entry'].search([
            ('employee_id', '=', self.employee.id), ('date', '=', day),
            ('work_entry_type_id.overtime_rate', '>', 1)]).mapped('duration')), 2)

    def _entries(self, day=LUNDI):
        """{code: heures} des prestations de ce jour."""
        return {entry.work_entry_type_id.code: round(entry.duration, 2) for entry in self.env['hr.work.entry'].search([
            ('employee_id', '=', self.employee.id), ('date', '=', day)])}

    # ── Travail normal : l'horaire, quelle que soit la décision (D42) ─────────

    def test_heure_refusee_absente_du_travail_normal(self):
        self._punch(LUNDI, 8, 19)
        self.assertEqual(self._entries(), {'WORK100': 8.0, 'OT50': 3.0})
        self._lines().action_refuse()
        self.assertEqual(self._entries(), {'WORK100': 8.0})
        self._lines().action_approve()
        self.assertEqual(self._entries(), {'WORK100': 8.0, 'OT50': 3.0})

    def test_heure_a_approuver_absente_du_travail_normal(self):
        self.company.attendance_overtime_validation = 'by_manager'
        self._punch(LUNDI, 8, 19)
        self.assertEqual(self._lines().status, 'to_approve')
        self.assertEqual(self._entries(), {'WORK100': 8.0})

    def test_heures_accordees_en_partie(self):
        """Trois heures faites, une accordée : les deux autres ne sont pas du travail normal."""
        self._punch(LUNDI, 8, 19)
        self._lines().manual_duration = 1.0
        self.assertEqual(self._entries(), {'WORK100': 8.0, 'OT50': 1.0})

    def test_jour_de_repos_refuse_reste_un_jour_de_presence(self):
        """Rien de prévu ce jour-là : la présence reste visible (panier, transport)."""
        vendredi = date(2026, 10, 9)
        self._punch(vendredi, 8, 13)
        self.assertEqual(self._entries(vendredi), {'OT50': 5.0})
        self._lines(vendredi).action_refuse()
        self.assertEqual(self._entries(vendredi), {'WORK100': 5.0})

    def test_journee_courte_sans_heure_sup_inchangee(self):
        self._punch(LUNDI, 8, 14)
        self.assertEqual(self._entries(), {'WORK100': 6.0})

    # ── Refus ────────────────────────────────────────────────────────────────

    def test_refus_garde_quand_un_autre_jour_change(self):
        self._punch(LUNDI, 8, 18)
        self.assertEqual((self._lines().status, self._paid()), ('approved', 2.0))
        self._lines().action_refuse()
        self.assertEqual(self._paid(), 0.0)
        self._punch(MARDI, 8, 16)
        self.assertEqual(self._lines().status, 'refused')
        self.assertEqual(self._paid(), 0.0)

    def test_refus_garde_quand_la_sortie_est_corrigee(self):
        attendance = self._punch(LUNDI, 8, 18)
        self._lines().action_refuse()
        for hour in (17, 19):
            attendance.check_out = at(LUNDI, hour)
            self.assertEqual((self._lines().duration, self._lines().status), (hour - 16, 'refused'))
            self.assertEqual(self._paid(), 0.0)

    def test_refus_garde_quand_la_sortie_est_effacee_puis_ressaisie(self):
        attendance = self._punch(LUNDI, 8, 18)
        self._lines().action_refuse()
        attendance.check_out = False
        self.assertFalse(self._lines())
        attendance.check_out = at(LUNDI, 18)
        self.assertEqual(self._lines().status, 'refused')
        attendance.unlink()
        self._punch(LUNDI, 8, 18)
        self.assertEqual(self._lines().status, 'refused', "présence supprimée puis ressaisie")

    def test_refus_puis_accord_le_dernier_mot_compte(self):
        attendance = self._punch(LUNDI, 8, 18)
        self._lines().action_refuse()
        attendance.check_out = False
        attendance.check_out = at(LUNDI, 18)
        self._lines().action_approve()
        self._punch(MARDI, 8, 16)
        self.assertEqual(self._lines().status, 'approved')
        attendance.check_out = False
        attendance.check_out = at(LUNDI, 18)
        self.assertEqual(self._lines().status, 'approved', "le refus d'avant ne revient pas")

    def test_refus_d_un_jour_ne_touche_pas_les_autres(self):
        self._punch(LUNDI, 8, 18)
        self._lines().action_refuse()
        self._punch(MARDI, 8, 18)
        self.assertEqual((self._lines(MARDI).status, self._paid(MARDI)), ('approved', 2.0))

    # ── Accord d'un responsable ──────────────────────────────────────────────

    def test_accord_garde_sauf_si_la_duree_augmente(self):
        self.company.attendance_overtime_validation = 'by_manager'
        attendance = self._punch(LUNDI, 8, 18)
        self.assertEqual(self._lines().status, 'to_approve')
        self._lines().action_approve()
        self._punch(MARDI, 8, 16)
        self.assertEqual(self._lines().status, 'approved')
        attendance.check_out = at(LUNDI, 17)
        self.assertEqual((self._lines().duration, self._lines().status), (1.0, 'approved'))
        messages = len(attendance.message_ids)
        attendance.check_out = at(LUNDI, 20)
        self.assertEqual((self._lines().duration, self._lines().status), (4.0, 'to_approve'),
                         "le responsable avait approuvé moins que cela")
        self.assertGreater(len(attendance.message_ids), messages, "dit dans le fil de la présence")

    def test_accord_garde_quand_la_duree_baisse_puis_revient(self):
        """Une pointeuse qui se resynchronise passe par des états intermédiaires."""
        self.company.attendance_overtime_validation = 'by_manager'
        attendance = self._punch(LUNDI, 8, 18)
        self._lines().action_approve()
        for hour in (17, 18):
            attendance.check_out = at(LUNDI, hour)
            self.assertEqual((self._lines().duration, self._lines().status), (hour - 16, 'approved'))

    def test_decision_prise_avant_la_mise_a_jour(self):
        """Refusée avec l'ancienne version : aucune décision gardée à part."""
        self._punch(LUNDI, 8, 18)
        self._lines().action_refuse()
        self._lines().dz_decision_id.unlink()
        self.assertEqual(self._lines().status, 'refused')
        self._punch(MARDI, 8, 16)
        self.assertEqual(self._lines().status, 'refused')

    def test_responsable_des_presences_sans_droit_rh(self):
        officer = new_test_user(
            self.env, 'responsable_hs', 'base.group_user,hr_attendance.group_hr_attendance_manager',
            company_id=self.company.id, company_ids=[(6, 0, self.company.ids)])
        attendance = self._punch(LUNDI, 8, 18)
        self._lines().with_user(officer).action_refuse()
        attendance.with_user(officer).check_out = at(LUNDI, 19)
        self.assertEqual((self._lines().duration, self._lines().status), (3.0, 'refused'))

    def test_heures_coupees_par_un_seuil(self):
        """50 % jusqu'à 10 h par jour, 100 % au-delà : une ligne devient deux."""
        beyond = self.env.ref('hr_dz_work_entry.overtime_rule_dz_beyond_schedule')
        ruleset = self.env['hr.attendance.overtime.ruleset'].create({
            'name': 'Deux taux', 'company_id': self.company.id, 'rate_combination_mode': 'max'})
        beyond.copy({'ruleset_id': ruleset.id})
        beyond.copy({'ruleset_id': ruleset.id, 'expected_hours_from_contract': False, 'expected_hours': 10,
                     'amount_rate': 2.0})
        self.employee.version_id.ruleset_id = ruleset
        attendance = self._punch(LUNDI, 8, 17)
        self._lines().action_refuse()
        attendance.check_out = at(LUNDI, 20)
        lines = self._lines()
        self.assertEqual(sorted(lines.mapped('amount_rate')), [1.5, 2.0])
        self.assertEqual({line.amount_rate: line.status for line in lines}, {1.5: 'refused', 2.0: 'approved'},
                         "les heures d'un autre créneau n'ont jamais été refusées")
        lines.action_refuse()
        lines.filtered(lambda l: l.amount_rate == 2).action_approve()
        self._punch(MARDI, 8, 16)
        self.assertEqual({line.amount_rate: line.status for line in self._lines()}, {1.5: 'refused', 2.0: 'approved'})

    # ── Durée corrigée, compensation ─────────────────────────────────────────

    def test_duree_corrigee_gardee(self):
        attendance = self._punch(LUNDI, 8, 18)
        self._lines().manual_duration = 1.5
        self._punch(MARDI, 8, 16)
        self.assertEqual((self._lines().manual_duration, self._paid()), (1.5, 1.5))
        attendance.check_out = at(LUNDI, 19)
        self.assertEqual((self._lines().duration, self._lines().manual_duration), (3.0, 1.5))
        attendance.check_out = at(LUNDI, 17)
        self.assertEqual(self._lines().manual_duration, 1.0, "jamais plus que les heures faites")

    def test_sans_decision_la_duree_suit_le_pointage(self):
        attendance = self._punch(LUNDI, 8, 18)
        attendance.check_out = at(LUNDI, 19)
        self.assertEqual((self._lines().status, self._lines().manual_duration, self._paid()), ('approved', 3.0, 3.0))

    def test_compensation_gardee_et_droit_a_repos_intact(self):
        self.company.attendance_policy_id.write({'recovery_enabled': True, 'recovery_overtime_mode': 'paid'})
        self._punch(LUNDI, 8, 18)
        self._lines().dz_compensation = 'recovered'
        right = self.env['hr.dz.recovery'].search([('employee_id', '=', self.employee.id)])
        self.assertEqual((len(right), self._paid()), (1, 0.0))
        self._punch(MARDI, 8, 16)
        self.assertEqual(self._lines().dz_compensation, 'recovered')
        self.assertEqual(self._paid(), 0.0)
        rights = self.env['hr.dz.recovery'].search([('employee_id', '=', self.employee.id)])
        self.assertEqual(rights, right, "le droit n'est ni annulé ni recréé")
        self.assertEqual((right.state, right.needs_review), ('active', False))
