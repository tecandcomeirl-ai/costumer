from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from .common import isolate_from_demo
from odoo.tests.common import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestGrassCash(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        isolate_from_demo(cls.env)
        cls.company = cls.env.company
        cls.company.grass_require_cash_session = True
        cls.court = cls.env['grass.court'].create({'name': 'K1', 'price_hour': 60})
        cls.partner = cls.env['res.partner'].create({'name': 'Cliente Caja'})
        cls.cash = cls.env.ref('grass_management.payment_method_cash')
        cls.yape = cls.env.ref('grass_management.payment_method_yape')
        cls.operator = new_test_user(cls.env, 'grass_op7', groups='grass_management.group_grass_operator')
        cls.receptionist = new_test_user(cls.env, 'grass_rec7', groups='grass_management.group_grass_receptionist')
        cls.cashier = new_test_user(cls.env, 'grass_cash7', groups='grass_management.group_grass_cashier')
        cls.supervisor = new_test_user(cls.env, 'grass_sup7', groups='grass_management.group_grass_supervisor')
        cls.Session = cls.env['grass.cash.session']
        cls.Move = cls.env['grass.cash.move']

    # --- utilidades -------------------------------------------------------
    def _open(self, opening=100.0, user=None):
        return self.Session.with_user(user or self.cashier).create({'opening_balance': opening})

    def _reservation(self, days=3):
        res = self.env['grass.reservation'].create({
            'partner_id': self.partner.id, 'court_id': self.court.id,
            'start_datetime': fields.Datetime.now() + timedelta(days=days), 'duration_minutes': 60})
        res.action_reserve()
        res.action_confirm()
        return res

    def _pay(self, res, amount, method=None, **extra):
        vals = {'amount': amount, 'method_id': (method or self.cash).id}
        vals.update(extra)
        return res.with_user(self.receptionist)._register_payment(vals)

    def _move(self, move_type, amount, concept='Prueba', user=None, **extra):
        category = 'other_income' if move_type == 'income' else 'purchase'
        vals = {'move_type': move_type, 'category': category, 'concept': concept, 'amount': amount}
        vals.update(extra)
        return self.Move.with_user(user or self.cashier).create(vals)

    # --- apertura -----------------------------------------------------------
    def test_open_session_rules(self):
        session = self.Session.with_user(self.cashier).create({
            'opening_balance': 100, 'state': 'closed', 'user_id': self.supervisor.id, 'counted_cash': 999})
        self.assertEqual(session.state, 'open')                 # los campos del sistema se ignoran
        self.assertEqual(session.user_id, self.cashier)
        self.assertEqual(session.counted_cash, 0)
        self.assertTrue(session.name.startswith('CAJ-'))
        with self.assertRaises(UserError):                       # solo una caja abierta
            self._open()
        with self.assertRaises(AccessError):
            self._open(user=self.receptionist)

    def test_negative_opening_rejected(self):
        with self.assertRaises(UserError):
            self._open(opening=-5)

    # --- cobros ligados a la caja ----------------------------------------------
    def test_payments_require_open_cash(self):
        res = self._reservation()
        with self.assertRaises(ValidationError):
            self._pay(res, 10)
        session = self._open()
        payment = self._pay(res, 10)
        self.assertEqual(payment.cash_session_id, session)
        self.company.grass_require_cash_session = False
        session.with_user(self.cashier).action_close(110)
        self.assertTrue(self._pay(res, 10, idempotency_key='k-open-off'))   # sin exigencia, permitido

    def test_forged_cash_session_ignored(self):
        res = self._reservation()
        first = self._open()
        first.with_user(self.cashier).action_close(100)
        second = self._open()
        payment = self.env['grass.payment'].with_user(self.receptionist).create({
            'reservation_id': res.id, 'amount': 5, 'method_id': self.cash.id, 'cash_session_id': first.id})
        self.assertEqual(payment.cash_session_id, second)

    # --- totales ----------------------------------------------------------------
    def test_totals_by_method_and_expected_cash(self):
        session = self._open(100)
        res = self._reservation()
        self._pay(res, 40)
        self._pay(res, 20, method=self.yape, reference='OP1')
        self._move('income', 10, 'Alquiler de balón')
        self._move('expense', 15, 'Compra de hielo')
        self.assertEqual((session.amount_cash, session.amount_yape), (40, 20))
        self.assertEqual((session.amount_plin, session.amount_transfer, session.amount_card, session.amount_other),
                         (0, 0, 0, 0))
        self.assertEqual((session.amount_collected, session.amount_rentals, session.amount_sales), (60, 60, 0))
        self.assertEqual((session.amount_income, session.amount_expense), (10, 15))
        self.assertEqual(session.expected_cash, 135)             # 100 + 40 + 10 - 15 (Yape no es efectivo)

    # --- movimientos --------------------------------------------------------------
    def test_move_validations(self):
        self._open(100)
        with self.assertRaises(ValidationError):
            self._move('income', 0)
        with self.assertRaises(ValidationError):                 # categoría de egreso en un ingreso
            self.Move.with_user(self.cashier).create(
                {'move_type': 'income', 'category': 'purchase', 'concept': 'x', 'amount': 5})
        with self.assertRaises(ValidationError):                 # más que el efectivo disponible
            self._move('expense', 150)
        for user in (self.operator, self.receptionist):
            with self.assertRaises(AccessError):
                self._move('income', 5, user=user)

    def test_move_requires_open_cash_and_is_immutable(self):
        with self.assertRaises(UserError):
            self._move('income', 5)
        self._open(100)
        move = self._move('income', 5, state='cancelled', user_id=self.supervisor.id)
        self.assertEqual(move.state, 'posted')
        self.assertEqual(move.user_id, self.cashier)
        self.assertTrue(move.name.startswith('MC-'))
        with self.assertRaises(AccessError):
            move.with_user(self.cashier).write({'amount': 1})
        with self.assertRaises(UserError):
            move.unlink()

    def test_cancel_move(self):
        session = self._open(0)
        income = self._move('income', 10)
        expense = self._move('expense', 4)
        with self.assertRaises(AccessError):
            expense.with_user(self.cashier).action_cancel_move('x')
        with self.assertRaises(UserError):
            expense.with_user(self.supervisor).action_cancel_move(' ')
        self.assertEqual(session.expected_cash, 6)
        wizard = self.env['grass.cash.move.cancel.wizard'].with_user(self.supervisor).create(
            {'move_id': expense.id, 'reason': 'Error de digitación'})
        wizard.action_confirm()
        self.assertEqual(expense.state, 'cancelled')
        self.assertEqual(session.expected_cash, 10)
        self._move('expense', 10)
        with self.assertRaises(UserError):                       # dejaría el efectivo en negativo
            income.with_user(self.supervisor).action_cancel_move('Tarde')

    # --- cierre y arqueo --------------------------------------------------------------
    def _scenario(self):
        session = self._open(100)
        res = self._reservation()
        self._pay(res, 40)
        self._move('income', 10)
        self._move('expense', 15)
        return session, res                                       # esperado = 135

    def test_close_with_denomination_count(self):
        session, _res = self._scenario()
        wizard = self.env['grass.cash.close.wizard'].with_user(self.cashier).with_context(
            default_session_id=session.id).create({})
        self.assertEqual(len(wizard.line_ids), 11)
        self.assertEqual(wizard.expected_cash, 135)
        for line in wizard.line_ids:
            if line.value in (100.0, 20.0, 10.0, 5.0):
                line.quantity = 1
        self.assertEqual(wizard.counted_cash, 135)
        self.assertEqual(wizard.difference, 0)
        wizard.action_confirm()
        self.assertEqual((session.state, session.counted_cash, session.difference), ('closed', 135, 0))
        self.assertEqual(session.closed_by, self.cashier)
        self.assertEqual(sorted(session.count_line_ids.mapped('value')), [5.0, 10.0, 20.0, 100.0])

    def test_close_with_difference_needs_reason(self):
        session, _res = self._scenario()
        closing = session.with_user(self.cashier)
        with self.assertRaises(UserError):
            closing.action_close(130)                            # falta el motivo
        with self.assertRaises(UserError):
            closing.action_close(-1)
        with self.assertRaises(UserError):                       # el total no coincide con el desglose
            closing.action_close(135, lines=[(50.0, 1)])
        with self.assertRaises(AccessError):
            session.with_user(self.receptionist).action_close(135)
        result = closing.action_close(130, notes='Faltaron 5 soles de vuelto')
        self.assertEqual(result['difference'], -5)
        self.assertEqual(session.difference, -5)
        with self.assertRaises(UserError):
            closing.action_close(130, notes='otra vez')

    def test_closed_session_is_frozen(self):
        session, res = self._scenario()
        session.with_user(self.cashier).action_close(135)
        with self.assertRaises(UserError):
            session.with_user(self.cashier).write({'notes': 'tarde'})
        with self.assertRaises(UserError):                       # ya no admite movimientos
            self.Move.with_user(self.cashier).create({
                'session_id': session.id, 'move_type': 'income', 'category': 'other_income',
                'concept': 'x', 'amount': 5})
        with self.assertRaises(ValidationError):                 # ni cobros: no hay caja abierta
            self._pay(res, 5)
        with self.assertRaises(UserError):
            session.unlink()

    def test_cancel_payment_only_while_cash_is_open(self):
        session = self._open(0)
        res = self._reservation()
        first = self._pay(res, 30)
        self.assertEqual(session.expected_cash, 30)
        first.with_user(self.supervisor).action_cancel_payment('Error')
        self.assertEqual((session.expected_cash, session.amount_collected), (0, 0))
        second = self._pay(res, 20)
        session.with_user(self.cashier).action_close(20)
        with self.assertRaises(UserError):
            second.with_user(self.supervisor).action_cancel_payment('Tarde')

    def test_next_opening_suggests_last_count(self):
        session, _res = self._scenario()
        session.with_user(self.cashier).action_close(130, notes='Diferencia')
        suggested = self.Session.with_user(self.cashier).default_get(['opening_balance'])['opening_balance']
        self.assertEqual(suggested, 130)

    # --- estado, reporte y panel ------------------------------------------------------------
    def test_cash_status_and_panel(self):
        status = self.Session.with_user(self.cashier).get_cash_status()
        self.assertEqual((status['open'], status['required'], status['can_open']), (False, True, True))
        self.assertFalse(self.Session.with_user(self.receptionist).get_cash_status()['can_open'])
        session = self._open()
        self.assertTrue(self.Session.with_user(self.cashier).get_cash_status()['open'])
        panel = self.env['grass.session'].with_user(self.operator).get_panel_data()
        self.assertEqual(panel['cash']['name'], session.name)
        self.assertIn('cash', self.env['grass.sale'].with_user(self.cashier).get_pos_data())

    def test_cash_report(self):
        session, _res = self._scenario()
        session.with_user(self.cashier).action_close(135)
        html, _fmt = self.env['ir.actions.report']._render_qweb_html(
            'grass_management.report_cash_session_document', session.ids)
        content = html.decode()
        self.assertIn(session.name, content)
        self.assertIn('Cierre de caja', content)
        self.assertEqual(session.action_print()['type'], 'ir.actions.report')
