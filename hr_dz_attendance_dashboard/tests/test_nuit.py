"""Une nuit saisie en une ligne finit le lendemain : ni sa pause ni son congé ne passent à ce jour-là."""
from datetime import date, datetime, timedelta

from odoo.tests import tagged

from .test_bandeau_ecran import BandeauCase

DIMANCHE = date(2026, 10, 4)


@tagged('post_install', '-at_install', 'dz_nuit', 'dz_bandeau')
class TestNuit(BandeauCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        after = {day: str((int(day) + 1) % 7) for day in '60123'}
        cls.guards = cls.env['hr.employee'].create([{
            'name': name, 'tz': 'Africa/Algiers', 'attendance_manager_id': cls.user.id,
            'resource_calendar_id': cls.env['resource.calendar'].create({
                'name': name, 'tz': 'Africa/Algiers', 'attendance_ids': [
                    (0, 0, {'name': 'Nuit', 'dayofweek': after[day] if next_day else day, 'hour_from': start,
                            'hour_to': stop, 'day_period': period})
                    for day in '60123' for next_day, start, stop, period in lines]}).id}
            for name, lines in (
                ('Deux lignes', [(0, 22, 24, 'afternoon'), (1, 0, 2, 'morning'), (1, 2, 3, 'lunch'),
                                 (1, 3, 6, 'morning')]),
                ('Une ligne', [(0, 22, 26, 'afternoon'), (1, 2, 3, 'lunch'), (1, 3, 6, 'morning')]))])
        for guard in cls.guards:
            guard.version_id.write({'date_version': date(2026, 1, 1), 'contract_date_start': date(2026, 1, 1),
                                    'work_entry_source': 'attendance'})

    def test_the_pause_of_the_night(self):
        analysis = self.env['hr.dz.assiduity.analysis']
        two = datetime(2026, 10, 5, 2)
        for guard in self.guards:
            for fact in self.env['hr.dz.work.entry.engine'].day_facts(guard, DIMANCHE, DIMANCHE + timedelta(days=4)):
                late = timedelta(days=(fact['day'] - DIMANCHE).days)
                self.assertEqual(analysis._lunch_window(guard, fact), (two + late, two + late + timedelta(hours=1)),
                                 (guard.name, fact['day']))

    def test_on_leave_the_night_asked(self):
        leave_type = self.env['hr.leave.type'].create({
            'name': 'Congé de nuit', 'requires_allocation': False, 'leave_validation_type': 'no_validation'})
        leaves = self.env['hr.leave'].create([{
            'employee_id': guard.id, 'holiday_status_id': leave_type.id,
            'request_date_from': DIMANCHE, 'request_date_to': DIMANCHE} for guard in self.guards])
        self.assertEqual(set(leaves.mapped('state')), {'validate'})
        self.authenticate('presences_client_neuf', 'presences_client_neuf')
        counts = [self.make_jsonrpc_request('/biodoo_attendance/dashboard_stats', {
            'date_str': str(DIMANCHE + timedelta(days=n))})['leave_count'] for n in (-1, 0, 1)]
        self.assertEqual(counts, [0, 2, 0])
