"""D84 : une mise à jour coupée après ce module ne rejoue pas son étape de fin (Odoo a déjà
enregistré la nouvelle version). Le rattrapage des oublis de sortie (D18) reste noté, et la
tâche des 15 minutes le fait."""
from pathlib import Path

from freezegun import freeze_time

from odoo.modules import get_module_path
from odoo.modules.migration import load_script
from odoo.tests import tagged

from .test_resolution import ResolutionCase, utc

STEPS = Path(get_module_path('zkteco_connector')) / 'migrations' / '19.0.3.4.0'


@tagged('post_install', '-at_install', 'dz_sortie_oubliee')
class TestRepriseMiseAJour(ResolutionCase):

    def _run(self, step):
        load_script(str(STEPS / ('%s-migrate.py' % step)), '%s-migrate' % step).migrate(self.env.cr, '19.0.3.3.0')
        self.env.invalidate_all()

    def _lost_day(self):
        """Comme avant la 19.0.3.4.0 : le pointage est là, sa présence a été effacée."""
        self._device_punch(self.day_emp, utc(5, 8), 0)
        raw = self.Attlog.search([('employee_id', '=', self.day_emp.id)])
        raw.attendance_id.unlink()
        raw.write({'state': 'anomaly'})
        self.assertFalse(self._atts(self.day_emp))

    def test_the_last_step_does_it_once(self):
        self._lost_day()
        with freeze_time(utc(20, 12)):
            self._run('post')
            self._run('end')
        self.assertEqual(self._atts(self.day_emp).check_in, utc(5, 8))
        self.assertFalse(self.env['ir.config_parameter'].get_param('zkteco_connector.lost_exits_from'))

    def test_the_task_does_it_when_the_update_was_cut(self):
        self._lost_day()
        with freeze_time(utc(20, 12)):
            self._run('post')
            self.Attlog._cron_resolve_recent()
        self.assertEqual(self._atts(self.day_emp).check_in, utc(5, 8))
        self.assertFalse(self.env['ir.config_parameter'].get_param('zkteco_connector.lost_exits_from'))

    def test_nothing_is_redone_later(self):
        self._lost_day()
        with freeze_time(utc(20, 12)):
            self.Attlog._cron_resolve_recent()
        self.assertFalse(self._atts(self.day_emp), 'sans mise à jour, seuls les trois derniers jours sont revus')
