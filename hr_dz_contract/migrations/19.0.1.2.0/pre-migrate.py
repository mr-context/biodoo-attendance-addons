from odoo.tools.sql import column_exists


def migrate(cr, version):
    """Les jours et heures du mois ne sont plus enregistrés : l'ancien chiffre est gardé à part."""
    if not column_exists(cr, 'hr_version', 'working_days_per_month'):
        return
    cr.execute("""
        ALTER TABLE hr_version ADD COLUMN IF NOT EXISTS dz_days_before integer,
                               ADD COLUMN IF NOT EXISTS dz_hours_before numeric""")
    cr.execute("UPDATE hr_version SET dz_days_before = working_days_per_month, dz_hours_before = monthly_hours")
