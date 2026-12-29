from datetime import timedelta

import pytz

from odoo import api, fields, models

from .hr_work_entry_engine import DEFAULT_TZ


class ResourceCalendarLeaves(models.Model):
    """Un férié saisi sans « type de prestation » est un jour férié ordinaire. Avant, le
    moteur l'ignorait et tout le monde était absent ce jour-là. Saisi, déplacé ou supprimé
    après coup, il refait les jours concernés (hr.dz.day.refresh)."""
    _inherit = 'resource.calendar.leaves'

    def _dz_can_set_type(self):
        """Champ réservé aux RH. Sans ce droit il reste vide, et le moteur s'en passe."""
        return self._has_field_access(self._fields['work_entry_type_id'], 'write')

    @api.model
    def default_get(self, fields_list):
        """À l'écran des jours fériés : le type est déjà proposé, et la journée va de 0 h à
        23 h 59 à l'heure de l'utilisateur. Odoo prend le fuseau du planning de la
        société ; resté en heure universelle, il proposait 1 h → 0 h 59 le lendemain."""
        res = super().default_get(fields_list)
        if 'resource_id' not in fields_list or res.get('resource_id'):
            return res
        engine = self.env['hr.dz.work.entry.engine']
        if 'work_entry_type_id' in fields_list and not res.get('work_entry_type_id') and self._dz_can_set_type():
            res['work_entry_type_id'] = engine._holiday_type().id
        if {'date_from', 'date_to'} <= set(fields_list) and not (
                {'default_date_from', 'default_date_to'} & set(self.env.context)):
            tz = pytz.timezone(self.env.context.get('tz') or self.env.user.tz or DEFAULT_TZ)
            today = engine._local_date(fields.Datetime.now(), tz)
            start, stop = engine._utc_bounds(today, today, tz)
            res.update(date_from=start, date_to=stop - timedelta(seconds=1))
        return res

    @api.onchange('resource_id')
    def _onchange_dz_resource_id(self):
        """Indisponibilité d'une personne : le type proposé pour un férié est retiré."""
        if self.resource_id and self.work_entry_type_id == self.env['hr.dz.work.entry.engine']._holiday_type():
            self.work_entry_type_id = False

    # ── Saisi, déplacé ou supprimé après coup ────────────────────────────────

    def _dz_holiday_facts(self):
        """{férié: ce qui change une journée}. Une indisponibilité personnelle et une
        période « temps de travail » sans type n'en sont pas (voir _public_holidays)."""
        return {holiday.id: (holiday.company_id, holiday.calendar_id, holiday.date_from, holiday.date_to,
                             holiday.work_entry_type_id, holiday.name)
                for holiday in self.sudo()
                if not holiday.resource_id and (holiday.work_entry_type_id or holiday.time_type == 'leave')}

    def _get_attendance_domain(self):
        """Odoo recalcule aussitôt les heures sup. de toute la société. Un férié passe déjà par
        _dz_refresh_holidays, en arrière-plan pour un grand effectif ; il ne reste à Odoo que
        les indisponibilités d'une personne."""
        return super(ResourceCalendarLeaves, self.filtered('resource_id'))._get_attendance_domain()

    @api.model
    def _dz_refresh_holidays(self, before, after):
        """Refait les jours déjà passés de chaque férié qui a changé : ceux qu'il quitte
        et ceux qu'il gagne."""
        Refresh = self.env['hr.dz.day.refresh'].sudo()
        spans = {fact for key in before.keys() | after.keys()
                 if (before.get(key) or ())[:-1] != (after.get(key) or ())[:-1]     # le nom ne compte pas
                 for fact in (before.get(key), after.get(key)) if fact}
        lines = Refresh.browse()
        for company, calendar, start, stop, _type, name in spans:
            lines |= Refresh._add_holiday(company, calendar, start, stop, name)
        Refresh._start(lines)

    def write(self, vals):
        if not {'date_from', 'date_to', 'company_id', 'calendar_id', 'resource_id', 'time_type',
                'work_entry_type_id'} & set(vals):
            return super().write(vals)
        before = self._dz_holiday_facts()
        result = super().write(vals)
        self._dz_refresh_holidays(before, self._dz_holiday_facts())
        return result

    def unlink(self):
        before = self._dz_holiday_facts()
        result = super().unlink()
        self._dz_refresh_holidays(before, {})
        return result

    @api.model_create_multi
    def create(self, vals_list):
        if self._dz_can_set_type():
            ordinary = self.env['hr.dz.work.entry.engine']._holiday_type().id
            vals_list = [vals if vals.get('work_entry_type_id') else dict(vals, work_entry_type_id=(
                not vals.get('resource_id') and vals.get('time_type', 'leave') == 'leave' and ordinary))
                for vals in vals_list]
        holidays = super().create(vals_list)
        holidays._dz_refresh_holidays({}, holidays._dz_holiday_facts())
        return holidays
