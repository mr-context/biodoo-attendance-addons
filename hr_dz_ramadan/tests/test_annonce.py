"""L'annonce officielle (premier jour, puis Aïd) met les périodes à jour, sans jamais
remplacer une date saisie par les RH.

Dates de l'annonce : celles du Ramadan 2027, estimé au lundi 8 février.
"""
from datetime import date, timedelta

from freezegun import freeze_time

from odoo.tests import Form, new_test_user, tagged
from odoo.tools import mute_logger

from .common import DEBUT, FIN, RamadanCase, utc

PREMIER = date(2027, 2, 8)
AID_29, AID_30 = date(2027, 3, 9), date(2027, 3, 10)
JOURNAL = 'odoo.addons.hr_dz_ramadan.models.hr_dz_ramadan_announcement'


def jour(day):
    return day.strftime('%d/%m/%Y')


@tagged('post_install', '-at_install', 'dz_ramadan', 'dz_ramadan_annonce')
class AnnonceCase(RamadanCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Annonce = cls.env['hr.dz.ramadan.announcement']
        cls.responsable = new_test_user(
            cls.env, 'responsable_annonce', groups='base.group_user,hr_attendance.group_hr_attendance_manager',
            company_id=cls.company.id)
        clock = freeze_time('2027-02-07 20:00:00')
        clock.start()
        cls.addClassCleanup(clock.stop)

    def _recevoir(self, first=PREMIER, eid=None, days=None):
        """Ce qu'Odoo lit dans le statut du bridge, tous les quarts d'heure."""
        payload = {'first_day': first.isoformat()}
        if eid:
            payload.update(eid_day=eid.isoformat(), eid_days=days or 3)
        self.Annonce._receive(payload)

    def _periodes(self, company=None):
        return self.Period.search([
            ('company_id', '=', (company or self.company).id), ('date_from', '>', date(2027, 1, 1))])

    def _dates(self, period):
        return period.date_from, period.date_to

    def _aid(self, company=None):
        """[(premier jour, dernier jour)] des fériés de la société autour de l'Aïd."""
        holidays = self.env['resource.calendar.leaves'].search([
            ('resource_id', '=', False), ('company_id', '=', (company or self.company).id),
            ('date_from', '>', '2027-02-25'), ('date_to', '<', '2027-03-25')], order='date_from')
        return [((h.date_from + timedelta(hours=1)).date(), (h.date_to + timedelta(hours=1)).date()) for h in holidays]

    def _ferie(self, first, last, name='Aïd el-Fitr'):
        return self.env['resource.calendar.leaves'].create({
            'name': name, 'company_id': self.company.id, 'date_from': utc(first, 0),
            'date_to': utc(last, 24) - timedelta(seconds=1)})

    def _alertes(self, record):
        return record.activity_ids.filtered(
            lambda a: a.activity_type_id == self.env.ref('hr_dz_ramadan.activity_type_announcement'))


@tagged('post_install', '-at_install', 'dz_ramadan', 'dz_ramadan_annonce')
class TestDates(AnnonceCase):

    def test_trente_jours_en_attendant_l_aid(self):
        period = self.Period.create({
            'date_from': PREMIER, 'company_id': self.company.id, 'calendar_ids': [(6, 0, self.calendar.ids)]})
        self.assertEqual(self._dates(period), (PREMIER, date(2027, 3, 9)))
        self._recevoir()
        self.assertEqual(period.date_to, date(2027, 3, 9), "Aïd pas encore annoncé : 30 jours")
        self._recevoir(eid=AID_29)
        self.assertEqual(self._dates(period), (PREMIER, date(2027, 3, 8)), "la veille de l'Aïd")
        self._recevoir(eid=AID_30)
        self.assertEqual(period.date_to, date(2027, 3, 9), "annonce corrigée")
        self.assertFalse(period.announcement_gap)
        self.assertFalse(self._alertes(period))

    def test_date_saisie_par_les_rh_jamais_remplacee(self):
        period = self._period(date(2027, 2, 9), date(2027, 3, 10))
        self._recevoir(eid=AID_30)
        self.assertEqual(self._dates(period), (date(2027, 2, 9), date(2027, 3, 10)))
        self.assertIn(jour(PREMIER), period.announcement_gap)
        self.assertIn('09/03/2027', period.announcement_gap)
        alerte = self._alertes(period)
        self.assertEqual(alerte.user_id, self.responsable)
        self.assertIn(jour(PREMIER), alerte.note)
        self._recevoir(eid=AID_30)
        self.assertEqual(len(self._alertes(period)), 1, "la même annonce, relue toutes les 15 min, ne redit rien")

    def test_alerte_traitee_ne_revient_que_si_l_annonce_change(self):
        period = self._period(date(2027, 2, 9), date(2027, 3, 10))
        self._recevoir()
        self._alertes(period).action_feedback(feedback='On garde le 9')
        self._recevoir()
        self.assertFalse(self._alertes(period))
        self._recevoir(first=date(2027, 2, 7))
        self.assertIn('07/02/2027', self._alertes(period).note)

    def test_prendre_les_dates_annoncees(self):
        period = self._period(date(2027, 2, 9), date(2027, 3, 10))
        self._recevoir()
        period.with_user(self.responsable).action_take_announced()
        self.assertEqual(self._dates(period), (PREMIER, date(2027, 3, 9)))
        self.assertFalse(period.announcement_gap)
        self.assertFalse(self._alertes(period), "plus d'écart : l'alerte est close")
        self._recevoir(eid=AID_29)
        self.assertEqual(period.date_to, date(2027, 3, 8), "elle suit maintenant l'annonce")

    def test_les_rh_corrigent_a_la_main(self):
        period = self._period(date(2027, 2, 9), date(2027, 3, 9))
        self._recevoir()
        self.assertTrue(self._alertes(period))
        period.date_from = PREMIER
        self.assertFalse(self._alertes(period))

    def test_ecrire_une_date_c_est_ne_plus_suivre(self):
        """Un import ou un autre module écrit la date sans toucher à la case."""
        period = self.Period.create({
            'date_from': PREMIER, 'company_id': self.company.id, 'calendar_ids': [(6, 0, self.calendar.ids)]})
        period.write({'date_to': date(2027, 3, 8)})
        self.assertFalse(period.follow_end)
        self._recevoir(eid=AID_30)
        self.assertEqual(period.date_to, date(2027, 3, 8))
        self.assertTrue(period.announcement_gap)

    def test_a_l_ecran(self):
        """Le premier jour suffit ; taper le dernier jour décoche la case."""
        with Form(self.Period) as form:
            form.date_from = PREMIER
            self.assertEqual(form.date_to, date(2027, 3, 9))
            self.assertTrue(form.follow_end)
            form.date_from = date(2027, 2, 9)
            self.assertEqual(form.date_to, date(2027, 3, 10))
            form.date_to = date(2027, 3, 9)
            self.assertFalse(form.follow_end)
            form.date_from = PREMIER
            self.assertEqual(form.date_to, date(2027, 3, 9), "saisi par les RH : ne bouge plus")
            form.follow_end = True
            self.assertEqual(form.date_to, date(2027, 3, 9))
        period = self._periodes()
        with Form(period) as form:
            form.date_from = date(2027, 2, 7)
        self.assertEqual((period.date_to, period.follow_end), (date(2027, 3, 8), True))

    def test_suivre_apres_l_annonce(self):
        self._recevoir(eid=AID_29)
        period = self._periodes()
        period.write({'date_from': date(2027, 2, 9), 'date_to': date(2027, 3, 10)})
        self.assertFalse(period.follow_start or period.follow_end)
        with Form(period) as form:
            form.follow_start = True
            form.follow_end = True
            self.assertEqual((form.date_from, form.date_to), (PREMIER, date(2027, 3, 8)))

    def test_periodes_deja_saisies_avant_cette_version(self):
        """Les dates d'une période existante ont été saisies : elles ne suivent rien."""
        self.assertFalse(self._period().follow_start or self._period(
            date(2025, 11, 9), date(2025, 12, 1)).follow_end)

    def test_ramadan_coupe_en_deux_horaires(self):
        """Les dix derniers jours à un autre horaire : la limite entre les deux périodes
        n'est pas un écart avec l'annonce."""
        self._period(PREMIER, date(2027, 2, 27))
        fin = self._period(date(2027, 2, 28), date(2027, 3, 9))
        self._recevoir(eid=AID_30)
        self.assertFalse(any(self._periodes().mapped('announcement_gap')))
        self._recevoir(eid=AID_29)
        self.assertEqual(self._periodes().filtered('announcement_gap'), fin)

    def test_jours_passes_refaits_quand_l_aid_est_annonce(self):
        """29 jours : le 9 mars sort du Ramadan et redevient un jour normal, férié ici."""
        with freeze_time('2027-03-08 20:30:00'):
            period = self.Period.create({
                'date_from': PREMIER, 'company_id': self.company.id, 'calendar_ids': [(6, 0, self.calendar.ids)]})
            self.assertEqual(self._planned(self.homme, date(2027, 3, 9)), [(9.0, 16.0)])
            self._recevoir(eid=AID_29)
            self.assertEqual(period.date_to, date(2027, 3, 8))
            self.assertEqual(self._planned(self.homme, date(2027, 3, 8)), [(9.0, 16.0)])
        with freeze_time('2027-03-12 20:00:00'):
            self.engine.sync(self.homme, date(2027, 3, 8), date(2027, 3, 11))
            self.assertEqual([self._entries(self.homme, date(2027, 3, d)) for d in (8, 9, 10, 11)],
                             [{'ABSENT': 7.0}, {'FERIE': 8.0}, {'FERIE': 8.0}, {'FERIE': 8.0}])


@tagged('post_install', '-at_install', 'dz_ramadan', 'dz_ramadan_annonce')
class TestPeriodePreparee(AnnonceCase):

    def test_premiere_fois(self):
        """Aucune période : elle est préparée, sans effet tant que les RH ne l'ont pas vue."""
        self._recevoir()
        period = self._periodes()
        self.assertEqual((period.state, *self._dates(period)), ('to_check', PREMIER, date(2027, 3, 9)))
        self.assertIn(self.calendar, period.calendar_ids)
        self.assertEqual(period.activity_ids.user_id, self.responsable)
        self.assertEqual(self._planned(self.homme, PREMIER), [(8.0, 12.0), (13.0, 17.0)])
        period.action_apply()
        self.assertEqual(self._planned(self.homme, PREMIER), [(9.0, 16.0)])
        self.assertFalse(period.activity_ids)

    def test_horaires_de_l_an_dernier(self):
        nuit = self._calendar('Équipe', self._night_lines())
        self._employee('Équipier', 'male', nuit)
        self._period()
        self._period(calendars=nuit, mode='same', hour_from=20, hour_to=2)
        self._recevoir()
        jours, equipe = self._periodes().sorted(lambda p: p.calendar_ids.id)
        self.assertEqual((jours.mode, jours.hour_to_female, jours.calendar_ids), ('by_sex', 15, self.calendar))
        self.assertEqual((equipe.hour_from, equipe.hour_to, equipe.calendar_ids), (20, 2, nuit))
        for period in jours | equipe:
            self.assertEqual((period.state, *self._dates(period)), ('to_check', PREMIER, date(2027, 3, 9)))
            self.assertTrue(period.follow_start and period.follow_end)

    def test_deux_horaires_l_an_dernier(self):
        """Ramadan coupé en deux : chaque moitié est reprise, bout à bout."""
        self._period(DEBUT, date(2026, 11, 20))
        self._period(date(2026, 11, 21), date(2026, 12, 8), hour_to=15)
        self._recevoir(eid=AID_29)
        debut, fin = self._periodes().sorted('date_from')
        self.assertEqual((debut.date_from, fin.date_to), (PREMIER, date(2027, 3, 8)))
        self.assertEqual(fin.date_from, debut.date_to + timedelta(days=1))

    def test_copie_deja_preparee(self):
        """La copie de l'an dernier, aux dates estimées, prend les dates annoncées."""
        copie = self._period(date(2026, 2, 18), date(2026, 3, 19)).copy()
        self.assertEqual(copie.date_from, date(2027, 2, 7))
        self._recevoir()
        self.assertEqual(self._periodes(), copie)
        self.assertEqual(self._dates(copie), (PREMIER, date(2027, 3, 9)))
        self.assertEqual(copie.state, 'to_check')
        self.assertTrue(copie.activity_ids, "sans validation, elle n'aurait aucun effet le jour venu")

    def test_supprimee_par_les_rh_pas_recreee(self):
        self._recevoir()
        self._periodes().unlink()
        self._recevoir()
        self._recevoir(eid=AID_30)
        self.assertFalse(self._periodes())

    def test_ramadan_deja_fini(self):
        """Client remis en route après l'Aïd : on ne prépare pas un Ramadan passé."""
        with freeze_time('2027-03-20 08:00:00'):
            self._recevoir(eid=AID_30)
        self.assertFalse(self._periodes())

    def test_vieille_annonce_ignoree(self):
        """Le bridge garde la dernière annonce : installé en décembre, Odoo n'en fait rien."""
        with freeze_time('2027-12-01 08:00:00'):
            self._recevoir(eid=AID_30)
        self.assertFalse(self._periodes())
        self.assertFalse(self._aid())

    def test_autres_societes(self):
        """Une filiale à l'étranger ou sans employé n'est pas concernée."""
        france = self.env['res.company'].create({'name': 'Filiale', 'country_id': self.env.ref('base.fr').id})
        vide = self.env['res.company'].create({'name': 'Sans employé'})
        cal = self._calendar('Paris', self._day_lines(), company=france)
        self._employee('Expatrié', 'male', cal, company=france)
        estimee = self._period(date(2027, 2, 9), date(2027, 3, 10), calendars=cal, company_id=france.id)
        self._recevoir(eid=AID_30)
        self.assertEqual(self._periodes(france), estimee)
        self.assertFalse(estimee.announcement_gap)
        self.assertFalse(self._periodes(vide))
        self.assertFalse(self._aid(france))
        self.assertTrue(self._periodes())

    @mute_logger(JOURNAL)
    def test_une_societe_en_erreur_n_arrete_pas_les_autres(self):
        autre = self.env['res.company'].create({'name': 'Autre'})
        cal = self._calendar('Autre jour', self._day_lines(), company=autre)
        self._employee('Autre employé', 'male', cal, company=autre)
        Period = type(self.Period)
        prepare = Period._prepare_from_announcement

        def en_panne(model, company, first_day):
            if company == autre:
                raise ValueError('panne')
            return prepare(model, company, first_day)
        self.patch(Period, '_prepare_from_announcement', en_panne)
        self._recevoir()
        self.assertTrue(self._periodes())
        self.assertFalse(self._periodes(autre))
        self.patch(Period, '_prepare_from_announcement', prepare)
        self._recevoir()
        self.assertTrue(self._periodes(autre), "retentée au passage suivant")

    @mute_logger(JOURNAL)
    def test_annonce_illisible(self):
        """29 ou 30 jours, 2 ou 3 jours fériés, de vraies dates : sinon rien ne bouge."""
        for payload in (None, 'x', {}, {'first_day': None}, {'first_day': '08/02/2027'}, {'first_day': 20270208},
                        {'first_day': '2027-02-08', 'eid_day': '2027-03-20', 'eid_days': 3},
                        {'first_day': '2027-02-08', 'eid_day': '2027-03-10', 'eid_days': 30}):
            self.Annonce._receive(payload)
        self.assertFalse(self._periodes())
        self.assertFalse(self._aid())


@tagged('post_install', '-at_install', 'dz_ramadan', 'dz_ramadan_annonce')
class TestAid(AnnonceCase):

    def test_ferie_de_l_aid(self):
        self._recevoir()
        self.assertFalse(self._aid())
        self._recevoir(eid=AID_30)
        self.assertEqual(self._aid(), [(AID_30, date(2027, 3, 12))], "3 jours par défaut")
        self._recevoir(eid=AID_29, days=2)
        self.assertEqual(self._aid(), [(AID_29, AID_30)], "annonce corrigée : le férié suit")
        self.assertIn('09/03/2027', self._periodes().eid_info)

    def test_nombre_de_jours_choisi_par_le_client(self):
        self._recevoir(eid=AID_30)
        action = self._periodes().action_open_eid()
        ferie = self.env['resource.calendar.leaves'].search(action['domain'])
        ferie.date_to = utc(date(2027, 3, 11), 24) - timedelta(seconds=1)
        self._recevoir(eid=AID_29)
        self.assertEqual(self._aid(), [(AID_30, date(2027, 3, 11))], "modifié par les RH : jamais remplacé")
        period = self._periodes()
        self.assertIn('09/03/2027', period.announcement_gap)
        self.assertTrue(self._alertes(period))
        ferie.write({'date_from': utc(AID_29, 0)})
        self.assertFalse(period.announcement_gap)
        self.assertFalse(self._alertes(period), "plus d'écart : l'alerte est close")

    def test_ferie_deja_saisi_par_les_rh(self):
        self._ferie(AID_30, date(2027, 3, 12), name='Fête')
        self._recevoir(eid=AID_30)
        self.assertEqual(self._aid(), [(AID_30, date(2027, 3, 12))], "pas de doublon")
        self.assertFalse(self._periodes().announcement_gap)

    def test_ferie_saisi_jour_par_jour(self):
        for n in range(3):
            self._ferie(AID_30 + timedelta(days=n), AID_30 + timedelta(days=n), name='Aïd %s' % (n + 1))
        self._recevoir(eid=AID_30)
        self.assertEqual(len(self._aid()), 3)
        self.assertFalse(self._periodes().announcement_gap)

    def test_ferie_estime_par_les_rh(self):
        """Saisi d'avance, un jour trop tôt et sans jour commun : signalé, pas doublé."""
        self._ferie(date(2027, 3, 7), date(2027, 3, 9), name="AID EL FITR")
        self._recevoir(eid=AID_30)
        self.assertEqual(self._aid(), [(date(2027, 3, 7), date(2027, 3, 9))])
        self.assertIn(jour(AID_30), self._periodes().announcement_gap)

    def test_ferie_voisin_qui_n_est_pas_l_aid(self):
        self._ferie(date(2027, 3, 8), date(2027, 3, 8), name='Journée de la femme')
        self._recevoir(eid=AID_30)
        self.assertEqual(self._aid(), [(date(2027, 3, 8),) * 2, (AID_30, date(2027, 3, 12))])
        self.assertFalse(self._periodes().announcement_gap)

    def test_ferie_supprime_par_les_rh_pas_recree(self):
        self._recevoir(eid=AID_30)
        self.env['resource.calendar.leaves'].search(self._periodes().action_open_eid()['domain']).unlink()
        self._recevoir(eid=AID_29)
        self.assertFalse(self._aid())

    def test_sans_horaire_de_ramadan(self):
        """Une société qui ne change pas d'horaire a supprimé la période : l'Aïd reste
        férié, et un férié mal placé est signalé sur la fiche de la société."""
        self._recevoir()
        self._periodes().unlink()
        self._ferie(AID_29, date(2027, 3, 11))
        self._recevoir(eid=AID_30)
        self.assertEqual(self._aid(), [(AID_29, date(2027, 3, 11))])
        self.assertIn(jour(AID_30), self._alertes(self.company.partner_id).note)

    def test_periode_de_reference_intacte(self):
        """L'annonce de 2027 ne touche pas le Ramadan de 2026."""
        period = self._period()
        self._recevoir(eid=AID_30)
        self.assertEqual(self._dates(period), (DEBUT, FIN))
        self.assertFalse(period.announcement_gap)
