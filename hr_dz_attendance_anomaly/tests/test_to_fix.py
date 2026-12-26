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
        employee = self.env['hr.employee'].create({'name': 'Oubli du soir', 'tz': 'Africa/Algiers'})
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
