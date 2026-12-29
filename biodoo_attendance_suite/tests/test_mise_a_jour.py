"""D84 : une étape de mise à jour ne suppose jamais qu'une table ou une colonne existe.

Un client saute des versions : l'étape « pre » passe avant la création des tables, et la sienne
peut dater d'avant le modèle. Une erreur ici arrête tout, et Odoo ne redémarre pas."""
from pathlib import Path

from odoo.modules import get_module_path
from odoo.modules.migration import load_script
from odoo.tests import TransactionCase, tagged
from odoo.tools import config


@tagged('post_install', '-at_install', 'biodoo_mise_a_jour')
class TestMiseAJour(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        native = {Path(config.root_path) / 'addons', Path(config.root_path).parent / 'addons'}
        paths = [Path(get_module_path(name)).resolve() for name in
                 cls.env['ir.module.module'].search([('state', '=', 'installed')]).mapped('name')]
        cls.scripts = sorted(script for path in paths if path.parent not in native
                             for script in path.glob('migrations/*/pre-*.py'))

    def _run_all(self, columns):
        """Toutes les tables prennent un autre nom (la base revient à la fin du test) : les chercher
        dans un schéma à part ne suffit pas, `column_exists` d'Odoo regarde tous les schémas."""
        cr = self.env.cr
        cr.execute("SELECT tablename FROM pg_tables WHERE schemaname = current_schema")
        for number, (table,) in enumerate(cr.fetchall()):
            cr.execute('ALTER TABLE "%s" RENAME TO "dz_cachee_%d"' % (table, number))
            if columns is not None:
                cr.execute('CREATE TABLE "%s" (%s)' % (table, columns))
        for script in self.scripts:
            with self.subTest('/'.join(script.parts[-4:])), cr.savepoint(flush=False):
                load_script(str(script), script.stem).migrate(cr, '19.0.0.0.0')

    def test_steps_are_found(self):
        self.assertIn('hr_dz_work_entry', {script.parts[-4] for script in self.scripts})

    def test_without_any_table(self):
        self._run_all(columns=None)

    def test_without_any_column(self):
        self._run_all(columns='id integer')
