"""D46 : un jour férié saisi, déplacé ou supprimé après coup refait les jours concernés."""
from datetime import date

from freezegun import freeze_time
from psycopg2.errors import DeadlockDetected

from odoo.tests.common import tagged

from .common import OvertimeCase, at

LUNDI, MARDI, MERCREDI, JEUDI = (date(2026, 10, day) for day in (5, 6, 7, 8))
NORMAL, FERIE_TRAVAILLE = {'WORK100': 8.0}, {'FERIE': 8.0, 'OT50': 8.0}


@tagged('post_install', '-at_install', 'dz_feries', 'dz_apres_coup')
class TestFerieApresCoup(OvertimeCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.meriem = cls._employee('Meriem', cls.jour)

    def _week(self, employee=None):
        for day in (LUNDI, MARDI, MERCREDI):
            self._punch(employee or self.meriem, day, 8, 16)

    def _seen(self, *days, employee=None):
        return [(self._overtime(employee or self.meriem, day), self._entries(employee or self.meriem, day))
                for day in days]

    @freeze_time('2026-10-09 12:00:00')
    def test_ferie_saisi_apres_coup(self):
        self._week()
        self._holiday(MARDI)
        self.assertEqual(self._seen(LUNDI, MARDI, MERCREDI),
                         [(0.0, NORMAL), (8.0, FERIE_TRAVAILLE), (0.0, NORMAL)])

    @freeze_time('2026-10-09 12:00:00')
    def test_absent_ce_jour_la(self):
        self.engine.sync(self.meriem, MARDI, MARDI)
        self.assertEqual(self._entries(self.meriem, MARDI), {'ABSENT': 8.0})
        self._holiday(MARDI)
        self.assertEqual(self._entries(self.meriem, MARDI), {'FERIE': 8.0})

    @freeze_time('2026-10-09 12:00:00')
    def test_ferie_supprime(self):
        holiday = self._holiday(MARDI)
        self._week()
        self.assertEqual(self._seen(MARDI), [(8.0, FERIE_TRAVAILLE)])
        holiday.unlink()
        self.assertEqual(self._seen(MARDI), [(0.0, NORMAL)])

    @freeze_time('2026-10-09 12:00:00')
    def test_ferie_deplace_refait_les_deux_jours(self):
        holiday = self._holiday(MARDI)
        self._week()
        holiday.write({'date_from': at(MERCREDI, 0), 'date_to': at(MERCREDI, 23, 59)})
        self.assertEqual(self._seen(MARDI, MERCREDI), [(0.0, NORMAL), (8.0, FERIE_TRAVAILLE)])

    @freeze_time('2026-10-09 12:00:00')
    def test_ferie_limite_ensuite_a_un_autre_planning(self):
        holiday = self._holiday(MARDI)
        self._week()
        holiday.calendar_id = self.nuit
        self.assertEqual(self._seen(MARDI), [(0.0, NORMAL)])

    @freeze_time('2026-10-09 12:00:00')
    def test_decision_des_rh_gardee(self):
        """Heures sup. refusées lundi, prestation corrigée à la main mercredi."""
        self._punch(self.meriem, LUNDI, 8, 18)
        self._punch(self.meriem, MERCREDI, 8, 16)
        self._lines(self.meriem, LUNDI).action_refuse()
        by_hand = self.env['hr.work.entry'].search([
            ('employee_id', '=', self.meriem.id), ('date', '=', MERCREDI)])
        by_hand.duration = 6.0
        holiday = self._holiday(LUNDI, MERCREDI)
        self.assertEqual(by_hand.duration, 6.0)
        holiday.unlink()
        self.assertEqual(self._lines(self.meriem, LUNDI).mapped('status'), ['refused'])
        self.assertEqual(self._entries(self.meriem, LUNDI), NORMAL)

    @freeze_time('2026-10-09 12:00:00')
    def test_personnel_dispense_de_pointage(self):
        """Ses prestations sont créées d'avance : le férié à venir compte aussi."""
        directeur = self._employee('Directeur', self.jour, work_entry_source='calendar')
        directeur.version_id.generate_work_entries(LUNDI, date(2026, 10, 15), force=True)
        self._holiday(MARDI)
        self._holiday(date(2026, 10, 13))
        self.assertEqual([self._entries(directeur, day) for day in (MARDI, MERCREDI, date(2026, 10, 13))],
                         [{'FERIE': 8.0}, NORMAL, {'FERIE': 8.0}])

    @freeze_time('2026-10-04 12:00:00')
    def test_ferie_a_venir_ne_recalcule_rien(self):
        """Les fériés de l'année sont saisis d'avance : rien à refaire."""
        self._holiday(MARDI)
        self.assertFalse(self.env['hr.dz.day.refresh'].search([('employee_id', '=', self.meriem.id)]))

    @freeze_time('2026-10-09 12:00:00')
    def test_changement_sans_effet(self):
        holiday = self._holiday(MARDI)
        self.env['hr.dz.day.refresh'].search([]).unlink()
        holiday.name = 'Aïd el-Fitr'
        holiday.date_from = holiday.date_from
        self._holiday(JEUDI, time_type='other')
        self.assertFalse(self.env['hr.dz.day.refresh'].search([('employee_id', '=', self.meriem.id)]))

    @freeze_time('2026-10-09 12:00:00')
    def test_grand_effectif_en_arriere_plan(self):
        """L'enregistrement n'attend pas le calcul ; une erreur n'arrête pas les autres."""
        self.patch(type(self.env['hr.dz.day.refresh']), 'IMMEDIATE_LIMIT', 0)
        self._week()
        with self.enter_registry_test_mode():
            self._holiday(MARDI)
            lines = self.env['hr.dz.day.refresh'].search([('employee_id', '=', self.meriem.id)])
            self.assertEqual((lines.state, lines.date_from, lines.date_to), ('todo', MARDI, MARDI))
            self.assertEqual(self._seen(MARDI), [(0.0, NORMAL)])
            self.env.ref('hr_dz_work_entry.ir_cron_day_refresh').method_direct_trigger()
        self.assertEqual(lines.state, 'done')
        self.assertEqual(self._seen(MARDI), [(8.0, FERIE_TRAVAILLE)])

    @freeze_time('2026-10-09 12:00:00')
    def test_conflit_passager(self):
        """Des pointages arrivent au même moment : la ligne reste « à faire », la tâche
        planifiée la reprend, personne n'a à cliquer."""
        self._week()
        cron = self.env.ref('hr_dz_work_entry.ir_cron_day_refresh')
        Engine, triggers = type(self.engine), self.env['ir.cron.trigger'].search_count([('cron_id', '=', cron.id)])
        original = Engine.schedule_changed

        def conflict(engine, *args):
            raise DeadlockDetected('conflit')

        self.patch(Engine, 'schedule_changed', conflict)
        self._holiday(MARDI)
        line = self.env['hr.dz.day.refresh'].search([('employee_id', '=', self.meriem.id)])
        self.assertEqual((line.state, line.error), ('todo', False))
        self.assertEqual(self.env['ir.cron.trigger'].search_count([('cron_id', '=', cron.id)]), triggers + 1)
        self.patch(Engine, 'schedule_changed', original)
        line.process()
        self.assertEqual(line.state, 'done')
        self.assertEqual(self._seen(MARDI), [(8.0, FERIE_TRAVAILLE)])

    @freeze_time('2026-10-09 12:00:00')
    def test_autre_societe_intacte(self):
        autre = self.env['res.company'].create({'name': 'Ailleurs'})
        self._week()
        self.env['resource.calendar.leaves'].with_company(autre).create({
            'name': 'Aïd', 'company_id': autre.id, 'date_from': at(MARDI, 0), 'date_to': at(MARDI, 23, 59)})
        self.assertFalse(self.env['hr.dz.day.refresh'].search([('employee_id', '=', self.meriem.id)]))
