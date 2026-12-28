"""Retrouve les mois faussés par D40, D41, D43 à D48, D50 et D51, et les recalcule si on le demande.

Avant ces corrections, une nuit (surtout coupée par une pause), un horaire flexible ou la
veille d'un jour férié pouvaient donner de fausses heures sup., un férié sans type une
absence, un férié saisi en retard n'était pas compté, et une nuit pointée un jour de repos,
ou un poste du soir quitté après minuit, restait sans sortie : les pointages bruts de ces
équipes sont réappariés. Un horaire resté en heure universelle décalait d'une heure les
retards, les départs anticipés et la pause. La mise à jour ne change rien aux mois déjà calculés : cet outil dit
lesquels, puis les refait.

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
from datetime import date, timedelta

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


def _travail(env, employee, start, end):
    """Heures de travail normal du mois."""
    return round(sum(env['hr.work.entry'].sudo().search([
        ('employee_id', '=', employee.id), ('date', '>=', start), ('date', '<=', end),
        ('work_entry_type_id.code', '=', 'WORK100')]).mapped('duration')), 2)


def _retards(env, employee, start, end):
    """(minutes de retard, minutes de départ anticipé) du mois."""
    if 'late_minutes' not in env['hr.attendance']._fields:
        return 0, 0
    attendances = env['hr.attendance'].sudo().search([
        ('employee_id', '=', employee.id), ('date', '>=', start), ('date', '<=', end)])
    return sum(attendances.mapped('late_minutes')), sum(attendances.mapped('early_leave_minutes'))


def _reapparier(env, employee, start, end):
    """Pointages bruts d'un employé dont le poste touche minuit : relus avec les règles
    d'aujourd'hui. Les présences corrigées par les RH restent. Rien n'est touché si des
    pointages bruts manquent : leurs présences disparaîtraient."""
    engine = env['hr.dz.work.entry.engine'].sudo()
    days = [start + timedelta(days=n) for n in range((end - start).days + 1)]
    if 'zkteco.device.attlog' not in env or not any(
            engine._night_bounds(employee, day) or engine._early_bounds(employee, day) for day in days):
        return
    Attlog, tz = env['zkteco.device.attlog'].sudo(), engine._tz(employee)
    since, until = engine._utc_bounds(start - timedelta(days=1), end + timedelta(days=1), tz)
    logs = Attlog.search([('employee_id', '=', employee.id), ('timestamp', '>=', since), ('timestamp', '<', until)])
    managed = env['hr.attendance'].sudo().search([
        ('employee_id', '=', employee.id), ('zkteco_transaction_id', '!=', False),
        ('check_in', '>=', since), ('check_in', '<', until)])
    if set(managed.mapped('check_in')) - set(logs.mapped('timestamp')):
        print("  %s | %s : pointages bruts incomplets, présences laissées telles quelles" % (
            employee.name, start.strftime('%m/%Y')))
        return
    engine.env['hr.attendance'].search([
        ('employee_id', '=', employee.id), ('check_in', '>=', since), ('check_in', '<', until)])._dz_redate()
    logs.filtered(lambda log: engine._utc_bounds(start, end, tz)[0] <= log.timestamp
                  < engine._utc_bounds(start, end, tz)[1])._resolve_days_for_logs()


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
            worked = _travail(scoped, employee, start, end)
            late = _retards(scoped, employee, start, end)
            on_holiday = _absences_un_ferie(scoped, employee, start, end)
            changed = False
            try:
                with env.cr.savepoint():
                    _reapparier(scoped, employee, start, end)
                    scoped['hr.dz.work.entry.engine'].schedule_changed(employee, start, end)
                    after = _heures_sup(scoped, employee, start, end)
                    worked = (worked, _travail(scoped, employee, start, end))
                    late = (late, _retards(scoped, employee, start, end))
                    changed = after != before or on_holiday > 0 or worked[0] != worked[1] or late[0] != late[1]
                    env.flush_all()
                    if not appliquer or state == 'validé' or not changed:
                        raise _Annuler
            except _Annuler:
                env.invalidate_all()
            if changed:
                result.append((employee, start, before, after, on_holiday, worked, late, state))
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
        rows = [row for row in result if row[-1] in wanted]
        print("%s : %d" % (title, len(rows)))
        for employee, month, before, after, on_holiday, worked, late, state in rows:
            print("  %s | %s | heures sup. : %g h → %g h | travail : %g h → %g h | retards : %d → %d min | "
                  "départs anticipés : %d → %d min | absences un jour férié : %g h → 0 h | bulletin : %s" % (
                      employee.name, month.strftime('%m/%Y'), before, after, *worked,
                      late[0][0], late[1][0], late[0][1], late[1][1], on_holiday, state))
    if appliquer:
        env.cr.commit()
        print("\nLes bulletins en brouillon suivent par « Paie → Recalculs de paie » (recalcul "
              "automatique activé) ; sinon, relancez leur calcul.")
    else:
        env.cr.rollback()


main(env)  # noqa: F821 — fourni par le shell d'Odoo
