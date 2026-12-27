"""Retrouve les mois faussés par D40, D41, D43, D44, D45 et D46, et les recalcule si on le demande.

Avant ces corrections, une nuit (surtout coupée par une pause), un horaire flexible ou la
veille d'un jour férié pouvaient donner de fausses heures sup., un férié sans type une
absence, et un férié saisi en retard n'était pas compté. La mise à jour
ne change rien aux mois déjà calculés : cet outil dit lesquels, puis les refait.

SIMULATION par défaut : chaque mois est recalculé puis annulé, rien n'est enregistré.
Un mois dont le bulletin est validé n'est JAMAIS recalculé : il est listé, avec l'écart,
pour une régularisation le mois suivant. Les décisions des RH sont gardées.

À lancer avec le shell d'Odoo, après une sauvegarde, depuis odooVx/odoo19 :

    BIODOO_DU=2026-10-01 .venv/bin/python odoo-bin shell -c odoo.conf \\
        -d MA_BASE --no-http < biodoo_attendance/outils/recalculer_mois.py

    BIODOO_DU         premier mois à examiner (obligatoire)
    BIODOO_APPLIQUER  « oui » pour enregistrer (sinon : simulation)
"""
import os
from datetime import date

from dateutil.relativedelta import relativedelta

from odoo import fields


class _Annuler(Exception):
    """Défait le recalcul d'un mois (point de reprise)."""


def _heures_sup(env, employee, start, end):
    """Heures sup. approuvées du mois."""
    return round(sum(env['hr.attendance.overtime.line'].sudo().search([
        ('employee_id', '=', employee.id), ('date', '>=', start), ('date', '<=', end),
        ('status', '=', 'approved'), ('amount_rate', '>', 1)]).mapped('manual_duration')), 2)


def _absences_un_ferie(env, employee, start, end):
    """Heures d'absence posées un jour férié (D44)."""
    engine = env['hr.dz.work.entry.engine'].sudo()
    holidays = engine._public_holidays(employee.company_id, start, end, engine._tz(employee))
    return round(sum(entry.duration for entry in env['hr.work.entry'].sudo().search([
        ('employee_id', '=', employee.id), ('date', '>=', start), ('date', '<=', end),
        ('work_entry_type_id.code', '=', 'ABSENT')])
        if engine._holiday_on(holidays, entry.date, engine._calendar(employee, employee._get_version(entry.date)))), 2)


def _bulletin(env, employee, start, end):
    """'validé', 'brouillon' ou 'aucun'."""
    if 'hr.payslip' not in env:
        return 'aucun'
    slips = env['hr.payslip'].sudo().search([
        ('employee_id', '=', employee.id), ('credit_note', '=', False), ('state', '!=', 'cancel'),
        ('date_from', '<=', end), ('date_to', '>=', start)])
    return 'validé' if 'done' in slips.mapped('state') else 'brouillon' if slips else 'aucun'


def examiner(env, premier, appliquer):
    today = fields.Date.context_today(env.user)
    result = []
    for employee in env['hr.dz.work.entry.engine']._attendance_employees(env['hr.employee'].sudo().search([], order='company_id, name')):
        scoped = env(context=dict(env.context, allowed_company_ids=employee.company_id.ids))
        employee = employee.with_env(scoped)
        start = premier.replace(day=1)
        while start <= today:      # dans l'ordre : une semaine à cheval touche deux mois
            end = start + relativedelta(months=1, days=-1)
            state = _bulletin(scoped, employee, start, end)
            before, after = _heures_sup(scoped, employee, start, end), 0
            on_holiday = _absences_un_ferie(scoped, employee, start, end)
            changed = False
            try:
                with env.cr.savepoint():
                    scoped['hr.dz.work.entry.engine'].schedule_changed(employee, start, end)
                    after = _heures_sup(scoped, employee, start, end)
                    changed = after != before or on_holiday > 0
                    env.flush_all()
                    if not appliquer or state == 'validé' or not changed:
                        raise _Annuler
            except _Annuler:
                env.invalidate_all()
            if changed:
                result.append((employee, start, before, after, on_holiday, state))
            start += relativedelta(months=1)
    return result


def main(env):
    if not os.environ.get('BIODOO_DU'):
        print("Indiquez le premier mois à examiner : BIODOO_DU=2026-10-01")
        return
    appliquer = os.environ.get('BIODOO_APPLIQUER') == 'oui'
    result = examiner(env, date.fromisoformat(os.environ['BIODOO_DU']), appliquer)
    print("\n%s\n" % ("RECALCUL ENREGISTRÉ" if appliquer else "SIMULATION : rien n'est enregistré"))
    for title, wanted in (
            ("Mois à recalculer" if not appliquer else "Mois recalculés", ('brouillon', 'aucun')),
            ("Bulletins déjà validés, inchangés : à régulariser le mois suivant", ('validé',))):
        rows = [row for row in result if row[5] in wanted]
        print("%s : %d" % (title, len(rows)))
        for employee, month, before, after, on_holiday, state in rows:
            print("  %s | %s | heures sup. : %g h → %g h | absences un jour férié : %g h → 0 h | bulletin : %s" % (
                employee.name, month.strftime('%m/%Y'), before, after, on_holiday, state))
    if appliquer:
        env.cr.commit()
        print("\nLes bulletins en brouillon suivent par « Paie → Recalculs de paie » (recalcul "
              "automatique activé) ; sinon, relancez leur calcul.")
    else:
        env.cr.rollback()


main(env)  # noqa: F821 — fourni par le shell d'Odoo
