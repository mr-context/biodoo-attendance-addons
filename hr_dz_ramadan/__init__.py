"""Horaires de Ramadan : périodes datées, et reprise de l'ancien hr_ramadan_schedule."""
import logging
from datetime import timedelta

from odoo import fields

from . import models

_logger = logging.getLogger(__name__)

ANCIENS_CHAMPS = ('is_ramadan', 'ramadan_mode', 'ramadan_hour_from', 'ramadan_hour_to',
                  'ramadan_hour_from_female', 'ramadan_hour_to_female', 'ramadan_start_date')


def _colonnes(env, table, noms):
    env.cr.execute("SELECT column_name FROM information_schema.columns WHERE table_name = %s AND column_name = ANY(%s)",
                   [table, list(noms)])
    return {nom for nom, in env.cr.fetchall()}


def _reprendre_ancien_module(env):
    """L'ancien module « HR Ramadan Schedule » a-t-il servi sur cette base ? Ses
    horaires passent dans une période « à vérifier », son interrupteur est coupé.

    Lu en SQL : que l'ancien module soit encore installé ou que son code ait disparu,
    le résultat est le même. La période reprise n'a aucun effet, et ne recalcule
    rien, tant qu'un responsable ne l'a pas appliquée : l'ancien module ne gardait ni
    date de fin ni historique, ses dates sont donc estimées.
    """
    if _colonnes(env, 'resource_calendar', ANCIENS_CHAMPS) != set(ANCIENS_CHAMPS):
        return
    env.flush_all()
    _rendre_les_heures_normales(env)
    env.cr.execute("""
        SELECT id, is_ramadan, ramadan_mode, ramadan_hour_from, ramadan_hour_to,
               ramadan_hour_from_female, ramadan_hour_to_female, ramadan_start_date
          FROM resource_calendar
         WHERE COALESCE(ramadan_hour_to, 0) > 0 AND (is_ramadan OR ramadan_start_date IS NOT NULL)
         ORDER BY id""")
    rows = env.cr.fetchall()    # tout de suite : la ligne suivante interroge aussi la base
    today = fields.Date.context_today(env['resource.calendar'])
    groups = {}
    for cal_id, _on, mode, start, stop, start_f, stop_f, first in rows:
        calendar = env['resource.calendar'].browse(cal_id)
        lines = calendar.attendance_ids.filtered(lambda a: a.day_period != 'lunch')
        # 0 voulait dire « l'heure de début du planning », ou « comme les hommes ».
        start = float(start or 0) or min(lines.mapped('hour_from'), default=8.0)
        stop = float(stop)
        by_sex = mode == 'gender'
        hours = (by_sex, start, stop,
                 (float(start_f or 0) or start) if by_sex else start, (float(stop_f or 0) or stop) if by_sex else stop)
        companies = calendar.company_id or env['hr.employee'].sudo().search(
            [('resource_calendar_id', '=', cal_id)]).company_id
        for company in companies:
            groups.setdefault((company, first or today, hours), []).append(cal_id)
    env.cr.execute("UPDATE resource_calendar SET is_ramadan = FALSE WHERE is_ramadan")
    env.invalidate_all()
    for (company, first, (by_sex, start, stop, start_f, stop_f)), calendar_ids in groups.items():
        period = env['hr.dz.ramadan.period'].with_company(company).create({
            'company_id': company.id, 'date_from': first, 'date_to': first + timedelta(days=29),
            'calendar_ids': [fields.Command.set(calendar_ids)], 'mode': 'by_sex' if by_sex else 'same',
            'hour_from': start, 'hour_to': stop, 'hour_from_female': start_f, 'hour_to_female': stop_f,
            'state': 'to_check'})
        period._ask_for_check(env._(
            "Cette période reprend les horaires de l'ancien réglage « Mode Ramadan », avec des dates "
            "estimées. Elle n'a aucun effet tant qu'elle n'est pas appliquée."))
        _logger.info("Ramadan — horaires de l'ancien module repris dans « %s » (%s), à vérifier",
                     period.name, company.name)


def _rendre_les_heures_normales(env):
    """Une version de l'ancien module remplaçait les heures du planning et gardait
    les vraies à côté : elles reviennent. Sinon, le planning n'est pas touché."""
    if len(_colonnes(env, 'resource_calendar_attendance', ('original_hour_from', 'original_hour_to'))) != 2:
        return
    env.cr.execute("""
        SELECT calendar_id, id, original_hour_from, original_hour_to FROM resource_calendar_attendance
         WHERE original_hour_to > 0 AND calendar_id IS NOT NULL ORDER BY calendar_id""")
    by_calendar = {}
    for cal_id, line_id, start, stop in env.cr.fetchall():
        by_calendar.setdefault(cal_id, []).append(
            fields.Command.update(line_id, {'hour_from': float(start or 0), 'hour_to': float(stop)}))
    # D'un bloc par planning : ligne par ligne, deux créneaux pourraient se chevaucher un instant.
    for cal_id, commands in by_calendar.items():
        env['resource.calendar'].browse(cal_id).write({'attendance_ids': commands})
    env.flush_all()
    env.cr.execute("""UPDATE resource_calendar_attendance SET original_hour_from = 0, original_hour_to = 0
                       WHERE original_hour_to > 0""")
    env.invalidate_all()


def post_init_hook(env):
    _reprendre_ancien_module(env)
