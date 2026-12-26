"""Crochets d'attribution des PIN : comportement par défaut inchangé, et
surcharge possible par un module privé (plafond, PIN supplémentaires)."""
from unittest import mock

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from ..models.hr_employee import HrEmployee


@tagged('post_install', '-at_install')
class TestPinCrochets(TransactionCase):

    def test_defaut_identique(self):
        """Le connecteur seul n'a pas de plafond ; le contrôle d'accès installé en pose un."""
        Emp = self.env['hr.employee']
        self.assertIsNone(HrEmployee._zkteco_pin_upper_bound(Emp))
        with mock.patch.object(type(Emp), '_zkteco_pin_upper_bound', lambda s: None):
            self.assertEqual(Emp._next_zkteco_pin(), str(max(Emp._zkteco_pins_in_use()) + 1))

    def test_pin_du_sas_compte(self):
        Emp = self.env['hr.employee']
        haut = max(Emp._zkteco_pins_in_use()) + 1000
        device = self.env['zkteco.device'].create({'serial_number': 'PINHOOK0001'})
        self.env['zkteco.device.user'].create({'device_id': device.id, 'pin': str(haut)})
        self.assertEqual(Emp._next_zkteco_pin(), str(haut + 1))

    def test_plafond_ignore_les_pin_au_dessus(self):
        """Un module privé plafonne sous sa plage jetable : un ticket à
        90 000 001 ne fait pas sauter les PIN des employés."""
        Emp = type(self.env['hr.employee'])
        base = max(self.env['hr.employee']._zkteco_pins_in_use())
        with mock.patch.object(Emp, '_zkteco_pin_upper_bound', lambda s: 90000000), \
             mock.patch.object(Emp, '_zkteco_pins_in_use', lambda s: {0, base, 90000001}):
            self.assertEqual(self.env['hr.employee']._next_zkteco_pin(), str(base + 1))

    def test_plafond_atteint(self):
        Emp = type(self.env['hr.employee'])
        with mock.patch.object(Emp, '_zkteco_pin_upper_bound', lambda s: 10), \
             mock.patch.object(Emp, '_zkteco_pins_in_use', lambda s: {0, 9}), \
             self.assertRaises(UserError):
            self.env['hr.employee']._next_zkteco_pin()

    def test_creation_employe_inchangee(self):
        attendu = self.env['hr.employee']._next_zkteco_pin()
        emp = self.env['hr.employee'].create({'name': 'Crochet PIN'})
        self.assertEqual(emp.zkteco_pin, attendu)

    def test_lot_sans_plafond_pins_consecutifs(self):
        premier = int(self.env['hr.employee']._next_zkteco_pin())
        emps = self.env['hr.employee'].create(
            [{'name': 'Lot %d' % i} for i in range(3)])
        self.assertEqual([int(p) for p in emps.mapped('zkteco_pin')],
                         [premier, premier + 1, premier + 2])

    def test_lot_franchit_le_plafond(self):
        Emp = type(self.env['hr.employee'])
        base = int(self.env['hr.employee']._next_zkteco_pin())
        # plafond juste au-dessus : seuls base et base+1 tiennent, le 3e déborde
        with mock.patch.object(Emp, '_zkteco_pin_upper_bound', lambda s: base + 2), \
             self.assertRaises(UserError):
            self.env['hr.employee'].create(
                [{'name': 'Plafond %d' % i} for i in range(3)])
