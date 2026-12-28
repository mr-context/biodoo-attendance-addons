"""Mise à jour 19.0.3.10.0 : un numéro n'est plus celui d'un employé sur toutes les pointeuses (D52).

Avant, tout pointage allait à l'employé qui a ce numéro dans Odoo. Il faut maintenant que la
personne soit rattachée sur CETTE pointeuse, ou que l'employé y soit autorisé. Ceux dont des
pointages ont déjà été comptés sont donc inscrits comme rattachés : rien ne change pour eux.
Une personne ignorée par le RH le reste."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    env['zkteco.device.attlog'].flush_model()
    env['hr.employee'].flush_model(['zkteco_pin', 'active'])
    cr.execute("""
        SELECT DISTINCT log.device_id, log.pin, employee.id, employee.name
          FROM zkteco_device_attlog log
          JOIN hr_employee employee ON employee.id = log.employee_id AND employee.zkteco_pin = log.pin
         WHERE log.source = 'device' AND log.device_id IS NOT NULL AND employee.active""")
    counted, Users = cr.fetchall(), env['zkteco.device.user']
    known = {(user.device_id.id, user.pin): user for user in Users.search([])}
    missing = []
    for device_id, pin, employee_id, name in counted:
        user = known.get((device_id, pin))
        if not user:
            missing.append({'device_id': device_id, 'pin': pin, 'employee_id': employee_id, 'state': 'mapped',
                            'name_on_device': name})
        elif user.state == 'new':
            user.write({'employee_id': employee_id, 'state': 'mapped'})
    Users.create(missing)
