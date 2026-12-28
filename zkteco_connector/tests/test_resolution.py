"""Du pointage brut à la présence : appariement, rafales, postes de nuit,
équivalence pointeuse / portail, verrou par journée.

Horaire de référence : Alger (UTC+1), dimanche-jeudi 8 h-12 h / 13 h-17 h ;
poste de nuit 22 h-6 h.
"""
from datetime import datetime, timedelta

from odoo.tests import TransactionCase, tagged


def utc(day, hour, minute=0):
    """Heure d'Alger → UTC naïf."""
    return datetime(2026, 10, day, hour, minute) - timedelta(hours=1)


class ResolutionCase(TransactionCase):
    """Deux employés (jour, nuit), une pointeuse et de quoi pointer."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        day_lines, night_lines = [], []
        for d in ('6', '0', '1', '2', '3'):
            day_lines += [(0, 0, {'name': 'M', 'dayofweek': d, 'hour_from': 8, 'hour_to': 12, 'day_period': 'morning'}),
                          (0, 0, {'name': 'A', 'dayofweek': d, 'hour_from': 13, 'hour_to': 17, 'day_period': 'afternoon'})]
            # Saisie réelle d'Odoo (hour_to borné à 24) : 22-24 le soir, 0-6 le lendemain (T32).
            night_lines += [(0, 0, {'name': 'Nuit', 'dayofweek': d, 'hour_from': 22, 'hour_to': 24, 'day_period': 'afternoon'}),
                            (0, 0, {'name': 'Nuit (fin)', 'dayofweek': str((int(d) + 1) % 7), 'hour_from': 0, 'hour_to': 6,
                                    'day_period': 'morning'})]
        Cal = cls.env['resource.calendar']
        cls.day_cal = Cal.create({'name': 'Jour', 'tz': 'Africa/Algiers', 'attendance_ids': day_lines})
        cls.night_cal = Cal.create({'name': 'Nuit', 'tz': 'Africa/Algiers', 'attendance_ids': night_lines})
        cls.device = cls.env['zkteco.device'].create({'serial_number': 'TEST0001', 'state': 'approved'})
        cls.Attlog = cls.env['zkteco.device.attlog']
        cls.day_emp = cls.env['hr.employee'].create({'name': 'Jour', 'zkteco_pin': '501', 'tz': 'Africa/Algiers',
                                                     'resource_calendar_id': cls.day_cal.id})
        cls.night_emp = cls.env['hr.employee'].create({'name': 'Nuit', 'zkteco_pin': '502', 'tz': 'Africa/Algiers',
                                                       'resource_calendar_id': cls.night_cal.id})

    def _device_punch(self, employee, ts, status=255):
        if self.device not in employee.zkteco_authorized_device_ids:
            employee.with_context(zkteco_commands_sent=True).zkteco_authorized_device_ids += self.device
        self.Attlog._store_or_process('TEST0001', employee.zkteco_pin, ts, status, '1')

    def _atts(self, employee):
        return self.env['hr.attendance'].search([('employee_id', '=', employee.id)], order='check_in')


@tagged('post_install', '-at_install', 'dz_attlog')
class TestResolution(ResolutionCase):

    def test_day_pairs_and_burst_is_ignored(self):
        for ts in (utc(5, 8), utc(5, 8, 0) + timedelta(seconds=20), utc(5, 12), utc(5, 13), utc(5, 17)):
            self._device_punch(self.day_emp, ts)
        atts = self._atts(self.day_emp)
        self.assertEqual([(a.check_in, a.check_out) for a in atts],
                         [(utc(5, 8), utc(5, 12)), (utc(5, 13), utc(5, 17))])
        self.assertEqual(self.Attlog.search_count([('employee_id', '=', self.day_emp.id), ('state', '=', 'ignored')]), 1)

    def test_night_shift_is_one_attendance(self):
        """22 h → 6 h le lendemain : UNE présence, pas une entrée et une sortie orphelines."""
        self._device_punch(self.night_emp, utc(5, 22))
        self._device_punch(self.night_emp, utc(6, 6))
        atts = self._atts(self.night_emp)
        self.assertEqual(len(atts), 1)
        self.assertEqual((atts.check_in, atts.check_out), (utc(5, 22), utc(6, 6)))
        self.assertFalse(self.Attlog.search([('employee_id', '=', self.night_emp.id), ('state', '=', 'anomaly')]))

    def test_portal_and_device_give_same_result(self):
        """Même suite de pointages → mêmes présences, qu'ils viennent du portail ou d'une pointeuse."""
        other = self.env['hr.employee'].create({'name': 'Portail', 'zkteco_pin': '503', 'tz': 'Africa/Algiers',
                                                'resource_calendar_id': self.day_cal.id})
        times = [utc(7, 8), utc(7, 12), utc(7, 13), utc(7, 17)]
        for ts in times:
            self._device_punch(self.day_emp, ts)
            self.Attlog._stage_portal(other, ts)
        dev = [(a.check_in, a.check_out) for a in self._atts(self.day_emp) if a.check_in >= utc(7, 0)]
        por = [(a.check_in, a.check_out) for a in self._atts(other)]
        self.assertEqual(dev, por)

    def test_work_day_of_night_punch(self):
        self._device_punch(self.night_emp, utc(5, 22))   # la nuit a bien commencé
        self.assertEqual(self.Attlog._work_day_of(self.night_emp, utc(6, 5)).day, 5,
                         "la sortie de 5 h appartient à la nuit commencée la veille")
        self.assertEqual(self.Attlog._work_day_of(self.day_emp, utc(6, 5)).day, 6)


@tagged('post_install', '-at_install', 'dz_attlog')
class TestNuitPuisJour(TransactionCase):
    """Passage nuit → jour sans repos : dimanche nuit (22-24 + lundi 0-6), puis
    lundi de jour 8-17. La sortie de 06:00 reste à la nuit de dimanche, l'entrée
    de 08:00 ouvre la journée de lundi : deux présences, aucun rejet."""

    def test_sortie_de_nuit_puis_entree_de_jour(self):
        cal = self.env['resource.calendar'].create({'name': 'Rotation', 'tz': 'Africa/Algiers', 'attendance_ids': [
            (0, 0, {'name': 'Nuit', 'dayofweek': '6', 'hour_from': 22, 'hour_to': 24, 'day_period': 'afternoon'}),
            (0, 0, {'name': 'Nuit (fin)', 'dayofweek': '0', 'hour_from': 0, 'hour_to': 6, 'day_period': 'morning'}),
            (0, 0, {'name': 'Jour', 'dayofweek': '0', 'hour_from': 8, 'hour_to': 17, 'day_period': 'morning'}),
        ]})
        device = self.env['zkteco.device'].create({'serial_number': 'TEST0002', 'state': 'approved'})
        emp = self.env['hr.employee'].create({'name': 'Rotation', 'zkteco_pin': '503', 'tz': 'Africa/Algiers',
                                              'resource_calendar_id': cal.id,
                                              'zkteco_authorized_device_ids': device.ids})
        Attlog = self.env['zkteco.device.attlog']
        # 2026-10-04 est un dimanche
        for ts in (utc(4, 22), utc(5, 6), utc(5, 8), utc(5, 17)):
            Attlog._store_or_process('TEST0002', '503', ts, 255, '1')
        self.assertEqual(Attlog._work_day_of(emp, utc(5, 6)).day, 4)
        self.assertEqual(Attlog._work_day_of(emp, utc(5, 8)).day, 5)
        atts = self.env['hr.attendance'].search([('employee_id', '=', emp.id)], order='check_in')
        self.assertEqual([(a.check_in, a.check_out) for a in atts],
                         [(utc(4, 22), utc(5, 6)), (utc(5, 8), utc(5, 17))])
        self.assertFalse(Attlog.search([('employee_id', '=', emp.id), ('state', '=', 'anomaly')]))


@tagged('post_install', '-at_install', 'dz_attlog')
class TestPauseNonPointee(TransactionCase):
    """T33 : horaire en « type de pointage obligatoire », pause 12:00-12:30 de
    l'horaire, mais le salarié ne pointe pas sa pause (règlement intérieur) :
    la pause est déduite. S'il la pointe (deux présences), rien n'est déduit en plus."""

    def test_pause_deduite_si_non_pointee(self):
        lines = []
        for d in ('6', '0', '1', '2', '3'):
            lines += [(0, 0, {'name': 'M', 'dayofweek': d, 'hour_from': 7.5, 'hour_to': 12, 'day_period': 'morning'}),
                      (0, 0, {'name': 'P', 'dayofweek': d, 'hour_from': 12, 'hour_to': 12.5, 'day_period': 'lunch'}),
                      (0, 0, {'name': 'A', 'dayofweek': d, 'hour_from': 12.5, 'hour_to': 16, 'day_period': 'afternoon'})]
        cal = self.env['resource.calendar'].create({'name': 'Atelier', 'tz': 'Africa/Algiers', 'attendance_ids': lines,
                                                    'zkteco_use_punch_state': True})
        emp = self.env['hr.employee'].create({'name': 'Atelier', 'tz': 'Africa/Algiers', 'resource_calendar_id': cal.id})
        Att = self.env['hr.attendance']
        one = Att.create({'employee_id': emp.id, 'check_in': utc(5, 7, 30), 'check_out': utc(5, 16)})
        self.assertAlmostEqual(one.worked_hours, 8.0, places=2)
        morning = Att.create({'employee_id': emp.id, 'check_in': utc(6, 7, 30), 'check_out': utc(6, 12)})
        afternoon = Att.create({'employee_id': emp.id, 'check_in': utc(6, 12, 30), 'check_out': utc(6, 16)})
        self.assertAlmostEqual(morning.worked_hours + afternoon.worked_hours, 8.0, places=2)


@tagged('post_install', '-at_install', 'dz_attlog')
class TestNuitPrevueNonFaite(TransactionCase):
    """Rotation non saisie : le salarié est resté sur l'horaire de nuit mais
    travaille le matin (06:00-14:00) toute la semaine. Aucune nuit n'a eu lieu :
    chaque matinée est une présence, rien n'est rejeté."""

    def test_matin_sur_horaire_de_nuit(self):
        lines = []
        for d in ('6', '0', '1', '2', '3'):
            lines += [(0, 0, {'name': 'Nuit', 'dayofweek': d, 'hour_from': 22, 'hour_to': 24, 'day_period': 'afternoon'}),
                      (0, 0, {'name': 'Nuit (fin)', 'dayofweek': str((int(d) + 1) % 7), 'hour_from': 0, 'hour_to': 6,
                              'day_period': 'morning'})]
        cal = self.env['resource.calendar'].create({'name': 'Nuit', 'tz': 'Africa/Algiers', 'attendance_ids': lines})
        device = self.env['zkteco.device'].create({'serial_number': 'TEST0003', 'state': 'approved'})
        emp = self.env['hr.employee'].create({'name': 'Matin', 'zkteco_pin': '504', 'tz': 'Africa/Algiers',
                                              'resource_calendar_id': cal.id,
                                              'zkteco_authorized_device_ids': device.ids})
        Attlog = self.env['zkteco.device.attlog']
        for day in (5, 6, 7):
            Attlog._store_or_process('TEST0003', '504', utc(day, 5, 55), 255, '1')
            Attlog._store_or_process('TEST0003', '504', utc(day, 14, 5), 255, '1')
        atts = self.env['hr.attendance'].search([('employee_id', '=', emp.id)], order='check_in')
        self.assertEqual([(a.check_in, a.check_out) for a in atts],
                         [(utc(d, 5, 55), utc(d, 14, 5)) for d in (5, 6, 7)])
        self.assertFalse(Attlog.search([('employee_id', '=', emp.id), ('state', '=', 'anomaly')]))
