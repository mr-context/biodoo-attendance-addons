"""Tests JS (Hoot) de la vue Gantt, lancés dans le navigateur."""

from odoo.tests import HttpCase, tagged
from odoo.tools import file_open


def hoot_id(descriptor):
    """Identifiant Hoot d'une suite (même calcul que web/tests/test_js.py)."""
    value = 0
    for char in descriptor:
        value = ((value << 5) - value + ord(char)) & 0xFFFFFFFF
    return f'{value:08x}'


@tagged('post_install', '-at_install', 'dz_gantt')
class TestGanttJs(HttpCase):

    def _drop_pos_backend_users(self):
        """Odoo retire les écrans de gestion de la caisse de son paquet de tests. Un module
        installé à côté qui les complète (salle de sport) y reste, sans ce dont il a besoin,
        et Hoot refuse alors de lancer le moindre test."""
        bundle = 'web.assets_unit_tests_setup'
        paths = [asset[0].lstrip('/') for asset in self.env['ir.asset']._get_asset_paths(bundle, {})]
        folders = {
            path.rpartition('/')[0] for path in paths
            if path.endswith('.js') and not path.startswith('point_of_sale/')
            and '"@point_of_sale/backend/' in file_open(path).read()}
        self.env['ir.asset'].create([{
            'name': 'Essai du Gantt', 'bundle': bundle, 'directive': 'remove', 'path': folder + '/*',
        } for folder in folders])

    def test_gantt_helpers(self):
        self._drop_pos_backend_users()
        self.browser_js(
            f'/web/tests?headless&loglevel=2&preset=desktop&timeout=15000&id={hoot_id("@web_dz_gantt")}',
            "", "", login='admin', timeout=600,
            success_signal="[HOOT] Test suite succeeded",
            error_checker=lambda message: '[HOOT]' not in message)
