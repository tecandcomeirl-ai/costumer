from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from .common import isolate_from_demo
from odoo.tests.common import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestGrassPayment(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        isolate_from_demo(cls.env)
        cls.env.company.grass_require_cash_session = False
        cls.court = cls.env['grass.court'].create(
            {'name': 'P1', 'price_hour': 60, 'price_half_hour': 35, 'price_extra_minute': 1})
        cls.partner = cls.env['res.partner'].create({'name': 'Cliente Pago'})
        cls.cash = cls.env.ref('grass_management.payment_method_cash')
        cls.yape = cls.env.ref('grass_management.payment_method_yape')
        cls.plin = cls.env.ref('grass_management.payment_method_plin')
        cls.operator = new_test_user(cls.env, 'grass_op5', groups='grass_management.group_grass_operator')
        cls.receptionist = new_test_user(cls.env, 'grass_rec5', groups='grass_management.group_grass_receptionist')
        cls.supervisor = new_test_user(cls.env, 'grass_sup5', groups='grass_management.group_grass_supervisor')
        cls.Payment = cls.env['grass.payment']
        cls.Wizard = cls.env['grass.payment.wizard']

    def _reservation(self, confirm=True, days=3):
        res = self.env['grass.reservation'].create({
            'partner_id': self.partner.id, 'court_id': self.court.id,
            'start_datetime': fields.Datetime.now() + timedelta(days=days), 'duration_minutes': 60})
        if confirm:
            res.action_reserve()
            res.action_confirm()
        return res

    def _pay(self, res, amount, method=None, user=None, **extra):
        wizard = self.Wizard.with_user(user or self.receptionist).create(dict(
            {'reservation_id': res.id, 'amount': amount, 'method_id': (method or self.cash).id}, **extra))
        wizard.action_confirm()
        return res.payment_ids.sorted('id')[-1]

    # --- cobros ----------------------------------------------------------
    def test_wizard_defaults(self):
        res = self._reservation()
        wizard = self.Wizard.with_user(self.receptionist).with_context(default_reservation_id=res.id).create({})
        self.assertEqual(wizard.amount, 60)
        self.assertEqual(wizard.payment_type, 'advance')
        self.assertEqual(wizard.method_id, self.cash)
        self.assertTrue(wizard.idempotency_key)

    def test_partial_then_full_payment(self):
        res = self._reservation()
        pay = self._pay(res, 20)
        self.assertTrue(pay.name.startswith('PAG-'))
        self.assertEqual(pay.state, 'posted')
        self.assertEqual(pay.user_id, self.receptionist)
        self.assertEqual(pay.payment_type, 'advance')
        self.assertEqual(pay.balance_after, 40)
        self.assertEqual((res.amount_paid, res.amount_balance, res.payment_status), (20, 40, 'partial'))
        self.assertTrue(pay.payment_date)
        self._pay(res, 40)
        self.assertEqual((res.amount_paid, res.amount_balance, res.payment_status), (60, 0, 'paid'))
        with self.assertRaises(UserError):             # ya no hay saldo
            res.with_user(self.receptionist).action_register_payment()

    def test_cannot_overpay_or_pay_nonpositive(self):
        res = self._reservation()
        with self.assertRaises(UserError):
            self._pay(res, 100)
        with self.assertRaises(UserError):
            self._pay(res, 0)
        with self.assertRaises(ValidationError):       # creación directa (RPC)
            self.Payment.with_user(self.receptionist).create(
                {'reservation_id': res.id, 'amount': 100, 'method_id': self.cash.id})
        with self.assertRaises(ValidationError):
            self.Payment.with_user(self.receptionist).create(
                {'reservation_id': res.id, 'amount': -5, 'method_id': self.cash.id})
        self.assertEqual(res.amount_paid, 0)

    def test_only_payable_reservations(self):
        quote = self._reservation(confirm=False)
        with self.assertRaises(UserError):
            quote.with_user(self.receptionist).action_register_payment()
        with self.assertRaises(ValidationError):
            self.Payment.create({'reservation_id': quote.id, 'amount': 10, 'method_id': self.cash.id})
        res = self._reservation(days=4)
        res.action_cancel()
        with self.assertRaises(ValidationError):
            self.Payment.create({'reservation_id': res.id, 'amount': 10, 'method_id': self.cash.id})

    def test_extra_time_charges(self):
        res = self._reservation()
        res.sudo().write({'state': 'in_game', 'amount_extra': 35})
        self.assertEqual(res.amount_total, 95)
        self._pay(res, 95)
        self.assertEqual(res.payment_status, 'paid')
        with self.assertRaises(ValidationError):
            self.Payment.create({'reservation_id': res.id, 'amount': 1, 'method_id': self.cash.id})

    # --- duplicados --------------------------------------------------------
    def test_idempotent_registration(self):
        res = self._reservation()
        vals = {'amount': 20, 'method_id': self.cash.id, 'idempotency_key': 'clave-1'}
        first = res.with_user(self.receptionist)._register_payment(dict(vals))
        again = res.with_user(self.receptionist)._register_payment(dict(vals))
        self.assertEqual(first, again)
        self.assertEqual(res.payment_count, 1)
        self.assertEqual(res.amount_paid, 20)

    def test_reference_rules(self):
        res = self._reservation()
        with self.assertRaises(ValidationError):       # Yape exige n.º de operación
            self._pay(res, 10, method=self.yape)
        self._pay(res, 10, method=self.yape, reference=' op123 ')
        self.assertEqual(res.payment_ids.reference, 'OP123')
        with self.assertRaises(ValidationError):       # misma operación, mismo método
            self._pay(res, 10, method=self.yape, reference='OP123')
        self._pay(res, 10, method=self.plin, reference='OP123')      # otro método: permitido
        yape_payment = res.payment_ids.filtered(lambda p: p.method_id == self.yape)
        yape_payment.with_user(self.supervisor).action_cancel_payment('Operación rechazada')
        self._pay(res, 10, method=self.yape, reference='OP123')      # al anular, se libera

    # --- inmutabilidad y permisos ----------------------------------------------
    def test_forged_fields_are_ignored(self):
        res = self._reservation()
        pay = self.Payment.with_user(self.receptionist).create({
            'reservation_id': res.id, 'amount': 10, 'method_id': self.cash.id,
            'state': 'cancelled', 'user_id': self.supervisor.id,
            'date': fields.Datetime.now() - timedelta(days=30), 'balance_after': 999})
        self.assertEqual(pay.state, 'posted')
        self.assertEqual(pay.user_id, self.receptionist)
        self.assertLess(abs((fields.Datetime.now() - pay.date).total_seconds()), 60)
        self.assertEqual(pay.balance_after, 50)

    def test_payments_are_immutable(self):
        res = self._reservation()
        pay = self._pay(res, 10)
        with self.assertRaises(AccessError):
            pay.with_user(self.receptionist).write({'amount': 1})
        with self.assertRaises(AccessError):
            pay.with_user(self.supervisor).write({'amount': 1})
        with self.assertRaises(UserError):
            pay.with_user(self.receptionist).unlink()
        with self.assertRaises(UserError):
            pay.unlink()

    def test_operator_cannot_collect(self):
        res = self._reservation()
        with self.assertRaises(AccessError):
            self.Payment.with_user(self.operator).create(
                {'reservation_id': res.id, 'amount': 10, 'method_id': self.cash.id})
        with self.assertRaises(AccessError):
            res.with_user(self.operator)._register_payment({'amount': 10, 'method_id': self.cash.id})

    def test_cancel_payment(self):
        res = self._reservation()
        pay = self._pay(res, 30)
        with self.assertRaises(AccessError):
            pay.with_user(self.receptionist).action_cancel_payment('x')
        with self.assertRaises(UserError):
            pay.with_user(self.supervisor).action_cancel_payment('  ')
        wizard = self.env['grass.payment.cancel.wizard'].with_user(self.supervisor).create(
            {'payment_id': pay.id, 'reason': 'Importe equivocado'})
        wizard.action_confirm()
        self.assertEqual(pay.state, 'cancelled')
        self.assertEqual(pay.cancelled_by, self.supervisor)
        self.assertEqual((res.amount_paid, res.payment_status), (0, 'unpaid'))
        with self.assertRaises(UserError):
            pay.with_user(self.supervisor).action_cancel_payment('otra vez')

    def test_reservation_total_cannot_drop_below_paid(self):
        res = self._reservation()
        self._pay(res, 60)
        with self.assertRaises(ValidationError):
            res.with_user(self.supervisor).write({'duration_minutes': 30})

    # --- comprobante -------------------------------------------------------------
    def test_receipt_report(self):
        res = self._reservation()
        pay = self._pay(res, 25)
        html, _fmt = self.env['ir.actions.report']._render_qweb_html(
            'grass_management.report_payment_document', pay.ids)
        content = html.decode()
        self.assertIn(pay.name, content)
        self.assertIn('COMPROBANTE INTERNO DE PAGO', content)
        self.assertIn(self.partner.name, content)
        action = pay.with_context(discard_logo_check=True).action_print()
        self.assertEqual(action['type'], 'ir.actions.report')
