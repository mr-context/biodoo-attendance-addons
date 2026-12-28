# -*- coding: utf-8 -*-
"""D61 : « Shift chevauchant minuit » annonçait un effet sur les présences. Aucun calcul ne le lit."""
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'dz_contract')
class TestEcranHoraire(TransactionCase):

    def test_champs_sans_effet_caches(self):
        View = self.env['ir.ui.view']
        for name in ('work_schedule_type', 'is_overnight_shift'):
            self.assertIn(name, self.env['hr.version']._fields, "le champ et ses données restent")
            self.assertFalse(View.search([('model', 'in', ('hr.version', 'hr.employee')),
                                          ('arch_db', 'like', 'name="%s"' % name)]).mapped('name'))
            self.assertNotIn('calcul des présences', self.env['hr.version']._fields[name].help or '')
