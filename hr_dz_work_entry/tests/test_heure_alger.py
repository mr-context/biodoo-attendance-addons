"""D51 : installé sans navigateur (Windows), les horaires restaient en heure universelle.
8 h - 16 h voulait dire 9 h - 17 h à Alger : une heure de retard et une heure de trop, chaque jour."""
from datetime import date
from unittest.mock import patch

from odoo import fields
from odoo.tests import tagged

from .common import OvertimeCase, at

ALGER = 'Africa/Algiers'
LUNDI = date(2026, 10, 5)


@tagged('post_install', '-at_install', 'dz_heure')
class TestHeureAlger(OvertimeCase):

    def _company(self, name, country=None):
        return self.env['res.company'].with_context(tz=False).create({
            'name': name, 'country_id': country and self.env.ref(country).id})

    def _utc(self):
        """Une société comme le laissait l'installation Windows."""
        self.jour.tz = 'UTC'
        self.employee = self._employee('Samia Kaci', self.jour)
        self.employee.resource_id.tz = 'UTC'
        self.company.partner_id.tz = False

    # ── Nouvelle société, nouvel horaire ─────────────────────────────

    def test_nouvelle_societe(self):
        self.env.user.tz = False
        for country in ('base.dz', None):
            company = self._company('Neuve %s' % country, country)
            self.assertEqual((company.resource_calendar_id.tz, company.partner_id.tz), (ALGER, ALGER))
        self.assertNotEqual(self._company('Filiale', 'base.fr').resource_calendar_id.tz, ALGER)

    def test_nouvel_horaire_et_nouvel_employe(self):
        """Créés par un fichier importé ou un compte qui n'a pas de fuseau."""
        self.env.user.tz = False
        env = self.env(context=dict(self.env.context, tz=False))
        self.env.ref('base.user_admin').tz = False
        self.assertEqual(env['resource.calendar'].create({'name': 'Atelier'}).tz, ALGER)
        self.assertEqual(env['hr.employee'].create({'name': 'Import', 'resource_calendar_id': False}).tz, ALGER)

    def test_premiere_connexion_depuis_un_pc_mal_regle(self):
        """Odoo recopie l'heure du PC sur l'horaire à la première connexion de l'administrateur."""
        admin = self.env.ref('base.user_admin')
        admin.log_ids.sudo().unlink()
        calendar = admin.resource_calendar_id or self.env.ref('resource.resource_calendar_std')
        calendar.tz = ALGER
        calendar.company_id.country_id = self.env.ref('base.dz')
        admin.with_user(admin).with_context(allowed_company_ids=admin.company_id.ids).write({'tz': 'Europe/Moscow'})
        self.assertEqual((admin.tz, calendar.tz), ('Europe/Moscow', ALGER))

    # ── Mise à jour d'un client ──────────────────────────────────────

    def test_mise_a_jour(self):
        self._utc()
        paris = self._calendar('Paris', [('0', 8, 16)], tz='Europe/Paris')
        self.company._dz_set_algiers_hours()
        self.assertEqual((self.jour.tz, self.employee.tz, self.company.partner_id.tz), (ALGER, ALGER, ALGER))
        self.assertEqual(paris.tz, 'Europe/Paris', 'un fuseau choisi reste')

    def test_societe_etrangere_non_touchee(self):
        self._utc()
        self.company.country_id = self.env.ref('base.fr')
        self.env['res.company'].search([])._dz_set_algiers_hours()
        self.assertEqual((self.jour.tz, self.employee.tz), ('UTC', 'UTC'))

    def test_etats_unis_par_defaut(self):
        """Sans pays, la comptabilité d'Odoo écrit « États-Unis » sur la société : personne ne l'a choisi."""
        if 'chart_template' not in self.env['res.company']._fields:
            self.skipTest("comptabilité pas installée")
        self._utc()
        self.company.country_id = self.env.ref('base.us')
        self.company._dz_set_algiers_hours()
        self.assertEqual(self.jour.tz, 'UTC', 'choisi : une vraie société étrangère')
        self.company.chart_template = 'generic_coa'
        self.company._dz_set_algiers_hours()
        self.assertEqual(self.jour.tz, ALGER)

    # ── Les jours déjà calculés ──────────────────────────────────────

    def test_les_jours_deja_calcules_ne_bougent_pas(self):
        """8 h - 12 h 30 avec une pause à midi : 4 h. En heure universelle, la pause tombait à 13 h : 4 h 30."""
        self.jour = self._calendar('Pause', [line for day in '60123' for line in (
            (day, 8, 12), (day, 12, 13, 'lunch'), (day, 13, 17))])
        self._utc()
        punch = self._punch(self.employee, LUNDI, 8, 12)
        punch.check_out = at(LUNDI, 12, 30)
        self.assertEqual(self._entries(self.employee, LUNDI), {'WORK100': 4.5})
        with self.assertLogs('odoo.addons.hr_dz_work_entry.models.res_company', 'WARNING') as logs:
            self.company._dz_set_algiers_hours()
        self.assertIn('recalculer_mois.py', logs.output[-1], 'le journal dit que ces jours restent à refaire')
        with patch.object(fields.Date, 'context_today', lambda *args, **kwargs: date(2026, 10, 7)):
            self.engine._cron_sync_recent()
        self.assertEqual(self._entries(self.employee, LUNDI), {'WORK100': 4.5}, 'pas sans accord')
        self.engine.schedule_changed(self.employee, LUNDI, LUNDI)
        self.assertEqual(self._entries(self.employee, LUNDI), {'WORK100': 4.0}, "refait par l'outil")
