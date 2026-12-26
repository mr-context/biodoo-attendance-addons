"""Le premier écran d'un client : l'heure de la pointeuse est juste, la liste vide
se lit, les noms sont entiers (défauts D1, D2 et D8 du 26/12/2026)."""
from datetime import datetime, timedelta

from odoo import fields
from odoo.tests import HttpCase, tagged

ATTENDRE = """
    const until = (find, what) => new Promise((resolve, reject) => {
        const t0 = Date.now();
        (function poll() {
            const found = find();
            if (found) return resolve(found);
            if (Date.now() - t0 > 20000) return reject(new Error('introuvable : ' + what));
            setTimeout(poll, 100);
        })();
    });
"""


class BandeauCase(HttpCase):
    """Un responsable des présences encore sans salarié : ses vues sont vides, quelles
    que soient les présences déjà dans la base."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        groups = cls.env.ref('base.group_user') + cls.env.ref('hr_attendance.group_hr_attendance_officer')
        if 'zkteco.device' in cls.env:
            groups += cls.env.ref('zkteco_connector.group_zkteco_user')
            # Aucune pointeuse approuvée au départ, comme chez un nouveau client.
            cls.env['zkteco.device'].search([]).write({'state': 'pending'})
        cls.user = cls.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Présences du client neuf', 'login': 'presences_client_neuf',
            'password': 'presences_client_neuf', 'tz': 'Africa/Algiers',
            'group_ids': [(6, 0, groups.ids)]})

    def _pointeuse(self, **vals):
        if 'zkteco.device' not in self.env:
            self.skipTest('zkteco_connector absent')
        return self.env['zkteco.device'].create({
            'serial_number': 'BANDEAU0001', 'state': 'approved', 'device_kind': 'ta', **vals})

    def _presence(self, name, days_ago=0):
        employee = self.env['hr.employee'].create({
            'name': name, 'attendance_manager_id': self.user.id})
        start = fields.Datetime.now().replace(hour=7, minute=0, second=0) - timedelta(days=days_ago)
        return self.env['hr.attendance'].create({
            'employee_id': employee.id, 'check_in': start, 'check_out': start + timedelta(hours=8)})


@tagged('post_install', '-at_install', 'dz_bandeau')
class TestBandeauReponse(BandeauCase):

    def _stats(self):
        self.authenticate('presences_client_neuf', 'presences_client_neuf')
        return self.make_jsonrpc_request('/biodoo_attendance/dashboard_stats', {})

    def test_derniere_activite_envoyee_en_heure_universelle_explicite(self):
        """Sans indication, le navigateur lit l'heure universelle comme une heure
        locale : « il y a 1 h » en Algérie pour une pointeuse qui vient de parler."""
        seen = fields.Datetime.now() - timedelta(minutes=2)
        device = self._pointeuse(last_seen=seen)
        sent = next(d for d in self._stats()['device_status'] if d['id'] == device.id)['last_seen']
        parsed = datetime.fromisoformat(sent.replace('Z', '+00:00'))
        self.assertEqual(parsed.utcoffset(), timedelta(0), 'fuseau absent de %s' % sent)
        self.assertEqual(parsed.replace(tzinfo=None), seen)

    def test_pointeuse_jamais_vue(self):
        device = self._pointeuse(last_seen=False)
        self.assertIsNone(
            next(d for d in self._stats()['device_status'] if d['id'] == device.id)['last_seen'])

    def test_conseil_quand_la_liste_est_vide(self):
        """On ne dit « approuvez une pointeuse » que s'il n'y en a aucune."""
        device = self._pointeuse(state='pending')
        self.assertEqual(self._stats()['empty_hint'], 'approve_device')
        device.state = 'approved'
        self.assertEqual(self._stats()['empty_hint'], 'first_punch')
        device.state = 'offline'
        self.assertEqual(self._stats()['empty_hint'], 'first_punch')
        self._presence('Amine Haddad', days_ago=3)
        self.assertEqual(self._stats()['empty_hint'], 'no_match')

    def test_terminal_d_acces_ne_remplace_pas_une_pointeuse(self):
        self._pointeuse(device_kind='ac')
        self.assertEqual(self._stats()['empty_hint'], 'approve_device')


@tagged('post_install', '-at_install', 'dz_bandeau')
class TestBandeauEcran(BandeauCase):
    browser_size = '1280x720'

    def _ouvrir(self, url, code):
        self.browser_js(url, "(async () => {%s %s console.log('test successful');"
                             "})().catch((e) => console.error(e.message));" % (ATTENDRE, code),
                        ready="!!document.querySelector('.o_biodoo_dashboard')",
                        login='presences_client_neuf', timeout=90)

    # Le bandeau entier et l'aide biodoo, l'un sous l'autre ; rien de l'aide d'Odoo.
    VIDE_LISIBLE = """
        const help = await until(() => document.querySelector('.o_biodoo_empty'), "l'aide biodoo");
        if (!/pointeuse/i.test(help.innerText)) throw new Error('aide inattendue : ' + help.innerText);
        const odoo = document.querySelector('.o_view_nocontent');
        if (odoo) throw new Error("aide d'Odoo affichée : " + odoo.innerText);
        const banner = document.querySelector('.o_biodoo_dashboard').getBoundingClientRect();
        const box = help.getBoundingClientRect();
        if (box.top < banner.bottom) throw new Error("l'aide recouvre le tableau de bord");
        if (!box.height || box.bottom > window.innerHeight) throw new Error('aide hors de la fenêtre');
        if (document.querySelector('.o_view_sample_data')) throw new Error('présences fictives affichées');
    """

    def test_liste_vide(self):
        self._ouvrir('/odoo/attendances', self.VIDE_LISIBLE)

    def test_kanban_vide(self):
        action = self.env['ir.actions.act_window'].create({
            'name': 'Présences (kanban)', 'res_model': 'hr.attendance', 'view_mode': 'kanban,form',
            'help': '<p class="o_view_nocontent_smiling_face">Aide standard</p>'})
        self._ouvrir('/odoo/action-%d' % action.id, self.VIDE_LISIBLE)

    def test_noms_entiers_sur_un_ecran_de_1280(self):
        for name in ('Amine Haddad', 'Abderrahmane Benyoucef-Khelifa'):
            self._presence(name)
        self._ouvrir('/odoo/attendances', """
            for (let opened = 0; document.querySelectorAll('.o_data_row').length < 2; opened++) {
                const group = await until(
                    () => document.querySelector('.o_group_header:not(.o_group_open) .o_group_name'),
                    'un groupe à ouvrir');
                group.click();
                await until(() => document.querySelectorAll('.o_group_open').length > opened, 'le groupe ouvert');
            }
            const cells = [...document.querySelectorAll('.o_data_row td[name=employee_id]')];
            if (cells.length !== 2) throw new Error('présences affichées : ' + cells.length);
            for (const cell of cells) {
                if ([cell, ...cell.querySelectorAll('*')].some((e) => e.scrollWidth > e.clientWidth + 1
                        && getComputedStyle(e).overflowX !== 'visible')) {
                    throw new Error('nom coupé : ' + cell.innerText);
                }
            }
            const list = document.querySelector('.o_list_renderer');
            if (list.scrollWidth > list.clientWidth + 1) throw new Error('la liste déborde de l\\'écran');
        """)
