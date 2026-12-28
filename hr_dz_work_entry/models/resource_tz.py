from odoo import fields, models


class ResourceCalendar(models.Model):
    _inherit = 'resource.calendar'

    tz = fields.Selection(default=lambda self: self.env.company._dz_default_tz())


class ResourceResource(models.Model):
    _inherit = 'resource.resource'

    tz = fields.Selection(default=lambda self: self.env.company._dz_default_tz())


class ResUsers(models.Model):
    _inherit = 'res.users'

    def write(self, vals):
        """À la première connexion de l'administrateur, Odoo recopie l'heure du PC sur l'horaire de
        la société : un PC mal réglé décalerait les heures de tous les employés."""
        calendar = self.env['resource.calendar']
        if vals.get('tz') and self == self.env.ref('base.user_admin', False) and not self.login_date:
            calendar = (self.resource_calendar_id or self.env.ref('resource.resource_calendar_std', False)
                        or calendar).sudo()
        kept = {cal: cal.tz for cal in calendar if (cal.company_id or self.env.company)._dz_is_algerian()}
        result = super().write(vals)
        for cal, tz in kept.items():
            if cal.tz != tz:
                cal.tz = tz
        return result
