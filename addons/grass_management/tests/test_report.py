import base64
from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError
from .common import isolate_from_demo
from odoo.tests.common import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestGrassReport(TransactionCase):
    """Escenario del día (todo filtrado por el cliente de prueba para no mezclarse con datos demo):

    R1  RP1  60 min  finalizada  total 95 (60 + 35 de tiempo agregado)  cobrado 60 (40 efectivo + 20 Yape)
    R2  RP2  90 min  reservada   total 75                               cobrado 0
    Venta de 2 x S/ 10 pagada en efectivo · ingreso de caja 10 · egreso de caja 5
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        isolate_from_demo(cls.env)
        cls.company = cls.env.company
        cls.company.write({'grass_timezone': 'America/Lima', 'grass_require_cash_session': False,
                           'grass_tax_rate': 0.0, 'grass_prices_include_tax': True,
                           'grass_allow_negative_stock': False, 'grass_cashier_max_discount': 0.0})
        cls.supervisor = new_test_user(cls.env, 'grass_sup8', groups='grass_management.group_grass_supervisor')
        cls.cashier = new_test_user(cls.env, 'grass_cash8', groups='grass_management.group_grass_cashier')
        cls.cash = cls.env.ref('grass_management.payment_method_cash')
        cls.yape = cls.env.ref('grass_management.payment_method_yape')
        cls.partner = cls.env['res.partner'].create({'name': 'Cliente Reportes'})
        cls.c1 = cls.env['grass.court'].create({'name': 'RP1', 'price_hour': 60})
        cls.c2 = cls.env['grass.court'].create({'name': 'RP2', 'price_hour': 50})
        cls.session = cls.env['grass.cash.session'].create({'opening_balance': 100})
        now = fields.Datetime.now().replace(second=0, microsecond=0)

        def booking(court, minutes):
            res = cls.env['grass.reservation'].create({
                'partner_id': cls.partner.id, 'court_id': court.id,
                'start_datetime': now, 'duration_minutes': minutes})
            res.action_reserve()
            res.action_confirm()
            return res

        cls.r1, cls.r2 = booking(cls.c1, 60), booking(cls.c2, 90)
        cls.r1.write({'state': 'finished', 'amount_extra': 35})
        cls.env['grass.session'].create({
            'reservation_id': cls.r1.id, 'started_at': now, 'finished_at': now + timedelta(hours=1),
            'state': 'finished', 'contracted_minutes': 60, 'extra_minutes': 30, 'amount_added': 35,
            'played_seconds': 3600})
        Payment = cls.env['grass.payment']
        Payment.create({'reservation_id': cls.r1.id, 'amount': 40, 'method_id': cls.cash.id})
        Payment.create({'reservation_id': cls.r1.id, 'amount': 20, 'method_id': cls.yape.id, 'reference': 'RPT-1'})

        location = cls.env['stock.warehouse'].search([('company_id', '=', cls.company.id)], limit=1).lot_stock_id
        cls.product = cls.env['product.product'].create({
            'name': 'Rep Cola', 'type': 'consu', 'is_storable': True, 'list_price': 10.0,
            'standard_price': 4.0, 'grass_sellable': True, 'grass_min_stock': 5})
        cls.env['stock.quant'].with_context(inventory_mode=True).create({
            'product_id': cls.product.id, 'location_id': location.id,
            'inventory_quantity': 20}).action_apply_inventory()
        sale = cls.env['grass.sale'].with_user(cls.supervisor).create({
            'partner_id': cls.partner.id, 'payment_mode': 'now', 'method_id': cls.cash.id,
            'line_ids': [(0, 0, {'product_id': cls.product.id, 'quantity': 2})]})
        sale.action_confirm()
        Move = cls.env['grass.cash.move']
        Move.create({'move_type': 'income', 'category': 'other_income', 'concept': 'Alquiler de balón', 'amount': 10})
        Move.create({'move_type': 'expense', 'category': 'purchase', 'concept': 'Hielo', 'amount': 5})
        cls.Wizard = cls.env['grass.report.wizard']

    def _wiz(self, report_type, **kwargs):
        vals = {'report_type': report_type, 'period': 'today', 'partner_id': self.partner.id}
        vals.update(kwargs)
        return self.Wizard.with_user(self.supervisor).create(vals)

    def _ds(self, report_type, **kwargs):
        return self._wiz(report_type, **kwargs)._dataset()

    # --- los 10 reportes ---------------------------------------------------------------
    def test_01_reservations(self):
        ds = self._ds('reservations')
        self.assertEqual(ds['count'], 2)
        totals = ds['totals']
        self.assertEqual((totals[9], totals[10], totals[11]), (170, 60, 110))
        self.assertEqual(self._ds('reservations', court_id=self.c1.id)['count'], 1)
        self.assertEqual(len(ds['display'][0]), len(ds['columns']))

    def test_02_hours(self):
        ds = self._ds('hours')
        self.assertEqual(ds['rows'], [['RP1', 1, 1.0, 1.0, 60]])

    def test_03_extra_time(self):
        ds = self._ds('extra_time')
        self.assertEqual(len(ds['rows']), 1)
        row = ds['rows'][0]
        self.assertEqual((row[4], row[5], row[8]), (60, 30, 35))

    def test_04_court_income(self):
        ds = self._ds('court_income')
        rows = {row[0]: row for row in ds['rows']}
        self.assertEqual(rows['RP1'][1:4] + [rows['RP1'][8]], [2, 40, 20, 60])
        no_court = rows['Ventas de productos (sin cancha)']
        self.assertEqual((no_court[2], no_court[8]), (20, 20))
        self.assertEqual(ds['totals'][8], 80)

    def test_05_product_sales(self):
        ds = self._ds('product_sales')
        self.assertEqual(len(ds['rows']), 1)
        self.assertEqual((ds['rows'][0][4], ds['rows'][0][5], ds['rows'][0][8]), ('Rep Cola', 2.0, 20))
        self.assertEqual(self._ds('product_sales', court_id=self.c1.id)['count'], 0)

    def test_06_top_products(self):
        ds = self._ds('top_products', top_n=5)
        self.assertEqual(len(ds['rows']), 1)
        rank, name, _categ, qty, amount, pct = ds['rows'][0]
        self.assertEqual((rank, name, qty, amount, pct), (1, 'Rep Cola', 2.0, 20, 100.0))

    def test_07_inventory(self):
        self.env.invalidate_all()
        ds = self._ds('inventory')
        row = next(r for r in ds['rows'] if r[0] == 'Rep Cola')
        self.assertEqual((row[2], row[3], row[5], row[6], row[7]), (18.0, 5.0, 4.0, 72.0, 10.0))
        self.assertEqual(row[4], 'Normal')

    def test_08_cash_daily(self):
        ds = self._ds('cash_daily')
        row = next(r for r in ds['rows'] if r[0] == self.session.name)
        self.assertEqual(row[2], 'Abierta')
        self.assertEqual((row[4], row[5], row[6], row[11], row[12], row[13]), (100, 60, 20, 10, 5, 165))
        self.assertIsNone(row[14])

    def test_09_pending(self):
        ds = self._ds('pending')
        self.assertEqual(ds['count'], 2)
        self.assertEqual(ds['totals'][8], 110)
        self.assertEqual(self._ds('pending', court_id=self.c2.id)['totals'][8], 75)

    def test_10_income_expense(self):
        ds = self._ds('income_expense')
        self.assertEqual(len(ds['rows']), 1)
        _day, rentals, sales, income, expense, net = ds['rows'][0]
        self.assertEqual((rentals, sales, income, expense, net), (60, 20, 10, 5, 85))

    # --- filtros -----------------------------------------------------------------------
    def test_period_and_date_validation(self):
        today = self._wiz('reservations')._local_today()
        yesterday = self._wiz('reservations', period='yesterday')
        self.assertEqual((yesterday.date_from, yesterday.date_to), (today - timedelta(days=1),) * 2)
        month = self._wiz('reservations', period='month')
        self.assertEqual((month.date_from, month.date_to), (today.replace(day=1), today))
        last = self._wiz('reservations', period='last_month')
        self.assertEqual(last.date_to, today.replace(day=1) - timedelta(days=1))
        with self.assertRaises(UserError):
            self._wiz('reservations', period='custom', date_from=today,
                      date_to=today - timedelta(days=1))._dataset()
        with self.assertRaises(UserError):
            self._wiz('reservations', period='custom', date_from=today - timedelta(days=400),
                      date_to=today)._dataset()

    def test_user_filter(self):
        self.assertEqual(self._ds('reservations', user_id=self.supervisor.id)['count'], 0)
        self.assertEqual(self._ds('reservations', user_id=self.env.user.id)['count'], 2)

    # --- salidas -----------------------------------------------------------------------
    def test_preview_html(self):
        wizard = self._wiz('reservations')
        self.assertIn('<table', wizard.preview)
        self.assertIn('Reporte de reservas', wizard.preview)
        today = wizard._local_today()
        bad = self._wiz('reservations', period='custom', date_from=today, date_to=today - timedelta(days=1))
        self.assertIn('alert-warning', bad.preview)

    def test_pdf_report_renders(self):
        wizard = self._wiz('reservations')
        html, _fmt = self.env['ir.actions.report']._render_qweb_html(
            'grass_management.report_generic_document', wizard.ids)
        content = html.decode()
        self.assertIn('Reporte de reservas', content)
        self.assertIn(self.r1.name, content)
        self.assertEqual(wizard.action_print_pdf()['type'], 'ir.actions.report')

    def test_xlsx_export(self):
        wizard = self._wiz('court_income')
        action = wizard.action_export_xlsx()
        self.assertEqual(action['type'], 'ir.actions.act_url')
        attachment = self.env['ir.attachment'].search(
            [('res_model', '=', 'grass.report.wizard'), ('res_id', '=', wizard.id)])
        self.assertEqual(len(attachment), 1)
        self.assertTrue(attachment.name.endswith('.xlsx'))
        self.assertEqual(base64.b64decode(attachment.datas)[:2], b'PK')

    # --- dashboard ---------------------------------------------------------------------
    def test_dashboard(self):
        data = self.env['grass.dashboard'].with_user(self.supervisor).get_data(14)
        kpis = data['kpis']
        self.assertGreaterEqual(kpis['courts_total'], 2)
        self.assertGreaterEqual(kpis['reservations_today'], 2)
        self.assertGreaterEqual(kpis['income_today'], 80)
        self.assertGreaterEqual(kpis['sales_today'], 20)
        self.assertGreaterEqual(kpis['pending_amount'], 110)
        self.assertGreaterEqual(kpis['collected_period'], 80)
        self.assertEqual(len(data['income_by_day']), 14)
        today = data['income_by_day'][-1]
        self.assertGreaterEqual(today['rentals'], 60)
        self.assertGreaterEqual(today['products'], 20)
        self.assertGreaterEqual(data['rental_vs_products']['rentals'], 95)
        self.assertGreaterEqual(data['rental_vs_products']['products'], 20)
        courts = {item['label']: item['value'] for item in data['reservations_by_court']}
        self.assertEqual((courts['RP1'], courts['RP2']), (1, 1))
        self.assertEqual({i['label']: i['value'] for i in data['top_products']}['Rep Cola'], 2)
        methods = {i['label']: i['value'] for i in data['payment_methods']}
        self.assertGreaterEqual(methods['Efectivo'], 60)
        self.assertGreaterEqual(methods['Yape'], 20)
        self.assertEqual(self.env['grass.dashboard'].with_user(self.supervisor).get_data(99)['days'], 14)

    def test_dashboard_permission(self):
        with self.assertRaises(AccessError):
            self.env['grass.dashboard'].with_user(self.cashier).get_data()
