"""D43, D44 : un férié compte sur ses jours d'Alger, ni la veille ni le lendemain, et
avec ou sans « type de prestation » saisi."""
from datetime import date, datetime

from freezegun import freeze_time

from odoo.tests.common import tagged

from .common import OvertimeCase, at

LUNDI, MARDI, MERCREDI, JEUDI = (date(2026, 10, day) for day in (5, 6, 7, 8))


@tagged('post_install', '-at_install', 'dz_feries')
class TestJoursFeries(OvertimeCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.meriem = cls._employee('Meriem', cls.jour)

    def _worked(self, employee, *days):
        for day in days:
            self._punch(employee, day, 8, 16)
        return [self._overtime(employee, day) for day in days]

    # ── D43 : la veille ──────────────────────────────────────────────────────

    def test_veille_et_lendemain_sont_des_jours_normaux(self):
        self._holiday(MARDI)
        self.assertEqual(self._worked(self.meriem, LUNDI, MARDI, MERCREDI), [0.0, 8.0, 0.0])

    def test_ferie_de_deux_jours(self):
        self._holiday(MARDI, MERCREDI)
        self.assertEqual(self._worked(self.meriem, LUNDI, MARDI, MERCREDI, JEUDI), [0.0, 8.0, 8.0, 0.0])

    def test_heures_sup_de_la_veille(self):
        """Resté deux heures de plus la veille : deux heures sup., pas la journée."""
        self._holiday(MARDI)
        self._punch(self.meriem, LUNDI, 8, 18)
        self.assertEqual(self._overtime(self.meriem, LUNDI), 2.0)

    @freeze_time('2026-10-09 12:00:00')
    def test_ferie_travaille_paye_comme_avant(self):
        self._holiday(MARDI)
        self._worked(self.meriem, LUNDI, MARDI)
        self.assertEqual(self._entries(self.meriem, LUNDI), {'WORK100': 8.0})
        self.assertEqual(self._entries(self.meriem, MARDI), {'FERIE': 8.0, 'OT50': 8.0})

    def test_ferie_enregistre_dans_un_autre_fuseau(self):
        """Saisi de minuit à minuit en heure universelle, ou à l'heure de Bruxelles l'été :
        il déborde d'une heure sur le lendemain ou sur la veille, qui restent normaux."""
        for start, stop in (((6, 0, 0), (6, 23, 59, 59)), ((5, 22, 0), (6, 21, 59, 59))):
            holiday = self.env['resource.calendar.leaves'].create({
                'name': 'Aïd', 'date_from': datetime(2026, 10, *start), 'date_to': datetime(2026, 10, *stop)})
            self.assertEqual(self._worked(self.meriem, LUNDI, MARDI, MERCREDI), [0.0, 8.0, 0.0], holiday.date_from)
            self.env['hr.attendance'].search([('employee_id', '=', self.meriem.id)]).unlink()
            holiday.unlink()

    def test_demi_journee_feriee(self):
        """L'après-midi seulement : la journée compte comme fériée, comme avant."""
        holiday = self._holiday(MARDI)
        holiday.date_from = at(MARDI, 13)
        self.assertEqual(self._worked(self.meriem, LUNDI, MARDI, MERCREDI), [0.0, 8.0, 0.0])

    def test_ferie_d_un_autre_planning(self):
        """Férié réservé à un autre planning : ni férié ni heures sup. ici."""
        self._holiday(MARDI, calendar_id=self.nuit.id)
        self.assertEqual(self._worked(self.meriem, MARDI), [0.0])

    def test_ferie_d_une_autre_societe(self):
        autre = self.env['res.company'].create({'name': 'Ailleurs'})
        self.env['resource.calendar.leaves'].with_company(autre).create({
            'name': 'Aïd', 'date_from': at(MARDI, 0), 'date_to': at(MARDI, 23, 59)})
        self.assertEqual(self._worked(self.meriem, MARDI), [0.0])

    # ── D44 : sans type de prestation ────────────────────────────────────────

    def test_type_pris_d_office_a_la_saisie(self):
        ferie = self.env.ref('hr_dz_work_entry.work_entry_type_public_holiday')
        self.assertEqual(self._holiday(MARDI).work_entry_type_id, ferie)
        autre = self.env['hr.work.entry.type'].create({'name': 'Pont', 'code': 'PONT'})
        self.assertEqual(self._holiday(MERCREDI, work_entry_type_id=autre.id).work_entry_type_id, autre,
                         'le type choisi est gardé')

    @freeze_time('2026-10-06 23:30:00')
    def test_dates_proposees_a_la_saisie(self):
        """La journée d'aujourd'hui à Alger, de 0 h à 23 h 59, même si le planning de la
        société est resté en heure universelle."""
        self.company.resource_calendar_id.tz = 'UTC'
        fields_list = ['date_from', 'date_to', 'work_entry_type_id', 'resource_id']
        for tz in ('Africa/Algiers', False):
            self.env.user.tz = tz
            values = self.env['resource.calendar.leaves'].with_context(tz=tz).default_get(fields_list)
            self.assertEqual((values['date_from'], values['date_to']),
                             (at(MERCREDI, 0), datetime(2026, 10, 7, 22, 59, 59)))
            self.assertEqual(values['work_entry_type_id'],
                             self.env.ref('hr_dz_work_entry.work_entry_type_public_holiday').id)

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
