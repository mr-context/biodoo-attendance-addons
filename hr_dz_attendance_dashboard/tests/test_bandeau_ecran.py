"""Le premier écran d'un client : l'heure de la pointeuse est juste, la liste vide
se lit, les noms sont entiers, les jours se suivent, chaque société voit ses
pointeuses (défauts D1, D2, D8, D16 et D17 du 26/12/2026)."""
from datetime import datetime, timedelta

from freezegun import freeze_time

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

    def _stats(self, **params):
        self.authenticate('presences_client_neuf', 'presences_client_neuf')
        return self.make_jsonrpc_request('/biodoo_attendance/dashboard_stats', params)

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

    def test_pointeuses_de_la_societe_seulement(self):
        """D17 : la pointeuse d'une autre société n'a rien à faire dans le bandeau."""
        mine = self._pointeuse()
        # Une société déjà là si possible : en créer une demande tous les modules installés.
        other = (self.env['res.company'].search([('id', '!=', self.env.company.id)], limit=1)
                 or self.env['res.company'].create({'name': 'Autre société'}))
        theirs = self._pointeuse(serial_number='BANDEAU0002', company_id=other.id)
        shown = [d['id'] for d in self._stats()['device_status']]
        self.assertIn(mine.id, shown)
        self.assertNotIn(theirs.id, shown)

    def test_aujourd_hui_est_le_jour_de_la_societe(self):
        """D16 : à 0 h 30 en Algérie, il est encore la veille en heure universelle.
        Un utilisateur sans fuseau horaire voyait le tableau de bord d'hier."""
        self.user.tz = False
        for now, today in (('2026-12-25 23:30:00', '2026-12-26'), ('2026-12-26 22:30:00', '2026-12-26')):
            with self.subTest(heure_universelle=now), freeze_time(now):
                self.assertEqual(self._stats()['date'], today)


@tagged('post_install', '-at_install', 'dz_bandeau')
class TestBandeauEcran(BandeauCase):
    browser_size = '1280x720'

    def authenticate(self, user, password, *, browser=None, **kwargs):
        """Le navigateur à l'heure d'Alger. Odoo le lance en heure universelle, où une
        erreur de fuseau ne se voit pas."""
        if browser:
            browser._websocket_request(
                'Emulation.setTimezoneOverride', params={'timezoneId': 'Africa/Algiers'})
        return super().authenticate(user, password, browser=browser, **kwargs)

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

    def test_fleches_de_jour(self):
        """D16 : « Jour précédent » reculait de deux jours, « Jour suivant » restait sur place."""
        self._ouvrir('/odoo/attendances', """
            const input = document.querySelector('.o_biodoo_stat_date input');
            const go = async (title, expected) => {
                document.querySelector(`.o_biodoo_stat_date button[title="${title}"]`).click();
                await until(() => input.value === expected, `${title} : ${expected}, affiché ${input.value}`);
            };
            // Un samedi d'abord : lancé un dimanche, le test prenait aujourd'hui pour le 1er mars.
            for (const [value, name] of [['2026-03-07', 'Samedi'], ['2026-03-01', 'Dimanche']]) {
                input.value = value;
                input.dispatchEvent(new Event('change'));
                await until(() => document.querySelector('.o_biodoo_date_day').textContent.trim() === name, value);
            }
            await go('Jour précédent', '2026-02-28');
            await go('Jour précédent', '2026-02-27');
            await go('Jour suivant', '2026-02-28');
            await go('Jour suivant', '2026-03-01');
        """)
