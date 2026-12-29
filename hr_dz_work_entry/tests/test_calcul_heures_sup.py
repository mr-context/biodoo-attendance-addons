"""Le calcul des heures sup. est le nôtre, quelle que soit la version d'Odoo 19 installée (D89).

Odoo a réécrit le sien en cours de version : le domaine rendu par _get_overtimes_to_update_domain
ne valait plus pour les heures sup., et plus aucune sortie ne s'enregistrait ; nos règles
(repos de l'employé, Ramadan, nuits) n'étaient plus appelées."""
from datetime import date

from freezegun import freeze_time

from odoo.tests.common import tagged

from .common import OvertimeCase, at

DIMANCHE, LUNDI, VENDREDI = date(2026, 10, 4), date(2026, 10, 5), date(2026, 10, 9)


@tagged('post_install', '-at_install', 'dz_overtime')
class TestCalculHeuresSup(OvertimeCase):

    def test_le_domaine_vaut_pour_les_deux_modeles(self):
        presence = self._punch(self._employee('Karim', self.jour), LUNDI, 8, 18)
        domain = presence._get_overtimes_to_update_domain()
        self.assertEqual(self.env['hr.attendance'].search(domain), presence)
        self.assertEqual(sum(self.env['hr.attendance.overtime.line'].search(domain).mapped('duration')), 2.0)

    def test_sortie_ecrite_apres_coup(self):
        """L'ordre d'une vraie pointeuse : l'entrée est créée, la sortie écrite des heures après."""
        employee = self._employee('Karim', self.jour)
        presence = self._punch(employee, LUNDI, 8, None)
        presence.check_out = at(LUNDI, 18)
        self.assertEqual(self._overtime(employee, LUNDI), 2.0)

    def test_troisieme_version_du_contrat(self):
        """Odoo n'avance que d'une version par date : au troisième contrat, le jour était jugé
        sur l'horaire du deuxième, et tout un dimanche travaillé passait en heures sup."""
        lundi_vendredi = self._calendar('Lundi-vendredi', [(day, 8, 16) for day in '01234'])
        employee = self._employee('Karim', self.jour)
        employee.create_version({'date_version': date(2026, 4, 1), 'resource_calendar_id': lundi_vendredi.id})
        employee.create_version({'date_version': date(2026, 7, 1), 'resource_calendar_id': self.jour.id})
        self._punch(employee, DIMANCHE, 8, 16)
        self.assertEqual(self._overtime(employee, DIMANCHE), 0.0)
        self._punch(employee, VENDREDI, 8, 16)
        self.assertEqual(self._overtime(employee, VENDREDI), 8.0)

    def test_les_heures_d_une_journee_sur_ses_presences(self):
        """Réparties en partant de la dernière présence ; approuver depuis l'une vaut pour la journée."""
        self.company.attendance_overtime_validation = 'by_manager'
        employee = self._employee('Karim', self.jour)
        matin, soir = self._punch(employee, LUNDI, 8, 16), self._punch(employee, LUNDI, 17, 18)
        soir2 = self._punch(employee, LUNDI, 19, 21)
        self.assertEqual([round(p.overtime_hours, 2) for p in (matin, soir, soir2)], [0.0, 1.0, 2.0])
        self.assertEqual({p.overtime_status for p in (matin, soir, soir2)}, {'to_approve'})
        self.assertEqual(matin.linked_overtime_ids, self._lines(employee, LUNDI))
        matin.action_approve_overtime()
        self.assertEqual({p.overtime_status for p in (matin, soir, soir2)}, {'approved'})
        self.assertEqual([round(p.validated_overtime_hours, 2) for p in (matin, soir, soir2)], [0.0, 1.0, 2.0])

    def test_decision_visible_sur_la_presence(self):
        self.company.attendance_overtime_validation = 'by_manager'
        employee = self._employee('Karim', self.jour)
        presence = self._punch(employee, LUNDI, 8, 18)
        self._lines(employee, LUNDI).action_refuse()
        self.assertEqual((presence.overtime_status, presence.validated_overtime_hours), ('refused', 0.0))

    @freeze_time('2026-10-12 12:00:00')
    def test_ferie_travaille_un_jour_de_repos(self):
        """Le vendredi n'a pas d'heures prévues. Odoo refuse une prestation de 0 h : celle du férié
        faisait abandonner toute la journée, et ses heures sup. n'étaient pas payées."""
        employee = self._employee('Karim', self.jour)
        self._holiday(VENDREDI)
        self._punch(employee, VENDREDI, 8, 16)
        self.assertEqual(self._entries(employee, VENDREDI), {'OT50': 8.0})

    @freeze_time('2026-10-12 12:00:00')
    def test_presence_de_plus_de_24_heures(self):
        """Une sortie tapée deux jours trop tard : la journée reste calculée, 24 h au plus."""
        employee = self._employee('Karim', self.jour)
        self._punch(employee, LUNDI, 8, 60)
        self.assertTrue(self._entries(employee, LUNDI))
        self.assertLessEqual(max(self._entries(employee, LUNDI).values()), 24.0)

    def test_presence_supprimee(self):
        employee = self._employee('Karim', self.jour)
        self._punch(employee, LUNDI, 8, 18).unlink()
        self.assertFalse(self._lines(employee))
