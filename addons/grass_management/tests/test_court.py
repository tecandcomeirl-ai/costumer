from datetime import datetime

from psycopg2 import IntegrityError

from odoo.exceptions import AccessError, ValidationError
from .common import isolate_from_demo
from odoo.tests.common import TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger


@tagged('post_install', '-at_install')
class TestGrassCourt(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        isolate_from_demo(cls.env)
        cls.env.company.grass_timezone = 'America/Lima'
        cls.court = cls.env['grass.court'].create({
            'name': 'Test C1', 'price_hour': 60, 'price_half_hour': 35, 'price_extra_minute': 1,
        })
        cls.night = cls.env['grass.tariff.rule'].create({
            'name': 'Noche L-V', 'court_id': cls.court.id,
            'saturday': False, 'sunday': False,
            'hour_from': 18, 'hour_to': 23,
            'price_hour': 80, 'price_half_hour': 0, 'price_extra_minute': 1.5,
            'priority': 5,
        })

    def test_base_price_outside_rule(self):
        # Martes 24/11/2026 10:00 Lima = 15:00 UTC
        prices = self.court._get_prices(datetime(2026, 11, 24, 15, 0))
        self.assertEqual(prices['hour'], 60)
        self.assertFalse(prices['rule_id'])

    def test_night_rule_with_fallback(self):
        # Martes 24/11/2026 19:00 Lima = 00:00 UTC del 25
        prices = self.court._get_prices(datetime(2026, 11, 25, 0, 0))
        self.assertEqual(prices['hour'], 80)
        self.assertEqual(prices['half_hour'], 35, "0 en la regla debe caer al precio de la cancha")
        self.assertEqual(prices['extra_minute'], 1.5)
        self.assertEqual(prices['rule_id'], self.night.id)

    def test_rule_excluded_on_weekend(self):
        # Sábado 28/11/2026 19:00 Lima = 00:00 UTC del 29
        self.assertEqual(self.court._get_prices(datetime(2026, 11, 29, 0, 0))['hour'], 60)

    def test_end_hour_is_exclusive(self):
        # Martes 23:00 Lima = 04:00 UTC del 25: ya no aplica la regla
        self.assertEqual(self.court._get_prices(datetime(2026, 11, 25, 4, 0))['hour'], 60)

    def test_priority_and_court_specific_wins(self):
        self.env['grass.tariff.rule'].create({
            'name': 'General misma prioridad', 'price_hour': 99,
            'hour_from': 18, 'hour_to': 23, 'priority': 5,
        })
        self.assertEqual(self.court._get_prices(datetime(2026, 11, 25, 0, 0))['hour'], 80)
        self.env['grass.tariff.rule'].create({
            'name': 'General mayor prioridad', 'price_hour': 120,
            'hour_from': 18, 'hour_to': 23, 'priority': 10,
        })
        self.assertEqual(self.court._get_prices(datetime(2026, 11, 25, 0, 0))['hour'], 120)

    def test_invalid_hours(self):
        with self.assertRaises(ValidationError):
            self.night.hour_from = 23

    def test_rule_needs_a_day(self):
        with self.assertRaises(ValidationError):
            self.night.write({d: False for d in (
                'monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday')})

    @mute_logger('odoo.sql_db')
    def test_negative_price_rejected(self):
        with self.assertRaises(IntegrityError), self.cr.savepoint():
            self.env['grass.court'].create({'name': 'Neg', 'price_hour': -1})

    @mute_logger('odoo.sql_db')
    def test_duplicate_name_rejected(self):
        with self.assertRaises(IntegrityError), self.cr.savepoint():
            self.env['grass.court'].create({'name': 'Test C1', 'price_hour': 10})

    def test_company_settings_validation(self):
        with self.assertRaises(ValidationError):
            self.env.company.grass_opening_time = 23.5

    def test_security_roles(self):
        operator = new_test_user(self.env, 'grass_op', groups='grass_management.group_grass_operator')
        supervisor = new_test_user(self.env, 'grass_sup', groups='grass_management.group_grass_supervisor')
        admin = new_test_user(self.env, 'grass_adm', groups='grass_management.group_grass_admin')
        court = self.court
        # Operador: solo lectura
        self.assertEqual(court.with_user(operator).name, 'Test C1')
        with self.assertRaises(AccessError):
            court.with_user(operator).write({'name': 'X'})
        with self.assertRaises(AccessError):
            court.with_user(operator).action_set_maintenance()
        # Supervisor: cambia situación pero no crea
        court.with_user(supervisor).action_set_maintenance()
        self.assertEqual(court.state, 'maintenance')
        court.with_user(supervisor).action_set_active()
        with self.assertRaises(AccessError):
            self.env['grass.court'].with_user(supervisor).create({'name': 'Y', 'price_hour': 1})
        # Administrador: crea
        new = self.env['grass.court'].with_user(admin).create({'name': 'Z', 'price_hour': 1})
        self.assertTrue(new)
