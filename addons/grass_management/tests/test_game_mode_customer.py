from datetime import timedelta

from odoo import fields
from odoo.exceptions import ValidationError
from .common import isolate_from_demo
from odoo.tests.common import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestGrassGameModeAndCustomer(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        isolate_from_demo(cls.env)
        cls.company = cls.env.company
        cls.company.write({
            'grass_timezone': 'America/Lima', 'grass_opening_time': 8.0, 'grass_closing_time': 23.0,
            'grass_min_rental_minutes': 30, 'grass_deduct_pauses': True, 'grass_tax_rate': 0.0,
        })
        cls.court = cls.env['grass.court'].create({'name': 'M1', 'price_hour': 60})
        cls.court2 = cls.env['grass.court'].create({'name': 'M2', 'price_hour': 60})
        cls.tag = cls.env['res.partner.category'].create({'name': 'VIP test'})
        cls.partner = cls.env['res.partner'].create({
            'name': 'Cliente Completo', 'phone': '987654321', 'vat': '12345678',
            'email': 'cliente@test.pe', 'website': 'https://cliente.pe',
            'category_id': [(4, cls.tag.id)], 'comment': '<p>Paga con efectivo</p>',
            'street': 'Av. Test 123', 'city': 'Lima',
        })
        cls.operator = new_test_user(cls.env, 'grass_op9', groups='grass_management.group_grass_operator')
        cls.receptionist = new_test_user(cls.env, 'grass_rec9', groups='grass_management.group_grass_receptionist')
        cls.Session = cls.env['grass.session']

    def _res(self, court=None, **extra):
        vals = {'partner_id': self.partner.id, 'court_id': (court or self.court).id,
                'start_datetime': fields.Datetime.now(), 'duration_minutes': 60}
        vals.update(extra)
        res = self.env['grass.reservation'].create(vals)
        res.action_reserve()
        res.action_confirm()
        return res

    # --- datos del cliente ---------------------------------------------
    def test_customer_data_autoload(self):
        res = self._res()
        self.assertEqual(res.customer_phone, '987654321')
        self.assertEqual(res.customer_vat, '12345678')
        self.assertEqual(res.customer_email, 'cliente@test.pe')
        self.assertEqual(res.customer_website, 'https://cliente.pe')
        self.assertEqual(res.customer_tag_ids, self.tag)
        self.assertIn('Paga con efectivo', res.customer_notes)
        self.assertIn('Av. Test 123', res.customer_address)

    def test_customer_change_loads_new_data(self):
        other = self.env['res.partner'].create({'name': 'Otro', 'phone': '911222333', 'vat': '87654321'})
        res = self._res()
        res.partner_id = other
        self.assertEqual(res.customer_phone, '911222333')
        self.assertEqual(res.customer_vat, '87654321')
        self.assertFalse(res.customer_email)

    def test_partner_phone_change_propagates(self):
        res = self._res()
        self.partner.phone = '900000001'
        self.assertEqual(res.customer_phone, '900000001')

    def test_edit_in_reservation_updates_contact(self):
        res = self._res()
        res.write({'customer_phone': '955555555', 'customer_email': 'nuevo@test.pe', 'customer_vat': '11112222'})
        self.assertEqual(self.partner.phone, '955555555')
        self.assertEqual(self.partner.email, 'nuevo@test.pe')
        self.assertEqual(self.partner.vat, '11112222')

    def test_receptionist_edit_updates_contact(self):
        res = self._res().with_user(self.receptionist)
        res.customer_phone = '944444444'
        self.assertEqual(self.partner.phone, '944444444')

    def test_empty_phone_does_not_wipe_contact(self):
        res = self._res()
        res.customer_phone = False
        self.assertEqual(self.partner.phone, '987654321')

    def test_new_reservation_with_same_phone_leaves_contact_untouched(self):
        before = self.partner.write_date
        res = self._res(customer_phone='987654321')
        self.assertEqual(self.partner.phone, '987654321')
        self.assertEqual(self.partner.write_date, before)
        self.assertTrue(res.id)

    # --- modo de juego ---------------------------------------------------
    def test_default_mode_is_football(self):
        self.assertEqual(self._res().game_mode, 'football')

    def test_mode_can_change_before_start(self):
        res = self._res()
        res.game_mode = 'volley'
        self.assertEqual(res.game_mode, 'volley')

    def test_mode_locked_after_start(self):
        res = self._res(game_mode='volley')
        self.Session.with_user(self.operator).action_start_game(res.id)
        with self.assertRaises(ValidationError):
            res.game_mode = 'football'
        res.game_mode = 'volley'  # mismo valor: permitido
        self.assertEqual(res.game_mode, 'volley')

    def test_panel_exposes_game_mode(self):
        fut = self._res(court=self.court, game_mode='football')
        voley = self._res(court=self.court2, game_mode='volley')
        for res in (fut, voley):
            self.Session.with_user(self.operator).action_start_game(res.id)
        data = self.Session.with_user(self.operator).get_panel_data()
        modes = {c['id']: c['game_mode'] for c in data['courts'] if c.get('session_id')}
        self.assertEqual(modes[self.court.id], 'football')
        self.assertEqual(modes[self.court2.id], 'volley')

    def test_panel_time_fields_for_alarms(self):
        """El panel entrega tiempo jugado y restante: base de las alarmas del navegador."""
        res = self._res(game_mode='football')
        sid = self.Session.with_user(self.operator).action_start_game(res.id)
        self.Session.browse(sid).sudo().write(
            {'started_at': fields.Datetime.now() - timedelta(minutes=10)})
        data = self.Session.with_user(self.operator).get_panel_data()
        row = next(c for c in data['courts'] if c.get('session_id') == sid)
        self.assertAlmostEqual(row['elapsed_seconds'], 600, delta=5)
        self.assertAlmostEqual(row['remaining_seconds'], 3000, delta=5)
        self.assertTrue(row['clock_running'])
