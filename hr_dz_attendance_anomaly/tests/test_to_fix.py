# -*- coding: utf-8 -*-
"""File « À corriger » et réglage des anomalies sans code."""
from datetime import datetime

from freezegun import freeze_time

from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install', 'dz_to_fix')
class TestToFix(TransactionCase):

    def _queue(self):
        action = self.env.ref('hr_dz_attendance_anomaly.action_attendance_to_fix')
        from odoo.tools.safe_eval import safe_eval
        return self.env['hr.attendance'].search(safe_eval(action.domain))

    def test_missing_checkout_enters_queue_until_reviewed_or_fixed(self):
        employee = self.env['hr.employee'].create({'name': 'Oubli de sortie'})
        att = self.env['hr.attendance'].create({
            'employee_id': employee.id, 'check_in': datetime(2026, 10, 5, 7, 0)})
        self.assertIn(att, self._queue())
        att.action_mark_reviewed()
        self.assertNotIn(att, self._queue())
        att.check_out = datetime(2026, 10, 5, 7, 1)   # correction → réexaminé
        self.assertFalse(att.dz_reviewed)

    def test_threshold_rule_without_code(self):
        rule = self.env.ref('hr_dz_attendance_anomaly.anomaly_long_duration')
        rule.write({'detection_mode': 'standard', 'threshold_minutes': 600})
        self.assertIn('600 < worked_minutes', rule._effective_condition())
        rule.detection_mode = 'expert'
        self.assertEqual(rule._effective_condition(), rule.condition_code)

    def test_forgotten_checkout_arrives_when_the_day_is_over(self):
        """D18 : pointé à 8 h, rien ensuite. Dans la file le lendemain, sans autre pointage."""
        cron = self.env.ref('hr_dz_attendance_anomaly.ir_cron_forgotten_checkouts', raise_if_not_found=False)
        self.assertTrue(cron and cron.active)
        # Son planning à lui : celui de la société peut être dans un autre fuseau.
        calendar = self.env['resource.calendar'].create({'name': 'Journée', 'tz': 'Africa/Algiers'})
        employee = self.env['hr.employee'].create({
            'name': 'Oubli du soir', 'tz': 'Africa/Algiers', 'resource_calendar_id': calendar.id})
        with freeze_time('2026-10-05 07:00:00'):
            att = self.env['hr.attendance'].create({
                'employee_id': employee.id, 'check_in': datetime(2026, 10, 5, 7, 0)})
        with freeze_time('2026-10-05 20:00:00'):
            cron.ir_actions_server_id.run()
            self.assertNotIn(att, self._queue(), 'encore au travail, peut-être')
        with freeze_time('2026-10-06 05:00:00'):
            cron.ir_actions_server_id.run()
            self.assertIn(att, self._queue())
            self.assertEqual(att.anomaly_ids.filtered(lambda a: a.code == 'no_checkout').name, 'Sortie oubliée')
            att.action_mark_reviewed()
            cron.ir_actions_server_id.run()
            self.assertNotIn(att, self._queue(), 'vu : la tâche ne le remet pas')

    def test_night_shift_is_not_forgotten_at_one_am(self):
        lines = []
        for day in range(7):
            lines += [(0, 0, {'name': 'Nuit', 'dayofweek': str(day), 'hour_from': 22, 'hour_to': 24,
                              'day_period': 'afternoon'}),
                      (0, 0, {'name': 'Nuit (fin)', 'dayofweek': str(day), 'hour_from': 0, 'hour_to': 6,
                              'day_period': 'morning'})]
        calendar = self.env['resource.calendar'].create(
            {'name': 'Nuit', 'tz': 'Africa/Algiers', 'attendance_ids': lines})
        employee = self.env['hr.employee'].create({
            'name': 'Veilleur', 'tz': 'Africa/Algiers', 'resource_calendar_id': calendar.id})
        with freeze_time('2026-10-05 21:00:00'):
            att = self.env['hr.attendance'].create({
                'employee_id': employee.id, 'check_in': datetime(2026, 10, 5, 21, 0)})
        with freeze_time('2026-10-06 00:00:00'):
            self.env['hr.attendance']._cron_flag_forgotten_checkouts()
            self.assertNotIn(att, self._queue(), 'il est 1 h, il travaille')
        with freeze_time('2026-10-06 09:00:00'):
            self.env['hr.attendance']._cron_flag_forgotten_checkouts()
            self.assertIn(att, self._queue())

    def _late(self, stop=datetime(2026, 10, 5, 15, 0)):
        """Prévu 8 h - 16 h, arrivé à 9 h."""
        employee = self.env['hr.employee'].create({
            'name': 'En retard', 'tz': 'Africa/Algiers', 'contract_date_start': '2026-01-01',
            'resource_calendar_id': self.env['resource.calendar'].create({
                'name': '8 h - 16 h', 'tz': 'Africa/Algiers', 'attendance_ids': [(5, 0, 0)] + [
                    (0, 0, {'name': 'Jour', 'dayofweek': str(day), 'hour_from': 8, 'hour_to': 16,
                            'day_period': 'morning'}) for day in range(5)]}).id})
        att = self.env['hr.attendance'].create({
            'employee_id': employee.id, 'check_in': datetime(2026, 10, 5, 8, 0), 'check_out': stop})
        self.assertEqual(att.deduction_status, 'to_validate')
        self.assertIn(att, self._queue())
        return att

    def test_decided_line_leaves_the_queue(self):
        """D23 : retenir ou tolérer est la décision, pas besoin de « Marquer comme vu » en plus."""
        for decide in ('action_validate', 'action_refuse'):
            att = self._late()
            getattr(att.deduction_ids, decide)()
            self.assertNotIn(att, self._queue(), decide)
            att.deduction_ids.action_reset()
            self.assertIn(att, self._queue(), 'décision annulée : à décider de nouveau')

    def test_decided_line_stays_for_another_anomaly(self):
        att = self._late(stop=datetime(2026, 10, 6, 1, 0))     # 17 h de présence
        self.assertIn('long_duration', att.anomaly_ids.mapped('code'))
        att.deduction_ids.action_validate()
        self.assertIn(att, self._queue(), 'le retard est tranché, pas la durée excessive')

    def test_custom_late_rule_is_settled_by_the_decision(self):
        """Règle écrite par le client : la décision sur ses minutes suffit aussi."""
        self.env.ref('hr_dz_attendance_anomaly.anomaly_late').active = False
        self.env['hr.attendance.anomaly.type'].create({
            'name': 'Retard du matin', 'code': 'late_custom', 'detection_mode': 'expert',
            'condition_code': "late_min = 60\nresult = bool(scheduled_start and check_in > scheduled_start)"})
        att = self._late()
        att.deduction_ids.action_validate()
        self.assertNotIn(att, self._queue())

    def test_red_is_for_errors_only(self):
        """Encore au travail aujourd'hui : pas en rouge. Sortie oubliée : en rouge."""
        from odoo.tools.safe_eval import safe_eval
        from lxml import etree
        arch = etree.fromstring(self.env['hr.attendance'].get_view(
            self.env.ref('hr_dz_attendance_anomaly.hr_attendance_view_list_to_fix').id, 'list')['arch'])

        def red(att):
            return bool(safe_eval(arch.get('decoration-danger'), {
                'checkout_only': att.checkout_only, 'check_out': att.check_out, 'anomaly_ids': att.anomaly_ids.ids}))
        with freeze_time('2026-10-05 10:00:00'):
            att = self._late(stop=False)
            self.assertFalse(red(att))
        with freeze_time('2026-10-06 09:00:00'):
            self.env['hr.attendance']._cron_flag_forgotten_checkouts()
            self.assertTrue(red(att))
