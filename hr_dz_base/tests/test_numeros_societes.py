"""Matricules : uniques dans chaque société, quelle que soit la société d'installation."""
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'dz_numeros')
class TestMatriculesParSociete(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.branch = cls.env['res.company'].create({'name': 'Filiale'})
        cls.env.user.company_ids |= cls.branch

    def _hire(self, company, count=1, active_company=None):
        Employee = self.env['hr.employee'].with_company(active_company or company)
        return Employee.create([{'name': 'Salarié %s' % n, 'company_id': company.id} for n in range(count)])

    def test_second_company_can_hire(self):
        employees = self._hire(self.branch) | self._hire(self.branch, 3)
        self.assertEqual(len(set(employees.mapped('matricule'))), 4)

    def test_first_company_keeps_its_numbering(self):
        company = self.env.ref('base.main_company')
        sequence = company.employee_sequence_id or self.env.ref('hr_dz_base.seq_hr_employee_matricule')
        first, second = self._hire(company, 2)
        self.assertEqual(int(second.matricule[-4:]) - int(first.matricule[-4:]), sequence.number_increment)

    def test_transfer_between_companies(self):
        """Même numérotation partout : une mutation ne tombe pas sur un matricule pris."""
        here, there = self._hire(self.env.company, 2), self._hire(self.branch, 2)
        self.assertFalse(set(here.mapped('matricule')) & set(there.mapped('matricule')))

    def test_own_sequence_of_the_employee_company(self):
        """La séquence est celle de la société du SALARIÉ, pas celle affichée à l'écran."""
        self.env['ir.sequence'].create({
            'name': 'Matricule filiale', 'code': 'hr.employee.matricule', 'prefix': 'FIL', 'padding': 3,
            'company_id': self.branch.id})
        self.assertEqual(self._hire(self.branch, active_company=self.env.company).matricule, 'FIL001')
        self.assertFalse(self._hire(self.env.company, active_company=self.branch).matricule.startswith('FIL'))
