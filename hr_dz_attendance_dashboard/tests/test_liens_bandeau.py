"""Les cartes du bandeau et l'écran Assiduité s'ouvrent pour un responsable des
présences seul : « Absents » et « Pauses non conformes » refusaient l'accès."""
from datetime import datetime, time, timedelta

import pytz

from odoo import fields
from odoo.tests import tagged

from .test_bandeau_ecran import ATTENDRE, BandeauCase


@tagged('post_install', '-at_install', 'dz_bandeau')
class TestLiensBandeau(BandeauCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user.group_ids = cls.env.ref('base.group_user') + cls.env.ref('hr_attendance.group_hr_attendance_officer')
        # Attendue tous les jours dès minuit, jamais pointée : absente quels que soient le jour et l'heure du test.
        calendar = cls.env['resource.calendar'].create({
            'name': 'Tous les jours (liens)', 'tz': 'Africa/Algiers', 'attendance_ids': [
                (0, 0, {'name': 'Journée', 'dayofweek': str(d), 'hour_from': 0, 'hour_to': 8,
                        'day_period': 'morning'}) for d in range(7)]})
        cls.employee = cls.env['hr.employee'].create({
            'name': 'Yasmine Absente', 'attendance_manager_id': cls.user.id, 'tz': 'Africa/Algiers',
            'resource_calendar_id': calendar.id})
        cls.employee.version_id.write({
            'contract_date_start': fields.Date.today() - timedelta(days=60),
            'resource_calendar_id': calendar.id, 'work_entry_source': 'attendance', 'state': 'active'})

    def test_modele_selon_les_droits(self):
        """La fiche complète est réservée aux RH ; les autres ont la fiche publique."""
        for groups, model in ((self.env['res.groups'], 'hr.employee.public'),
                              (self.env.ref('hr.group_hr_user'), 'hr.employee')):
            self.user.group_ids += groups
            self.authenticate('presences_client_neuf', 'presences_client_neuf')
            stats = self.make_jsonrpc_request('/biodoo_attendance/dashboard_stats', {})
            self.assertEqual(stats['employee_model'], model)
            data = self.make_jsonrpc_request(
                '/biodoo_attendance/employee_assiduity', {'employee_id': self.employee.id})
            self.assertEqual(data['employee_model'], model)

    def _click(self, card, expected):
        self.browser_js('/odoo/attendances', """(async () => {
            %s
            const card = () => [...document.querySelectorAll('.o_biodoo_stat_card')].find((el) =>
                el.querySelector('.o_biodoo_stat_label').textContent === '%s'
                && el.querySelector('.o_biodoo_stat_value').textContent.trim() !== '0');
            (await until(card, 'la carte')).click();
            const refusal = () => document.querySelector('.modal');
            const row = () => [...document.querySelectorAll('.o_data_row')].find((r) => r.textContent.includes('%s'));
            await until(() => refusal() || row(), 'la liste');
            if (refusal()) throw new Error('refus : ' + refusal().textContent.trim().slice(0, 200));
            row().querySelector('.o_data_cell').click();
            await until(() => refusal() || document.querySelector('.o_form_view'), 'la fiche');
            if (refusal()) throw new Error('refus : ' + refusal().textContent.trim().slice(0, 200));
            console.log('test successful');
        })().catch((e) => console.error(e.message));""" % (ATTENDRE, card, expected),
                        ready="!!document.querySelector('.o_biodoo_dashboard')",
                        login='presences_client_neuf', timeout=90)

    def test_absents(self):
        self._click('Absents', 'Yasmine Absente')

    def test_pauses_non_conformes(self):
        if 'zkteco.attendance.break' not in self.env:
            self.skipTest('zkteco_connector absent')
        # Midi du jour de la société : entre minuit et 1 h à Alger, l'heure universelle est encore la veille.
        today = pytz.utc.localize(fields.Datetime.now()).astimezone(pytz.timezone('Africa/Algiers')).date()
        noon = datetime.combine(today, time(11))
        self.env['zkteco.attendance.break'].create({
            'employee_id': self.employee.id, 'break_start': noon, 'break_end': noon + timedelta(hours=2),
            'duration_allowed': 1})
        self._click('Pauses non conformes', 'Yasmine Absente')
