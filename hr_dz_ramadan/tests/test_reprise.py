"""Reprise de l'ancien module hr_ramadan_schedule : ses horaires passent dans une
période « à vérifier », ses réglages sont coupés, les plannings ne bougent pas."""
from datetime import date, timedelta

from freezegun import freeze_time

from odoo import SUPERUSER_ID
from odoo.tests import tagged

from odoo.addons.hr_dz_ramadan import _reprendre_ancien_module

from .common import RamadanCase

JOUR = date(2026, 11, 10)


@tagged('post_install', '-at_install', 'dz_ramadan')
class TestReprise(RamadanCase):

    def setUp(self):
        super().setUp()
        # Colonnes de l'ancien module, comme sur une base où il a servi.
        self.env.cr.execute("""
            ALTER TABLE resource_calendar
                ADD COLUMN IF NOT EXISTS is_ramadan boolean, ADD COLUMN IF NOT EXISTS ramadan_mode varchar,
                ADD COLUMN IF NOT EXISTS ramadan_hour_from numeric, ADD COLUMN IF NOT EXISTS ramadan_hour_to numeric,
                ADD COLUMN IF NOT EXISTS ramadan_hour_from_female numeric,
                ADD COLUMN IF NOT EXISTS ramadan_hour_to_female numeric,
                ADD COLUMN IF NOT EXISTS ramadan_start_date date;
            ALTER TABLE resource_calendar_attendance
                ADD COLUMN IF NOT EXISTS original_hour_from numeric,
                ADD COLUMN IF NOT EXISTS original_hour_to numeric""")

    def _ancien(self, calendar, **vals):
        vals = dict({'is_ramadan': True, 'ramadan_mode': 'gender', 'ramadan_hour_from': 9, 'ramadan_hour_to': 16,
                     'ramadan_hour_from_female': 0, 'ramadan_hour_to_female': 15,
                     'ramadan_start_date': date(2026, 11, 9)}, **vals)
        self.env.cr.execute('UPDATE resource_calendar SET %s WHERE id = %%s' % ', '.join(
            '%s = %%s' % name for name in vals), [*vals.values(), calendar.id])
        self.env.invalidate_all()

    def _reprendre(self):
        """Comme à l'installation : contexte vide, rien en mémoire."""
        self.env.invalidate_all()
        _reprendre_ancien_module(self.env(user=SUPERUSER_ID, context={}))

    def _lignes(self, calendar):
        return [(l.dayofweek, l.day_period, l.hour_from, l.hour_to) for l in calendar.attendance_ids]

    def _reprises(self):
        return self.Period.search([('company_id', '=', self.company.id)])

    @freeze_time('2026-11-20 08:00:00')
    def test_reprise_sans_effet_avant_validation(self):
        autre = self._calendar('Autre', self._day_lines())
        self._ancien(self.calendar)
        self._ancien(autre)
        att = self._punch(self.femme, JOUR, 9, 15)
        avant = self._lignes(self.calendar)
        self._reprendre()
        period = self._reprises()
        self.assertEqual(len(period), 1, "mêmes horaires et même date : une seule période")
        self.assertEqual(period.calendar_ids, self.calendar | autre)
        self.assertEqual((period.date_from, period.date_to, period.state),
                         (date(2026, 11, 9), date(2026, 12, 8), 'to_check'))
        self.assertEqual((period.mode, period.hour_from, period.hour_to, period.hour_from_female,
                          period.hour_to_female), ('by_sex', 9, 16, 9, 15))
        self.assertEqual(self._lignes(self.calendar), avant)
        self.env.cr.execute('SELECT count(*) FROM resource_calendar WHERE is_ramadan')
        self.assertEqual(self.env.cr.fetchone()[0], 0)
        # Rien ne bouge tant que les RH n'ont pas validé.
        self.assertEqual(self._planned(self.femme, JOUR), [(8, 12), (13, 17)])
        self.assertEqual(att.early_leave_minutes, 120)
        self.assertFalse(period.refresh_ids)
        self.assertIn('À vérifier', self.calendar.dz_ramadan_notice)
        self.assertTrue(period.activity_ids, "les RH sont prévenus")
        period.action_apply()
        self.assertEqual(self._planned(self.femme, JOUR), [(9, 15)])
        self.assertEqual(att.early_leave_minutes, 0)

    @freeze_time('2026-11-20 08:00:00')
    def test_lignes_remplacees_par_l_ancien_module(self):
        """Heures normales mises de côté par l'ancien module : elles reviennent."""
        normales = self._lignes(self.calendar)
        self._ancien(self.calendar)
        self.env.cr.execute("""
            UPDATE resource_calendar_attendance SET original_hour_from = hour_from, original_hour_to = hour_to,
                   hour_from = 9, hour_to = 12.5 WHERE calendar_id = %s AND day_period = 'morning'""",
                            [self.calendar.id])
        self.env.invalidate_all()
        self.assertNotEqual(self._lignes(self.calendar), normales)
        self._reprendre()
        self.assertEqual(self._lignes(self.calendar), normales)

    @freeze_time('2026-11-20 08:00:00')
    def test_ancien_ramadan_termine_mode_deja_coupe(self):
        """Désactivé depuis, mais daté : on garde la trace de cette année-là."""
        self._ancien(self.calendar, is_ramadan=False, ramadan_start_date=date(2026, 2, 18), ramadan_mode='uniform')
        self._reprendre()
        period = self._reprises()
        self.assertEqual((period.date_from, period.mode, period.name), (date(2026, 2, 18), 'same', 'Ramadan 2026'))

    @freeze_time('2026-11-20 08:00:00')
    def test_ancien_module_jamais_regle(self):
        self._ancien(self.calendar, is_ramadan=False, ramadan_start_date=None, ramadan_hour_to=0)
        self._reprendre()
        self.assertFalse(self._reprises())

    @freeze_time('2026-11-20 08:00:00')
    def test_planning_commun_a_deux_societes(self):
        """Planning sans société : une période par société qui l'utilise."""
        autre = self.env['res.company'].create({'name': 'Autre société'})
        cal = self._calendar('Partagé', self._day_lines(), company_id=False)
        self._employee('Ici', 'male', cal)
        self._employee('Ailleurs', 'male', cal, company=autre)
        self._ancien(cal)
        self._reprendre()
        periods = self.Period.sudo().search([('calendar_ids', 'in', cal.ids)])
        self.assertEqual(periods.company_id, self.company | autre)
        self.assertEqual({p.date_to - p.date_from for p in periods}, {timedelta(days=29)})
