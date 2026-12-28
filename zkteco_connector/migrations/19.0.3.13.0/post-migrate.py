"""Mise à jour 19.0.3.13.0 : un numéro redonné n'emporte plus rien de la personne d'avant (D55).

Les numéros déjà libérés entrent dans la mémoire des anciens numéros, à la date de leur dernier
changement ; leurs gabarits ne sont plus sur la pointeuse."""


def migrate(cr, version):
    cr.execute("""
        INSERT INTO zkteco_device_old_pin (device_id, company_id, pin, employee_id, until,
                                           create_uid, create_date, write_uid, write_date)
        SELECT person.device_id, person.company_id, person.pin, person.employee_id, person.write_date,
               1, now() AT TIME ZONE 'UTC', 1, now() AT TIME ZONE 'UTC'
          FROM zkteco_device_user person
         WHERE person.state = 'deleted'
           AND NOT EXISTS (SELECT 1 FROM zkteco_device_old_pin former
                            WHERE former.device_id = person.device_id AND former.pin = person.pin
                              AND former.employee_id IS NOT DISTINCT FROM person.employee_id)""")
    cr.execute("UPDATE zkteco_device_biodata biodata SET on_device = FALSE FROM zkteco_device_user person "
               "WHERE person.id = biodata.device_user_id AND person.state = 'deleted'")
