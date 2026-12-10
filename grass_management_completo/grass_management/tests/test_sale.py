from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from .common import isolate_from_demo
from odoo.tests.common import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestGrassSale(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        isolate_from_demo(cls.env)
        cls.company = cls.env.company
        cls.env.company.grass_require_cash_session = False
        cls.company.write({'grass_tax_rate': 0.0, 'grass_allow_negative_stock': False,
                           'grass_cashier_max_discount': 0.0})
        cls.warehouse = cls.env['stock.warehouse'].search([('company_id', '=', cls.company.id)], limit=1)
        cls.location = cls.warehouse.lot_stock_id
        cls.categ = cls.env['product.category'].create({'name': 'Test Grass'})
        vals = {'type': 'consu', 'is_storable': True, 'categ_id': cls.categ.id, 'grass_sellable': True}
        cls.cola = cls.env['product.product'].create(dict(vals, name='Cola T', list_price=10.0, grass_min_stock=5))
        cls.chips = cls.env['product.product'].create(dict(vals, name='Chips T', list_price=4.0, grass_min_stock=3))
        cls.hidden = cls.env['product.product'].create(dict(vals, name='No vender T', list_price=1.0, grass_sellable=False))
        cls._set_stock(cls.cola, 20)
        cls._set_stock(cls.chips, 3)
        cls.cash = cls.env.ref('grass_management.payment_method_cash')
        cls.yape = cls.env.ref('grass_management.payment_method_yape')
        cls.cashier = new_test_user(cls.env, 'grass_cash6', groups='grass_management.group_grass_cashier')
        cls.receptionist = new_test_user(cls.env, 'grass_rec6', groups='grass_management.group_grass_receptionist')
        cls.supervisor = new_test_user(cls.env, 'grass_sup6', groups='grass_management.group_grass_supervisor')
        cls.partner = cls.env['res.partner'].create({'name': 'Cliente Venta'})
        cls.Sale = cls.env['grass.sale']

    @classmethod
    def _set_stock(cls, product, qty):
        cls.env['stock.quant'].with_context(inventory_mode=True).create({
            'product_id': product.id, 'location_id': cls.location.id,
            'inventory_quantity': qty}).action_apply_inventory()

    def _stock(self, product):
        self.env.invalidate_all()
        return product.with_context(location=self.location.id).qty_available

    def _sale(self, lines=None, user=None, **extra):
        lines = lines if lines is not None else [(self.cola, 2)]
        vals = {'payment_mode': 'now', 'method_id': self.cash.id,
                'line_ids': [(0, 0, {'product_id': p.id, 'quantity': q}) for p, q in lines]}
        vals.update(extra)
        return self.Sale.with_user(user or self.cashier).create(vals)

    def _reservation(self, state='confirmed'):
        res = self.env['grass.reservation'].create({
            'partner_id': self.partner.id, 'court_id': self.env['grass.court'].create(
                {'name': 'V1', 'price_hour': 60}).id,
            'start_datetime': fields.Datetime.now() + timedelta(days=3), 'duration_minutes': 60})
        if state != 'quote':
            res.action_reserve()
            res.action_confirm()
        return res

    # --- confirmación, inventario y cobro ---------------------------------------
    def test_sale_now_discounts_stock_and_registers_payment(self):
        sale = self._sale(partner_id=self.partner.id)
        self.assertEqual(sale.amount_total, 20)
        self.assertTrue(sale.name.startswith('VEN-'))
        sale.action_confirm()
        self.assertEqual(sale.state, 'confirmed')
        self.assertEqual(self._stock(self.cola), 18)
        self.assertEqual(sale.sudo().picking_id.state, 'done')
        payment = sale.payment_ids
        self.assertEqual((payment.amount, payment.payment_type, payment.state), (20, 'sale', 'posted'))
        self.assertFalse(payment.reservation_id)
        self.assertEqual(payment.partner_id, self.partner)
        self.assertEqual((sale.amount_paid, sale.amount_balance), (20, 0))

    def test_insufficient_stock_blocks_and_rolls_back(self):
        sale = self._sale(lines=[(self.chips, 5)])
        with self.assertRaises(UserError):
            sale.action_confirm()
        sale.invalidate_recordset()
        self.assertEqual(sale.state, 'draft')
        self.assertEqual(self._stock(self.chips), 3)
        self.assertFalse(sale.payment_ids)

    def test_negative_stock_when_allowed(self):
        self.company.grass_allow_negative_stock = True
        sale = self._sale(lines=[(self.chips, 5)])
        sale.action_confirm()
        self.assertEqual(self._stock(self.chips), -2)

    def test_only_sellable_products_and_cashier_group(self):
        sale = self._sale(lines=[(self.hidden, 1)])
        with self.assertRaises(UserError):
            sale.action_confirm()
        with self.assertRaises(AccessError):
            self._sale(user=self.receptionist).action_confirm()

    def test_empty_sale_and_missing_method(self):
        with self.assertRaises(UserError):
            self._sale(lines=[]).action_confirm()
        with self.assertRaises(UserError):
            self._sale(method_id=False).action_confirm()

    def test_reference_required_by_method(self):
        sale = self._sale(method_id=self.yape.id)
        with self.assertRaises(ValidationError):
            sale.action_confirm()
        sale.invalidate_recordset()
        self.assertEqual(sale.state, 'draft')
        self.assertEqual(self._stock(self.cola), 20)

    # --- precios, descuentos e impuestos -------------------------------------------
    def test_discount_and_price_permissions(self):
        sale = self._sale()
        sale.line_ids.discount = 10
        with self.assertRaises(AccessError):
            sale.action_confirm()
        self.company.grass_cashier_max_discount = 10
        sale.action_confirm()                          # ahora está dentro del límite del cajero
        self.assertEqual(sale.amount_total, 18)
        tampered = self._sale()
        tampered.line_ids.price_unit = 1
        with self.assertRaises(AccessError):
            tampered.action_confirm()
        tampered.with_user(self.supervisor).action_confirm()    # el supervisor sí puede
        self.assertEqual(tampered.amount_total, 2)

    def test_taxes(self):
        self.company.write({'grass_tax_rate': 18.0, 'grass_prices_include_tax': True})
        sale = self._sale(lines=[(self.cola, 1)])
        self.assertEqual(sale.amount_total, 10)
        self.assertAlmostEqual(sale.amount_tax, 1.53, places=2)
        self.company.grass_prices_include_tax = False
        sale2 = self._sale(lines=[(self.cola, 1)])
        self.assertAlmostEqual(sale2.amount_total, 11.8, places=2)

    # --- cargo a la reserva -----------------------------------------------------------
    def test_charge_to_reservation_has_no_payment_and_adds_to_balance(self):
        res = self._reservation()
        before = res.amount_total
        sale = self._sale(payment_mode='reservation', reservation_id=res.id, method_id=False)
        self.assertEqual(sale.partner_id, self.partner)         # hereda el cliente de la reserva
        sale.action_confirm()
        self.assertFalse(sale.payment_ids)
        self.assertEqual(res.amount_products, 20)
        self.assertEqual(res.amount_total, before + 20)
        self.assertEqual(res.amount_balance, before + 20)
        self.assertEqual(self._stock(self.cola), 18)

    def test_reservation_mode_validations(self):
        with self.assertRaises(ValidationError):
            self._sale(payment_mode='reservation', method_id=False)
        quote = self._reservation(state='quote')
        sale = self._sale(payment_mode='reservation', reservation_id=quote.id, method_id=False)
        with self.assertRaises(UserError):
            sale.action_confirm()

    # --- anulación ------------------------------------------------------------------
    def test_cancel_sale_restores_stock_and_cancels_payment(self):
        sale = self._sale()
        sale.action_confirm()
        with self.assertRaises(AccessError):
            sale.with_user(self.cashier).action_cancel_sale('x')
        with self.assertRaises(UserError):
            sale.with_user(self.supervisor).action_cancel_sale(' ')
        wizard = self.env['grass.sale.cancel.wizard'].with_user(self.supervisor).create(
            {'sale_id': sale.id, 'reason': 'Cliente devolvió'})
        wizard.action_confirm()
        self.assertEqual(sale.state, 'cancelled')
        self.assertEqual(sale.payment_ids.state, 'cancelled')
        self.assertEqual(sale.return_picking_id.state, 'done')
        self.assertEqual(self._stock(self.cola), 20)
        with self.assertRaises(UserError):
            sale.with_user(self.supervisor).action_cancel_sale('otra vez')

    def test_cancel_charged_sale_updates_reservation(self):
        res = self._reservation()
        base = res.amount_total
        sale = self._sale(payment_mode='reservation', reservation_id=res.id, method_id=False)
        sale.action_confirm()
        sale.with_user(self.supervisor).action_cancel_sale('Error')
        self.assertEqual(res.amount_products, 0)
        self.assertEqual(res.amount_total, base)

    def test_cannot_cancel_if_reservation_already_paid_it(self):
        res = self._reservation()
        sale = self._sale(payment_mode='reservation', reservation_id=res.id, method_id=False)
        sale.action_confirm()
        self.env['grass.payment'].create({
            'reservation_id': res.id, 'amount': res.amount_total, 'method_id': self.cash.id})
        with self.assertRaises(UserError):
            sale.with_user(self.supervisor).action_cancel_sale('Tarde')

    # --- inmutabilidad ------------------------------------------------------------------
    def test_confirmed_sale_is_immutable(self):
        sale = self._sale()
        sale.action_confirm()
        with self.assertRaises(UserError):
            sale.with_user(self.cashier).write({'note': 'x'})
        with self.assertRaises(UserError):
            sale.line_ids.with_user(self.cashier).write({'quantity': 99})
        with self.assertRaises(UserError):
            sale.with_user(self.cashier).unlink()
        with self.assertRaises(AccessError):
            self._sale().with_user(self.cashier).write({'state': 'confirmed'})

    # --- punto de venta ----------------------------------------------------------------
    def test_pos_data(self):
        data = self.Sale.with_user(self.cashier).get_pos_data()
        by_name = {p['name']: p for p in data['products']}
        self.assertEqual(by_name['Cola T']['qty'], 20)
        self.assertEqual(by_name['Cola T']['status'], 'ok')
        self.assertEqual(by_name['Chips T']['status'], 'low')      # 3 <= mínimo 3
        self.assertNotIn('No vender T', by_name)
        self.assertIn(self.categ.id, [c['id'] for c in data['categories']])
        self.assertEqual(data['max_discount'], 0.0)
        self.assertEqual(self.Sale.with_user(self.supervisor).get_pos_data()['max_discount'], 100.0)
        self._set_stock(self.cola, 0)                              # ajuste de inventario a cero
        data = self.Sale.with_user(self.cashier).get_pos_data()
        self.assertEqual({p['name']: p for p in data['products']}['Cola T']['status'], 'out')
        with self.assertRaises(AccessError):
            self.Sale.with_user(self.receptionist).get_pos_data()

    def test_pos_checkout_is_idempotent_and_uses_server_prices(self):
        payload = {'lines': [{'product_id': self.cola.id, 'qty': 2}], 'payment_mode': 'now',
                   'method_id': self.cash.id, 'idempotency_key': 'pos-1', 'discount': 0}
        first = self.Sale.with_user(self.cashier).pos_checkout(dict(payload))
        again = self.Sale.with_user(self.cashier).pos_checkout(dict(payload))
        self.assertEqual(first['sale_id'], again['sale_id'])
        self.assertEqual(first['amount_total'], 20)
        self.assertEqual(self._stock(self.cola), 18)               # se descontó una sola vez
        self.assertEqual(self.env['grass.payment'].search_count([('sale_id', '=', first['sale_id'])]), 1)

    def test_pos_checkout_validations(self):
        with self.assertRaises(UserError):
            self.Sale.with_user(self.cashier).pos_checkout({'lines': []})
        with self.assertRaises(UserError):
            self.Sale.with_user(self.cashier).pos_checkout(
                {'lines': [{'product_id': self.cola.id, 'qty': -1}], 'method_id': self.cash.id})
        with self.assertRaises(AccessError):                       # descuento sin permiso
            self.Sale.with_user(self.cashier).pos_checkout({
                'lines': [{'product_id': self.cola.id, 'qty': 1}], 'method_id': self.cash.id, 'discount': 50})

    def test_sale_receipt_report(self):
        sale = self._sale()
        sale.action_confirm()
        html, _fmt = self.env['ir.actions.report']._render_qweb_html(
            'grass_management.report_sale_document', sale.ids)
        content = html.decode()
        self.assertIn(sale.name, content)
        self.assertIn('Cola T', content)
        self.assertEqual(sale.action_print()['type'], 'ir.actions.report')
        payment_html, _fmt = self.env['ir.actions.report']._render_qweb_html(
            'grass_management.report_payment_document', sale.payment_ids.ids)
        self.assertIn(sale.name, payment_html.decode())

    def test_payment_source_constraint(self):
        res = self._reservation()
        sale = self._sale()
        sale.action_confirm()
        with self.assertRaises(Exception):                          # ni ambas ni ninguna fuente
            with self.cr.savepoint():
                self.env['grass.payment'].create({
                    'reservation_id': res.id, 'sale_id': sale.id, 'amount': 1, 'method_id': self.cash.id})
