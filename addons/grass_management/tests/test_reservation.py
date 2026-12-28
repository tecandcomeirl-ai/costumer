from datetime import datetime, time, timedelta

import pytz

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from .common import isolate_from_demo
from odoo.tests.common import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestGrassReservation(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        isolate_from_demo(cls.env)
        cls.company = cls.env.company
        cls.company.write({
            'grass_timezone': 'America/Lima', 'grass_opening_time': 8.0, 'grass_closing_time': 23.0,
            'grass_min_rental_minutes': 30, 'grass_tax_rate': 0.0,
        })
        Court = cls.env['grass.court']
        cls.court = Court.create({'name': 'R1', 'price_hour': 60, 'price_half_hour': 35, 'price_extra_minute': 1})
        cls.court2 = Court.create({'name': 'R2', 'price_hour': 50})
        cls.partner = cls.env['res.partner'].create({'name': 'Cliente Test', 'phone': '999111222'})
        cls.cash = cls.env['grass.payment.method'].create({'name': 'Efectivo T', 'code': 'cash_t', 'method_type': 'cash'})
        cls.receptionist = new_test_user(cls.env, 'grass_rec', groups='grass_management.group_grass_receptionist')
        cls.supervisor = new_test_user(cls.env, 'grass_sup3', groups='grass_management.group_grass_supervisor')

    def _cs(self, court):
        """Estado de la cancha sin caché: es un campo calculado que depende de la hora y de otros modelos."""
        court.invalidate_recordset(['state'])
        return court.state

    def _utc(self, days, hour, minute=0):
        tz = pytz.timezone('America/Lima')
        today = pytz.utc.localize(fields.Datetime.now()).astimezone(tz).date()
        local = tz.localize(datetime.combine(today + timedelta(days=days), time(hour, minute)))
        return local.astimezone(pytz.utc).replace(tzinfo=None)

    def _book(self, court=None, days=3, hour=18, minutes=60, user=None, **extra):
        vals = {'partner_id': self.partner.id, 'court_id': (court or self.court).id,
                'start_datetime': self._utc(days, hour), 'duration_minutes': minutes}
        vals.update(extra)
        return self.env['grass.reservation'].with_user(user or self.env.user).create(vals)

    # --- cálculo -----------------------------------------------------
    def test_end_phone_and_sequence(self):
        res = self._book()
        self.assertEqual(res.end_datetime, res.start_datetime + timedelta(minutes=60))
        self.assertEqual(res.customer_phone, '999111222')
        self.assertTrue(res.name.startswith('RES-'))
        self.assertEqual(res.state, 'quote')

    def test_amounts(self):
        for minutes, expected in ((30, 35), (45, 50), (60, 60), (75, 75), (90, 95), (120, 120)):
            self.assertEqual(self._book(minutes=minutes).amount_total, expected, "minutos=%s" % minutes)

    def test_taxes(self):
        self.company.grass_tax_rate = 18.0
        res = self._book()
        self.assertEqual(res.amount_total, 60.0)
        self.assertAlmostEqual(res.amount_tax, 9.15, places=2)
        self.company.grass_prices_include_tax = False
        res2 = self._book(court=self.court2, days=4)
        self.assertAlmostEqual(res2.amount_total, 59.0, places=2)  # 50 + 18 %

    def test_end_inverse_updates_duration(self):
        res = self._book()
        res.end_datetime = res.start_datetime + timedelta(minutes=90)
        self.assertEqual(res.duration_minutes, 90)
        self.assertEqual(res.amount_total, 95)

    # --- anti-superposición ------------------------------------------
    def test_overlap_blocked_and_adjacent_allowed(self):
        a = self._book(hour=18)
        a.action_reserve()
        b = self._book(hour=18, minutes=60, days=3)
        b.write({'start_datetime': self._utc(3, 18, 30)})
        with self.assertRaises(ValidationError):
            b.action_reserve()
        c = self._book(hour=19)           # empieza cuando A termina
        c.action_reserve()
        self.assertEqual(c.state, 'reserved')
        d = self._book(court=self.court2, hour=18)   # otra cancha, mismo horario
        d.action_reserve()
        self.assertEqual(d.state, 'reserved')

    def test_quote_does_not_block_and_cancel_frees(self):
        a = self._book(hour=20)
        a.action_reserve()
        quote = self._book(hour=20)       # cotización superpuesta: permitida
        with self.assertRaises(ValidationError):
            quote.action_reserve()
        a.action_cancel()
        quote.action_reserve()
        self.assertEqual(quote.state, 'reserved')

    def test_outside_opening_hours(self):
        # El superusuario (carga de datos) está exento; un usuario normal no.
        with self.assertRaises(ValidationError):
            self._book(hour=22, minutes=90, user=self.supervisor)       # termina 23:30
        with self.assertRaises(ValidationError):
            self._book(hour=6, user=self.supervisor)
        self.assertTrue(self._book(hour=21, minutes=120, user=self.supervisor))  # termina 23:00

    def test_minimum_duration(self):
        with self.assertRaises(ValidationError):
            self._book(minutes=15)

    def test_maintenance_court_cannot_reserve(self):
        self.court2.manual_status = 'maintenance'
        res = self._book(court=self.court2)
        with self.assertRaises(ValidationError):
            res.action_reserve()

    # --- pagos y permisos --------------------------------------------
    def test_amount_paid_follows_payments(self):
        res = self._book()
        res.action_reserve()
        self.env['grass.payment'].create({
            'reservation_id': res.id, 'amount': 20, 'method_id': self.cash.id})
        self.assertEqual(res.amount_paid, 20)
        self.assertEqual(res.amount_balance, 40)
        with self.assertRaises(ValidationError):       # más que el saldo
            self.env['grass.payment'].create({
                'reservation_id': res.id, 'amount': 100, 'method_id': self.cash.id})

    def test_state_and_amount_protected(self):
        res = self._book().with_user(self.receptionist)
        with self.assertRaises(AccessError):
            res.write({'state': 'confirmed'})
        with self.assertRaises(AccessError):
            res.write({'amount_total': 1})

    def test_receptionist_flow_and_supervisor_schedule(self):
        Res = self.env['grass.reservation'].with_user(self.receptionist)
        res = Res.create({'partner_id': self.partner.id, 'court_id': self.court.id,
                          'start_datetime': self._utc(5, 17), 'duration_minutes': 60, 'state': 'confirmed'})
        self.assertEqual(res.state, 'quote', "El estado enviado al crear debe ignorarse")
        res.action_reserve()
        res.action_confirm()
        with self.assertRaises(AccessError):
            res.write({'start_datetime': self._utc(5, 19)})
        with self.assertRaises(AccessError):
            res.action_cancel()
        res.with_user(self.supervisor).write({'start_datetime': self._utc(5, 19)})
        self.assertEqual(res.start_datetime, self._utc(5, 19))
        res.with_user(self.supervisor).action_cancel()
        self.assertEqual(res.state, 'cancelled')

    def test_no_show_rules(self):
        future = self._book(days=6).with_user(self.receptionist)
        future.action_reserve()
        with self.assertRaises(UserError):
            future.action_no_show()
        past = self._book(days=-3).with_user(self.receptionist)
        past.action_reserve()
        past.action_no_show()
        self.assertEqual(past.state, 'no_show')

    def test_cannot_delete_active(self):
        res = self._book()
        res.action_reserve()
        with self.assertRaises(UserError):
            res.unlink()

    # --- estado de cancha y disponibilidad ---------------------------
    def test_court_state_follows_reservations(self):
        court = self.env['grass.court'].create({'name': 'R3', 'price_hour': 40})
        self.assertEqual(self._cs(court), 'available')
        soon = fields.Datetime.now() + timedelta(minutes=10)
        res = self.env['grass.reservation'].sudo().create({
            'partner_id': self.partner.id, 'court_id': court.id,
            'start_datetime': soon, 'duration_minutes': 60})
        res.action_reserve()
        self.assertEqual(self._cs(court), 'reserved')
        res.sudo().write({'state': 'in_game'})
        self.assertEqual(self._cs(court), 'playing')
        court.manual_status = 'maintenance'
        self.assertEqual(self._cs(court), 'maintenance')

    def test_availability_grid(self):
        res = self._book(hour=18)
        res.action_reserve()
        local_day = self._utc(3, 12).replace(tzinfo=pytz.utc).astimezone(pytz.timezone('America/Lima')).date()
        data = self.env['grass.reservation'].get_availability(fields.Date.to_string(local_day))
        row = next(r for r in data['courts'] if r['id'] == self.court.id)
        booked = [c for c in row['cells'] if c['reservation_id'] == res.id]
        self.assertEqual(len(booked), 1)
        self.assertEqual(booked[0]['colspan'], 2)       # 60 min = 2 bloques de 30
        self.assertEqual(booked[0]['status'], 'reserved')
        row2 = next(r for r in data['courts'] if r['id'] == self.court2.id)
        self.assertTrue(all(c['status'] == 'free' for c in row2['cells']))
        self.assertEqual(sum(c['colspan'] for c in row['cells']), 30)   # 08:00-23:00 → 30 bloques
