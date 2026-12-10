from datetime import timedelta

from odoo import fields
from .common import isolate_from_demo
from odoo.tests.common import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestGrassFlow(TransactionCase):
    """Jornada completa de punta a punta, con un usuario de cada rol."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        isolate_from_demo(cls.env)
        cls.company = cls.env.company
        cls.company.write({
            'grass_timezone': 'America/Lima', 'grass_opening_time': 0.0, 'grass_closing_time': 24.0,
            'grass_min_rental_minutes': 30, 'grass_billing_increment': 5, 'grass_grace_minutes': 5,
            'grass_tax_rate': 0.0, 'grass_require_cash_session': True, 'grass_allow_negative_stock': False,
            'grass_cashier_max_discount': 0.0})
        cls.users = {role: new_test_user(cls.env, 'grass_flow_%s' % role, groups='grass_management.group_grass_%s' % role)
                     for role in ('operator', 'receptionist', 'cashier', 'supervisor', 'admin')}
        cls.court = cls.env['grass.court'].create(
            {'name': 'FL1', 'price_hour': 60, 'price_half_hour': 35, 'price_extra_minute': 1})
        cls.partner = cls.env['res.partner'].create({'name': 'Cliente Jornada', 'phone': '999000111'})
        cls.cash = cls.env.ref('grass_management.payment_method_cash')
        cls.yape = cls.env.ref('grass_management.payment_method_yape')
        warehouse = cls.env['stock.warehouse'].search([('company_id', '=', cls.company.id)], limit=1)
        cls.product = cls.env['product.product'].create({
            'name': 'Agua Jornada', 'type': 'consu', 'is_storable': True, 'list_price': 3.0,
            'grass_sellable': True, 'grass_min_stock': 2})
        cls.env['stock.quant'].with_context(inventory_mode=True).create({
            'product_id': cls.product.id, 'location_id': warehouse.lot_stock_id.id,
            'inventory_quantity': 10}).action_apply_inventory()

    def test_full_day(self):
        U = self.users
        # 1. Sin caja abierta no se puede cobrar
        res = self.env['grass.reservation'].create({
            'partner_id': self.partner.id, 'court_id': self.court.id,
            'start_datetime': fields.Datetime.now(), 'duration_minutes': 60})
        res.with_user(U['receptionist']).action_reserve()
        res.with_user(U['receptionist']).action_confirm()
        wizard = self.env['grass.payment.wizard'].with_user(U['receptionist']).create(
            {'reservation_id': res.id, 'amount': 20, 'method_id': self.cash.id})
        with self.assertRaises(Exception):
            wizard.action_confirm()

        # 2. El cajero abre caja
        cash = self.env['grass.cash.session'].with_user(U['cashier']).create({'opening_balance': 100.0})
        self.assertEqual(cash.state, 'open')

        # 3. Adelanto, inicio de juego (operador) y tiempo extra
        self.env['grass.payment.wizard'].with_user(U['receptionist']).create(
            {'reservation_id': res.id, 'amount': 20, 'method_id': self.cash.id}).action_confirm()
        session_id = self.env['grass.session'].with_user(U['operator']).action_start_game(res.id)
        session = self.env['grass.session'].browse(session_id)
        session.sudo().write({'started_at': fields.Datetime.now() - timedelta(minutes=70)})
        result = session.with_user(U['operator']).action_finish()
        self.assertGreater(result['overrun_minutes'], 0)
        self.assertGreater(res.amount_total, 60)
        extra = res.amount_extra
        self.assertEqual(res.amount_total, 60 + extra)
        self.assertEqual(res.state, 'finished')

        # 4. Cobro del saldo (efectivo + Yape)
        balance = res.amount_balance
        self.assertEqual(balance, res.amount_total - 20)
        self.env['grass.payment.wizard'].with_user(U['receptionist']).create(
            {'reservation_id': res.id, 'amount': 10, 'method_id': self.yape.id, 'reference': 'FLOW-001',
             'payment_type': 'balance'}).action_confirm()
        self.env['grass.payment.wizard'].with_user(U['receptionist']).create(
            {'reservation_id': res.id, 'amount': balance - 10, 'method_id': self.cash.id,
             'payment_type': 'balance'}).action_confirm()
        self.assertEqual(res.amount_balance, 0)
        self.assertEqual(res.payment_status, 'paid')

        # 5. Venta de productos y movimiento de caja
        sale = self.env['grass.sale'].with_user(U['cashier']).create({
            'payment_mode': 'now', 'method_id': self.cash.id,
            'line_ids': [(0, 0, {'product_id': self.product.id, 'quantity': 4})]})
        sale.action_confirm()
        self.assertEqual(sale.amount_total, 12)
        self.env['grass.cash.move'].with_user(U['cashier']).create({
            'session_id': cash.id, 'move_type': 'expense', 'category': 'service',
            'concept': 'Pago de luz', 'amount': 15.0})

        # 6. Totales de la caja
        cash.invalidate_recordset()
        cash_collected = 20 + (balance - 10) + 12          # adelanto + saldo en efectivo + venta
        self.assertAlmostEqual(cash.amount_cash, cash_collected, places=2)
        self.assertAlmostEqual(cash.amount_yape, 10.0, places=2)
        self.assertAlmostEqual(cash.expected_cash, 100 + cash_collected - 15, places=2)

        # 7. Cierre de caja con diferencia: exige motivo; luego cuadra
        from odoo.exceptions import UserError
        with self.assertRaises(UserError):
            cash.with_user(U['cashier']).action_close(cash.expected_cash - 5)
        closed = cash.with_user(U['cashier']).action_close(cash.expected_cash)
        self.assertEqual(closed['difference'], 0)
        self.assertEqual(cash.state, 'closed')

        # 8. Reportes del supervisor coinciden con lo operado
        Wizard = self.env['grass.report.wizard'].with_user(U['supervisor'])
        income = Wizard.create({'report_type': 'court_income', 'period': 'today'})._dataset()
        court_row = [row for row in income['rows'] if row[0] == self.court.name][0]
        self.assertAlmostEqual(court_row[-1], res.amount_total, places=2)
        self.assertAlmostEqual(income['totals'][-1], res.amount_total + 12, places=2)   # + ventas sin cancha
        products = Wizard.create({'report_type': 'product_sales', 'period': 'today'})._dataset()
        self.assertEqual(len(products['rows']), 1)
        cash_daily = Wizard.create({'report_type': 'cash_daily', 'period': 'today'})._dataset()
        self.assertEqual(len(cash_daily['rows']), 1)
        pending = Wizard.create({'report_type': 'pending', 'period': 'today'})._dataset()
        self.assertFalse([row for row in pending['rows'] if row[0] == res.name])
        data = self.env['grass.dashboard'].with_user(U['supervisor']).get_data()
        self.assertGreater(data['kpis']['income_today'], 0)

        # 9. Bitácora: apertura y cierre quedaron registradas, visibles solo para el administrador
        events = self.env['grass.audit.log'].with_user(U['admin']).search([]).mapped('event_type')
        self.assertIn('cash_open', events)
        self.assertIn('cash_close', events)

        # 10. Con la caja cerrada, de nuevo no se puede cobrar
        sale2 = self.env['grass.sale'].with_user(U['cashier']).create({
            'payment_mode': 'now', 'method_id': self.cash.id,
            'line_ids': [(0, 0, {'product_id': self.product.id, 'quantity': 1})]})
        with self.assertRaises(Exception):
            sale2.action_confirm()
