from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'dz_textes')
class TestCategoriesRemuneration(TransactionCase):

    def test_noms_en_francais(self):
        """D25 : « Employee » s'affichait sur chaque contrat."""
        self.assertEqual(self.env.ref('hr.structure_type_employee').name, 'Employé')
        self.assertEqual(self.env.ref('hr.structure_type_worker').name, 'Ouvrier')

    def test_nom_choisi_par_le_client_garde(self):
        category = self.env.ref('hr.structure_type_worker')
        category.name = 'Personnel de chantier'
        self.env['hr.payroll.structure.type']._dz_french_names()
        self.assertEqual(category.name, 'Personnel de chantier')
