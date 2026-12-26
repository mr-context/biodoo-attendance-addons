# -*- coding: utf-8 -*-
"""Un utilisateur sans droits RH lit le nom d'un employé (caisse, listes, discussions…) par sa fiche publique. Odoo
refuse toute la lecture si un seul champ préchargé n'est ni réservé aux RH, ni présent sur la fiche publique."""
from odoo.tests import TransactionCase, new_test_user, tagged

MODULE = 'hr_employee_portal'


@tagged('post_install', '-at_install', 'fiche_publique')
class TestFichePublique(TransactionCase):

    def test_champs_du_module(self):
        """Chaque champ ajouté ici à l'employé est réservé à un groupe, ou existe sur la fiche publique."""
        interne = new_test_user(self.env, login='fiche_interne', groups='base.group_user')
        Employe = self.env['hr.employee'].with_user(interne)
        publics = self.env['hr.employee.public']._fields
        ouverts = [nom for nom, champ in Employe._fields.items()
                   if MODULE in champ._modules and champ.prefetch is True and nom not in publics
                   and Employe._has_field_access(champ, 'read')]
        self.assertEqual(ouverts, [], "Ajoutez groups='hr.group_hr_user,base.group_system' à ces champs.")

    def test_administrateur_sans_droits_rh(self):
        """Odoo ouvre la fiche employé à ses administrateurs, même sans droits RH : ils lisent toujours ces champs
        (l'enrôlement sur une pointeuse, par exemple, lit le niveau de droit de l'employé)."""
        administrateur = new_test_user(self.env, login='fiche_administrateur', groups='base.group_system')
        Employe = self.env['hr.employee'].with_user(administrateur)
        fermes = [nom for nom, champ in Employe._fields.items()
                  if MODULE in champ._modules and 'hr.group_hr_user' in (champ.groups or '')
                  and not Employe._has_field_access(champ, 'read')]
        self.assertEqual(fermes, [], "Ajoutez base.group_system aux groupes de ces champs.")
