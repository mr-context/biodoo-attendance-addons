"""Le recrutement ouvre la fiche et la liste des postes (simulation RH du 01/10/2026)."""
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'droits_profils')
class TestDroitsPostes(TransactionCase):

    def test_profil_sans_droit_rh_lit_poste_missions_et_compteurs(self):
        user = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Recruteur', 'login': 'recruteur_test_postes',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id])]})
        job = self.env['hr.job'].create({'name': 'Soudeur'})
        job.with_user(user).read(['mission_ids'])
        recruiter_group = self.env.ref('hr_recruitment.group_hr_recruitment_user', raise_if_not_found=False)
        if recruiter_group:
            # La liste des postes lit ces compteurs : elle plantait (hr.employee fermé).
            user.group_ids = [(4, recruiter_group.id)]
            job.with_user(user).read(['no_of_employee', 'expected_employees'])

    def test_un_poste_cree_n_est_pas_a_recruter(self):
        self.assertEqual(self.env['hr.job'].create({'name': 'Cariste'}).no_of_recruitment, 0)
