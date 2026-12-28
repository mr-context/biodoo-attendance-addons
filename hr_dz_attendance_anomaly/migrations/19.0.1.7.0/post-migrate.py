"""« Travail de nuit » ne signale plus que les nuits hors planning : les nuits prévues déjà
signalées quittent « À corriger ». Rien d'autre n'est rejugé."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    rule = env.ref('hr_dz_attendance_anomaly.anomaly_overnight', raise_if_not_found=False)
    if not rule:
        return
    engine = env['hr.dz.work.entry.engine']

    def is_planned(attendance):
        # Le jour selon les règles d'aujourd'hui : arrivé à 23:48 pour 0 h, c'est le
        # lendemain, même si la présence est encore rangée la veille.
        employee, check_in = attendance.employee_id, attendance.check_in
        day = engine._work_day(employee, check_in, engine._local_date(check_in, engine._tz(employee)))
        return not engine._unplanned_night(employee, day, check_in, attendance.check_out)

    planned = env['hr.attendance'].search(
        [('anomaly_ids', 'in', rule.ids), ('check_out', '!=', False)]).filtered(is_planned)
    planned.with_context(anomaly_skip_recompute=True).write({'anomaly_ids': [(3, rule.id)]})
    for count, attendances in planned.grouped(lambda a: len(a.anomaly_ids)).items():
        cr.execute("UPDATE hr_attendance SET anomaly_count = %s, is_anomaly = %s WHERE id IN %s",
                   [count, count > 0, tuple(attendances.ids)])
