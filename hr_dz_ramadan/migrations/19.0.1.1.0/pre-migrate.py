"""Les jours à refaire sont désormais communs à tous les horaires changés après coup
(hr.dz.day.refresh, module hr_dz_work_entry) : les lignes du Ramadan y sont reprises, la
tâche planifiée et la règle d'accès de l'ancien modèle partent avec lui."""


def migrate(cr, version):
    cr.execute("SELECT to_regclass('hr_dz_ramadan_refresh'), to_regclass('hr_dz_day_refresh')")
    if not all(cr.fetchone()):
        return
    cr.execute("ALTER TABLE hr_dz_day_refresh ADD COLUMN IF NOT EXISTS period_id integer")
    cr.execute("""
        INSERT INTO hr_dz_day_refresh (period_id, employee_id, company_id, reason, date_from, date_to, evening,
                                       state, error, closed_months, create_uid, write_uid, create_date, write_date)
        SELECT r.period_id, r.employee_id, r.company_id, p.name, r.date_from, r.date_to, r.evening,
               r.state, r.error, r.closed_months, r.create_uid, r.write_uid, r.create_date, r.write_date
          FROM hr_dz_ramadan_refresh r
     LEFT JOIN hr_dz_ramadan_period p ON p.id = r.period_id""")
    for name, table in (('ir_cron_ramadan_refresh', 'ir_cron'), ('ir_rule_ramadan_refresh_multi_company', 'ir_rule')):
        cr.execute("SELECT res_id FROM ir_model_data WHERE module = 'hr_dz_ramadan' AND name = %s", [name])
        row = cr.fetchone()
        if not row:
            continue
        action = None
        if table == 'ir_cron':
            cr.execute("SELECT ir_actions_server_id FROM ir_cron WHERE id = %s", row)
            action = cr.fetchone()
        cr.execute("DELETE FROM %s WHERE id = %%s" % table, row)
        if action:
            cr.execute("DELETE FROM ir_act_server WHERE id = %s", action)
        cr.execute("DELETE FROM ir_model_data WHERE module = 'hr_dz_ramadan' AND name = %s", [name])
