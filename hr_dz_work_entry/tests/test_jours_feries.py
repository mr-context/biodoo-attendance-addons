"""D44 : un férié compte avec ou sans « type de prestation » saisi."""
from datetime import date

from freezegun import freeze_time

from odoo.tests.common import tagged

from .common import OvertimeCase

LUNDI, MARDI, MERCREDI = (date(2026, 10, day) for day in (5, 6, 7))


@tagged('post_install', '-at_install', 'dz_feries')
class TestJoursFeries(OvertimeCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.meriem = cls._employee('Meriem', cls.jour)

    # ── D44 : sans type de prestation ────────────────────────────────────────

    def test_type_pris_d_office_a_la_saisie(self):
        ferie = self.env.ref('hr_dz_work_entry.work_entry_type_public_holiday')
        self.assertEqual(self._holiday(MARDI).work_entry_type_id, ferie)
        autre = self.env['hr.work.entry.type'].create({'name': 'Pont', 'code': 'PONT'})
        self.assertEqual(self._holiday(MERCREDI, work_entry_type_id=autre.id).work_entry_type_id, autre,
                         'le type choisi est gardé')

    def test_absence_d_une_personne_reste_sans_type(self):
        """Seuls les fériés sont concernés, pas l'indisponibilité d'un salarié."""
        self.assertFalse(self._holiday(MARDI, resource_id=self.meriem.resource_id.id).work_entry_type_id)

    @freeze_time('2026-10-09 12:00:00')
    def test_ferie_deja_cree_sans_type(self):
        """Fériés saisis avant la correction : reconnus sans rien ressaisir."""
        holiday = self._holiday(MARDI)
        holiday.work_entry_type_id = False
        self.engine.sync(self.meriem, LUNDI, MERCREDI)
        self.assertEqual([self._entries(self.meriem, day) for day in (LUNDI, MARDI, MERCREDI)],
                         [{'ABSENT': 8.0}, {'FERIE': 8.0}, {'ABSENT': 8.0}])

    @freeze_time('2026-10-09 12:00:00')
    def test_ferie_sans_type_pour_le_personnel_dispense_de_pointage(self):
        """Prestations créées par Odoo d'après l'horaire : le jour férié aussi."""
        directeur = self._employee('Directeur', self.jour, work_entry_source='calendar')
        self._holiday(MARDI).work_entry_type_id = False
        directeur.version_id.generate_work_entries(LUNDI, MERCREDI, force=True)
        self.assertEqual([self._entries(directeur, day) for day in (LUNDI, MARDI, MERCREDI)],
                         [{'WORK100': 8.0}, {'FERIE': 8.0}, {'WORK100': 8.0}])

    @freeze_time('2026-10-09 12:00:00')
    def test_periode_qui_n_est_pas_une_absence(self):
        """« Temps de travail » sans type (télétravail…) : ce n'est pas un férié."""
        self._holiday(MARDI, time_type='other')
        self.engine.sync(self.meriem, MARDI, MARDI)
        self.assertEqual(self._entries(self.meriem, MARDI), {'ABSENT': 8.0})
