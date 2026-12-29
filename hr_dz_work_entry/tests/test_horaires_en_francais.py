"""D69 : l'écran « Horaires de travail » sans mots anglais."""
from datetime import date

from freezegun import freeze_time

from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install', 'dz_francais')
class TestHorairesEnFrancais(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if not cls.env['res.lang']._lang_get('fr_FR'):
            cls.skipTest(cls, 'français non installé')
        cls.Calendar = cls.env['resource.calendar'].with_context(lang='fr_FR')

    def test_the_form(self):
        arch = self.Calendar.get_view(self.env.ref('resource.resource_calendar_form').id, 'form')['arch']
        for english in ("Define Amount of Hours", "2 Week", "Switch to", "Do you confirm", "Required Full Time",
                        "Working Hours"):
            self.assertNotIn(english, arch)
        self.assertRegex(arch, "nombre d['’]heures par jour")       # notre traduction, ou celle d'Odoo

    def test_the_fields(self):
        described = self.Calendar.fields_get(['schedule_type', 'duration_based', 'attendance_ids_1st_week'])
        self.assertRegex(described['schedule_type']['string'], "^Type d['’]horaire$")
        self.assertRegex(dict(described['schedule_type']['selection'])['fully_fixed'], 'fixe')
        self.assertNotIn('Attendance', described['duration_based']['string'])
        self.assertNotIn('Week', described['attendance_ids_1st_week']['string'])

    def test_which_week_it_is(self):
        calendar = self.Calendar.create({'name': 'Deux semaines'})
        calendar.switch_calendar_type()
        for today, week_type, expected in (
                ('2026-10-06', 1, 'Du 05/10/2026 au 11/10/2026 : horaires de la deuxième semaine.'),
                ('2026-10-13', 0, 'Du 12/10/2026 au 18/10/2026 : horaires de la première semaine.')):
            with freeze_time(today):
                calendar.invalidate_recordset(['two_weeks_explanation'])
                self.assertEqual(calendar.attendance_ids.get_week_type(date.fromisoformat(today)), week_type)
                self.assertEqual(calendar.two_weeks_explanation, expected)
