"""
L'annonce officielle du Ramadan : son premier jour, puis le premier jour de l'Aïd.

L'éditeur l'envoie au serveur de licences ; Odoo la lit dans le statut du bridge
(zkteco_connector). Elle met à jour les périodes qui la suivent et crée les jours
fériés de l'Aïd.

Une date saisie par les RH n'est jamais remplacée : l'écart est affiché sur la
période et signalé une fois par une activité.
"""
import logging
import re
import unicodedata
from datetime import date, timedelta

import pytz
from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.addons.hr_dz_work_entry.models.hr_work_entry_engine import DEFAULT_TZ
from odoo.exceptions import ValidationError

_logger = logging.getLogger(__name__)

LENGTHS = (29, 30)
EID_DAYS = (2, 3)
# Deux premiers jours plus proches que cela parlent du même Ramadan.
SAME_RAMADAN = timedelta(days=20)
# Le bridge garde la dernière annonce pour toujours : plus ancienne, elle n'apprend rien.
TOO_OLD = timedelta(days=120)
# Un férié saisi d'avance se reconnaît à son nom, à quelques jours près.
EID_AROUND = timedelta(days=4)
EID_NAME = re.compile(r'\b(aid|eid)\b|fitr')
ACTIVITY = 'hr_dz_ramadan.activity_type_announcement'


def date_label(day):
    return day.strftime('%d/%m/%Y')


class HrDzRamadanAnnouncement(models.Model):
    _name = 'hr.dz.ramadan.announcement'
    _description = 'Annonce officielle du Ramadan'
    _order = 'first_day desc'
    _rec_name = 'first_day'

    first_day = fields.Date(string='Premier jour', required=True)
    eid_day = fields.Date(string="Premier jour de l'Aïd")
    eid_days = fields.Integer(string="Jours fériés de l'Aïd", default=3)
    # Une seule fois par société : ce que les RH ont supprimé ensuite n'est pas recréé.
    period_company_ids = fields.Many2many('res.company', 'hr_dz_ramadan_announcement_period_rel')
    eid_company_ids = fields.Many2many('res.company', 'hr_dz_ramadan_announcement_eid_rel')
    # Sociétés pas encore mises à jour ; une erreur est retentée au passage suivant.
    todo_company_ids = fields.Many2many('res.company', 'hr_dz_ramadan_announcement_todo_rel')

    # ── Réception ────────────────────────────────────────────────────────────

    @api.model
    def _receive(self, payload):
        """L'annonce telle que le bridge la donne, tous les quarts d'heure :
        {'first_day': '2027-02-08', 'eid_day': '2027-03-10', 'eid_days': 3}.
        Déjà connue, elle ne fait rien."""
        vals = self._read_payload(payload)
        if not vals:
            return
        known = self.search([
            ('first_day', '>=', vals['first_day'] - SAME_RAMADAN),
            ('first_day', '<=', vals['first_day'] + SAME_RAMADAN)], limit=1)
        if not known and vals['first_day'] < self._today() - TOO_OLD:
            return
        if not known or any(known[name] != value for name, value in vals.items()):
            vals['todo_company_ids'] = [fields.Command.set(self._companies().ids)]
            _logger.info("Annonce du Ramadan : premier jour %s, Aïd %s", vals['first_day'],
                         vals.get('eid_day') or 'pas encore annoncé')
            if known:
                known.write(vals)
            else:
                known = self.create(vals)
        known._apply()

    @api.model
    def _read_payload(self, payload):
        """Valeurs contrôlées, ou None. Sans Aïd, rien n'en est dit : un bridge resté
        hors ligne ne doit pas effacer un Aïd déjà reçu."""
        if not isinstance(payload, dict) or not payload.get('first_day'):
            return None
        try:
            vals = {'first_day': date.fromisoformat(payload['first_day'])}
            if payload.get('eid_day'):
                vals.update(eid_day=date.fromisoformat(payload['eid_day']),
                            eid_days=int(payload.get('eid_days') or max(EID_DAYS)))
        except (TypeError, ValueError):
            _logger.warning("Annonce du Ramadan illisible : %s", payload)
            return None
        if 'eid_day' in vals and ((vals['eid_day'] - vals['first_day']).days not in LENGTHS
                                  or vals['eid_days'] not in EID_DAYS):
            _logger.warning("Annonce du Ramadan refusée (29 ou 30 jours, 2 ou 3 jours d'Aïd) : %s", payload)
            return None
        return vals

    @api.model
    def _today(self):
        return fields.Date.context_today(self.with_context(tz=DEFAULT_TZ))

    @api.model
    def _companies(self):
        """L'annonce algérienne ne vaut pas pour une filiale à l'étranger."""
        return self.env['res.company'].sudo().search([]).filtered(self._concerns)

    @api.model
    def _concerns(self, company):
        return company.country_id.code in (False, 'DZ')

    def _apply(self):
        """Chaque société à part : une erreur chez l'une n'arrête pas les autres."""
        self.ensure_one()
        for company in self.todo_company_ids:
            try:
                with self.env.cr.savepoint():
                    self.with_company(company).with_context(
                        allowed_company_ids=company.ids, tz=DEFAULT_TZ)._apply_to(company)
                    self.todo_company_ids = [fields.Command.unlink(company.id)]
            except Exception:  # biodoo: except-ok journalisé, retenté dans un quart d'heure
                self.env.registry.clear_cache()     # les horaires annulés y étaient peut-être
                _logger.exception("Annonce du Ramadan non appliquée à %s", company.name)

    def _apply_to(self, company):
        Period = self.env['hr.dz.ramadan.period']
        periods = self._periods(company)
        if company not in self.period_company_ids:
            self.period_company_ids = [fields.Command.link(company.id)]
            if not periods and self._today() <= self._last_day():
                periods = Period._prepare_from_announcement(company, self.first_day)
        periods._follow(self)
        if self.eid_day:
            self._set_eid(company)
        for record, gap in self._gaps(company):
            self._warn(record, gap, company)
        periods.filtered(lambda p: p.state == 'to_check')._ask_for_check(_(
            "Le Ramadan est annoncé pour le %s. Vérifiez l'horaire et les plannings, puis appliquez la période : "
            "sans cela, l'horaire normal reste en vigueur.", date_label(self.first_day)))

    def _last_day(self):
        return (self.eid_day or self.first_day + timedelta(days=max(LENGTHS))) - timedelta(days=1)

    # ── Périodes ─────────────────────────────────────────────────────────────

    @api.model
    def _for(self, company, day):
        """Annonce du Ramadan auquel appartient une période de cette société commençant ce jour."""
        if not day or not self._concerns(company.sudo()):
            return self.browse()
        return self.search([
            ('first_day', '<=', day + SAME_RAMADAN),
            ('first_day', '>', day - timedelta(days=max(LENGTHS)))], limit=1)

    def _periods(self, company):
        return self.env['hr.dz.ramadan.period'].sudo().search([
            ('company_id', '=', company.id), ('date_from', '>=', self.first_day - SAME_RAMADAN),
            ('date_from', '<', self.first_day + timedelta(days=max(LENGTHS)))], order='date_from')

    # ── Jours fériés de l'Aïd ────────────────────────────────────────────────

    def _announced_eid(self):
        self.ensure_one()
        return [self.eid_day + timedelta(days=n) for n in range(self.eid_days)] if self.eid_day else []

    def _eid_holidays(self, company):
        """{jour: fériés} de l'Aïd dans la société : créés par l'annonce, posés sur les jours
        annoncés, ou saisis d'avance sous ce nom."""
        announced = self._announced_eid()
        if not announced:
            return {}
        by_day = self.env['hr.dz.work.entry.engine']._public_holidays(
            company, announced[0] - EID_AROUND, announced[-1] + EID_AROUND, pytz.timezone(DEFAULT_TZ))
        there = {holiday for day in announced for holiday in by_day.get(day, ())}

        def is_eid(holiday):
            name = unicodedata.normalize('NFKD', holiday.name or '').encode('ascii', 'ignore').decode().lower()
            return holiday in there or holiday.dz_ramadan_announcement_id == self or EID_NAME.search(name)
        found = {day: holidays.filtered(is_eid) for day, holidays in by_day.items()}
        return {day: holidays for day, holidays in found.items() if holidays}

    def _set_eid(self, company):
        """Crée le férié, ou déplace celui de l'annonce. Saisi, modifié ou supprimé par les
        RH, il reste comme ils l'ont voulu."""
        Leaves = self.env['resource.calendar.leaves'].sudo().with_context(dz_announcement=True)
        days = self._announced_eid()
        start, stop = self.env['hr.dz.work.entry.engine']._utc_bounds(days[0], days[-1], pytz.timezone(DEFAULT_TZ))
        vals = {'date_from': start, 'date_to': stop - timedelta(seconds=1)}
        ours = Leaves.search([('dz_ramadan_announcement_id', '=', self.id), ('company_id', '=', company.id)])
        try:
            with self.env.cr.savepoint():
                if ours:
                    ours.write(vals)
                elif company not in self.eid_company_ids and not self._eid_holidays(company):
                    Leaves.create(dict(vals, name=_("Aïd el-Fitr"), company_id=company.id,
                                       dz_ramadan_announcement_id=self.id))
        except ValidationError as exc:
            # Deux fériés ne se chevauchent pas : celui des RH reste, l'écart leur est signalé.
            _logger.info("Férié de l'Aïd non posé pour %s : %s", company.name, exc)
        self.eid_company_ids = [fields.Command.link(company.id)]

    def _eid_gap(self, company):
        """Ce qui sépare les fériés de la société de l'Aïd annoncé, sinon False."""
        announced, found = self._announced_eid(), sorted(self._eid_holidays(company))
        if announced == found:
            return False
        if not found:
            return _("Aïd annoncé férié %s : aucun jour férié n'est saisi.", self._days_label(announced))
        return _("Aïd annoncé férié %(announced)s, vos jours fériés : %(found)s.",
                 announced=self._days_label(announced), found=self._days_label(found))

    @api.model
    def _days_label(self, days):
        if (days[-1] - days[0]).days == len(days) - 1 > 0:
            return _("du %(first)s au %(last)s", first=date_label(days[0]), last=date_label(days[-1]))
        return ', '.join(date_label(day) for day in days)

    # ── Écarts avec ce que les RH ont saisi ──────────────────────────────────

    def _gaps(self, company):
        """[(fiche qui porte l'alerte, écart)]. Sans période, c'est la fiche de la société."""
        periods = self._periods(company)
        periods.invalidate_recordset(['announcement_gap'])
        if periods:
            return [(period, period.announcement_gap) for period in periods]
        return [(company.partner_id, self._eid_gap(company))]

    def _warn(self, record, gap, company):
        warning = self._warnings(record)
        note = Markup('<p>%s</p><p>%s</p>') % (gap or '', _(
            "Vos dates n'ont pas été modifiées. Corrigez-les, ou gardez-les si c'est voulu."))
        if not gap:
            self._close(warning)
        elif warning:
            warning.note = note
        else:
            record.activity_schedule(
                ACTIVITY, summary=_("Ramadan : différent de l'annonce officielle"), note=note,
                user_id=self.env['hr.dz.ramadan.period']._responsible(company).id)

    @api.model
    def _warnings(self, record):
        return record.activity_ids.filtered(lambda a: a.activity_type_id == self.env.ref(ACTIVITY))

    @api.model
    def _close(self, warnings):
        if warnings:
            warnings.action_feedback(feedback=_("Plus d'écart avec l'annonce."))

    @api.model
    def _close_solved(self, companies):
        """Une date ou un férié vient d'être corrigé : l'alerte devenue sans objet est close."""
        announcement = self.sudo().search([], limit=1)
        for company in companies.sudo() if announcement else ():
            for record, gap in announcement._gaps(company):
                if not gap:
                    self._close(self._warnings(record))
