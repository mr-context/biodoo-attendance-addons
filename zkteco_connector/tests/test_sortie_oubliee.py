"""D18 : un oubli de sortie n'est jamais une absence. La journée garde sa présence,
sans sortie, et les RH la corrigent.

Horaire : Alger (UTC+1), dimanche-jeudi 8 h-12 h / 13 h-17 h ; poste de nuit 22 h-6 h.
"""
from datetime import date

from freezegun import freeze_time

from odoo.exceptions import ValidationError
from odoo.tests import tagged

from .test_resolution import ResolutionCase, utc

IN, OUT = 0, 1      # touches « Entrée » et « Sortie »


@tagged('post_install', '-at_install', 'dz_sortie_oubliee')
class TestSortieOubliee(ResolutionCase):

    def _hours(self, employee):
        return [(a.check_in, a.check_out) for a in self._atts(employee)]

    def test_la_presence_reste_quand_l_employe_revient(self):
        """Le cas de Nassim Cherif : entrée le 5, pas de sortie, revenu le 6."""
        self._device_punch(self.day_emp, utc(5, 8), IN)
        forgotten = self._atts(self.day_emp)
        self._device_punch(self.day_emp, utc(6, 8), IN)
        self._device_punch(self.day_emp, utc(6, 17), OUT)
        self.assertEqual(self._hours(self.day_emp), [(utc(5, 8), False), (utc(6, 8), utc(6, 17))])
        self.assertEqual(self._atts(self.day_emp)[0], forgotten, 'la même présence, pas une nouvelle')
        # Le pointage brut reste signalé, avec son bouton « Ajouter le pointage manquant ».
        raw = self.Attlog.search([('employee_id', '=', self.day_emp.id)], order='timestamp')
        self.assertEqual(raw.mapped('state'), ['anomaly', 'imported', 'imported'])
        self.assertEqual(raw[0].attendance_id, forgotten)

    def test_encore_ouverte_le_lendemain(self):
        """Revenu et encore au travail : la veille oubliée et la journée en cours."""
        self._device_punch(self.day_emp, utc(5, 8), IN)
        self._device_punch(self.day_emp, utc(6, 8), IN)
        self.assertEqual(self._hours(self.day_emp), [(utc(5, 8), False), (utc(6, 8), False)])

    def test_pointages_recus_en_retard(self):
        """Pointeuse hors ligne : la journée oubliée arrive après les suivantes."""
        self._device_punch(self.day_emp, utc(6, 8), IN)
        self._device_punch(self.day_emp, utc(6, 17), OUT)
        self._device_punch(self.day_emp, utc(5, 8), IN)
        self.assertEqual(self._hours(self.day_emp), [(utc(5, 8), False), (utc(6, 8), utc(6, 17))])

    def test_la_sortie_ajoutee_complete_la_presence(self):
        """« Ajouter le pointage manquant », puis la tâche des 15 minutes : rien n'est défait."""
        self._device_punch(self.day_emp, utc(5, 8), IN)
        self._device_punch(self.day_emp, utc(6, 8), IN)
        forgotten = self._atts(self.day_emp)[0]
        self.Attlog.create({'employee_id': self.day_emp.id, 'device_id': self.device.id, 'timestamp': utc(5, 17),
                            'status': OUT, 'source': 'manual', 'pin': '501'})
        self.assertEqual((forgotten.check_in, forgotten.check_out), (utc(5, 8), utc(5, 17)))
        self.Attlog.search([('employee_id', '=', self.day_emp.id)])._resolve_days_for_logs()
        self.assertEqual(self._hours(self.day_emp), [(utc(5, 8), utc(5, 17)), (utc(6, 8), False)])

    def test_l_heure_corrigee_par_les_rh_est_gardee(self):
        self._device_punch(self.day_emp, utc(5, 8), IN)
        self._device_punch(self.day_emp, utc(6, 8), IN)
        self._atts(self.day_emp)[0].check_out = utc(5, 16, 30)
        self.Attlog.search([('employee_id', '=', self.day_emp.id)])._resolve_days_for_logs()
        self.assertEqual(self._hours(self.day_emp), [(utc(5, 8), utc(5, 16, 30)), (utc(6, 8), False)])

    def test_sortie_de_midi_oubliee(self):
        """Entrée à 8 h, sortie de midi oubliée, retour à 13 h : la matinée n'est pas
        perdue, et ce n'est pas un retard de cinq heures."""
        for ts, key in ((utc(5, 8), IN), (utc(5, 13), IN), (utc(5, 17), OUT)):
            self._device_punch(self.day_emp, ts, key)
        self.assertEqual(self._hours(self.day_emp), [(utc(5, 8), False), (utc(5, 13), utc(5, 17))])

    def test_sorties_de_midi_et_du_soir_oubliees(self):
        self._device_punch(self.day_emp, utc(5, 8), IN)
        self._device_punch(self.day_emp, utc(5, 13), IN)
        self._device_punch(self.day_emp, utc(6, 8), IN)
        self.assertEqual(self._hours(self.day_emp),
                         [(utc(5, 8), False), (utc(5, 13), False), (utc(6, 8), False)])

    def test_double_appui_n_est_pas_un_oubli(self):
        """« Entrée » pressée au portail puis à l'atelier dix minutes après."""
        for ts, key in ((utc(5, 7, 50), IN), (utc(5, 8), IN), (utc(5, 17), OUT)):
            self._device_punch(self.day_emp, ts, key)
        self.assertEqual(self._hours(self.day_emp), [(utc(5, 8), utc(5, 17))])

    def test_poste_de_nuit(self):
        self._device_punch(self.night_emp, utc(5, 22), IN)
        self._device_punch(self.night_emp, utc(6, 22), IN)
        self._device_punch(self.night_emp, utc(7, 6), OUT)
        self.assertEqual(self._hours(self.night_emp), [(utc(5, 22), False), (utc(6, 22), utc(7, 6))])

    def test_bouton_ajouter_propose_la_sortie(self):
        """« Ajouter le pointage manquant » sur un oubli de sortie : une sortie, à l'heure prévue."""
        def proposed(employee, ts):
            raw = self.Attlog.search([('employee_id', '=', employee.id), ('timestamp', '=', ts)])
            context = raw.action_add_missing_punch()['context']
            return context['default_status'], context.get('default_timestamp')
        for ts in (utc(5, 8), utc(5, 13), utc(6, 8)):
            self._device_punch(self.day_emp, ts, IN)
        self.assertEqual(proposed(self.day_emp, utc(5, 8)), (OUT, '2026-10-05 11:00:00'), 'avant le retour de 13 h')
        self.assertEqual(proposed(self.day_emp, utc(5, 13)), (OUT, '2026-10-05 16:00:00'))
        self._device_punch(self.night_emp, utc(5, 22), IN)
        self._device_punch(self.night_emp, utc(6, 22), IN)
        self.assertEqual(proposed(self.night_emp, utc(5, 22)), (OUT, '2026-10-06 05:00:00'))
        # Une sortie sans entrée : comme avant, l'entrée à l'heure d'embauche.
        self._device_punch(self.day_emp, utc(7, 17), OUT)
        self.assertEqual(proposed(self.day_emp, utc(7, 17)), (IN, '2026-10-07 07:00:00'))

    # ── La règle d'Odoo « une seule présence ouverte » ───────────────

    def test_une_seule_presence_ouverte_par_journee(self):
        """Assouplie d'un jour à l'autre, gardée dans la même journée."""
        create = self.env['hr.attendance'].create
        create({'employee_id': self.day_emp.id, 'check_in': utc(5, 8)})
        create({'employee_id': self.day_emp.id, 'check_in': utc(6, 8)})
        with self.assertRaises(ValidationError), self.cr.savepoint():
            create({'employee_id': self.day_emp.id, 'check_in': utc(6, 14)})

    def test_pas_de_chevauchement(self):
        create = self.env['hr.attendance'].create
        create({'employee_id': self.day_emp.id, 'check_in': utc(5, 8), 'check_out': utc(5, 17)})
        with self.assertRaises(ValidationError), self.cr.savepoint():
            create({'employee_id': self.day_emp.id, 'check_in': utc(5, 10)})
        create({'employee_id': self.day_emp.id, 'check_in': utc(6, 8)})
        with self.assertRaises(ValidationError), self.cr.savepoint():
            create({'employee_id': self.day_emp.id, 'check_in': utc(6, 7), 'check_out': utc(6, 9)})

    def test_heures_du_jour_sans_les_oublis(self):
        """Un oubli d'il y a trois jours n'ajoute pas d'heures à aujourd'hui (borne d'Odoo, portail)."""
        with freeze_time(utc(8, 12)):
            self._device_punch(self.day_emp, utc(5, 8), IN)
            self._device_punch(self.day_emp, utc(8, 8), IN)
            self.assertAlmostEqual(self.day_emp.hours_today, 4.0)
            self.assertAlmostEqual(self.day_emp.last_attendance_worked_hours, 4.0)
            self.assertAlmostEqual(self.day_emp.hours_previously_today, 0.0)
            self.assertEqual(self.day_emp.attendance_state, 'checked_in')

    # ── De bout en bout : « À corriger » et la paie ──────────────────

    def _paid_by_attendance(self):
        self.day_emp.version_id.write({
            'contract_date_start': date(2026, 1, 1), 'work_entry_source': 'attendance', 'wage': 50000,
            'resource_calendar_id': self.day_cal.id})
        self.day_emp._dz_attendance_policy().missing_punch_rule = 'planned'    # le réglage d'origine

    def test_a_corriger_et_prestations(self):
        """Ni absence ni retenue : la journée prévue est comptée, et la présence attend les RH."""
        if 'hr.attendance.anomaly.type' not in self.env:
            self.skipTest('module des anomalies absent')
        self._paid_by_attendance()
        engine = self.env['hr.dz.work.entry.engine']
        with freeze_time(utc(5, 9)):
            self._device_punch(self.day_emp, utc(5, 8), IN)
        with freeze_time(utc(6, 9)):
            self._device_punch(self.day_emp, utc(6, 8), IN)
            engine.sync(self.day_emp, date(2026, 10, 5), date(2026, 10, 6))
            self.env['hr.attendance']._cron_flag_forgotten_checkouts()
        first, second = self._atts(self.day_emp)
        self.assertEqual(first.anomaly_ids.mapped('code'), ['no_checkout'])
        self.assertFalse(second.anomaly_ids, 'la journée en cours n\'est pas une anomalie')
        entries = self.env['hr.work.entry'].search([
            ('employee_id', '=', self.day_emp.id), ('date', '=', date(2026, 10, 5))])
        self.assertEqual(entries.mapped('code'), [engine._types()['work'].code])
        self.assertAlmostEqual(sum(entries.mapped('duration')), 8.0)
        self.assertFalse(first.deduction_ids)

    def test_demi_journee_comptee(self):
        """Sortie de midi oubliée : huit heures, sans retard."""
        if 'hr.attendance.anomaly.type' not in self.env:
            self.skipTest('module des anomalies absent')
        self._paid_by_attendance()
        for ts, key in ((utc(5, 8), IN), (utc(5, 13), IN), (utc(5, 17), OUT)):
            self._device_punch(self.day_emp, ts, key)
        entries = self.env['hr.work.entry'].search([
            ('employee_id', '=', self.day_emp.id), ('date', '=', date(2026, 10, 5))])
        self.assertAlmostEqual(sum(entries.mapped('duration')), 8.0)
        atts = self._atts(self.day_emp)
        self.assertEqual(atts.mapped('late_minutes'), [0, 0])
        self.assertEqual(atts[0].anomaly_ids.mapped('code'), ['no_checkout'])
        self.assertFalse(atts[1].anomaly_ids)
