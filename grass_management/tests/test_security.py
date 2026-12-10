from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError
from .common import isolate_from_demo
from odoo.tests.common import TransactionCase, new_test_user, tagged

ROLES = ['operator', 'receptionist', 'cashier', 'supervisor', 'admin']
# modelo -> {rol: 'rwcu' con las operaciones permitidas}. Lo que no figura = sin acceso.
MATRIX = {
    'grass.court': {'operator': 'r', 'receptionist': 'r', 'cashier': 'r', 'supervisor': 'rw', 'admin': 'rwcu'},
    'grass.tariff.rule': {'operator': 'r', 'receptionist': 'r', 'cashier': 'r', 'supervisor': 'r', 'admin': 'rwcu'},
    'grass.payment.method': {'operator': 'r', 'receptionist': 'r', 'cashier': 'r', 'supervisor': 'r', 'admin': 'rwcu'},
    'grass.reservation': {'operator': 'r', 'receptionist': 'rwc', 'cashier': 'rwc', 'supervisor': 'rwc', 'admin': 'rwcu'},
    'grass.session': {'operator': 'r', 'receptionist': 'r', 'cashier': 'r', 'supervisor': 'r', 'admin': 'r'},
    'grass.session.event': {'operator': 'r', 'receptionist': 'r', 'cashier': 'r', 'supervisor': 'r', 'admin': 'r'},
    'grass.payment': {'operator': 'r', 'receptionist': 'rc', 'cashier': 'rc', 'supervisor': 'rc', 'admin': 'rc'},
    'grass.sale': {'receptionist': 'r', 'cashier': 'rwc', 'supervisor': 'rwc', 'admin': 'rwcu'},
    'grass.sale.line': {'receptionist': 'r', 'cashier': 'rwcu', 'supervisor': 'rwcu', 'admin': 'rwcu'},
    'grass.cash.session': {'cashier': 'rwc', 'supervisor': 'rwc', 'admin': 'rwc'},
    'grass.cash.move': {'cashier': 'rc', 'supervisor': 'rc', 'admin': 'rc'},
    'grass.cash.count.line': {'cashier': 'r', 'supervisor': 'r', 'admin': 'r'},
    'grass.audit.log': {'admin': 'r'},
    'grass.report.wizard': {'supervisor': 'rwcu', 'admin': 'rwcu'},
    'grass.payment.wizard': {'receptionist': 'rwcu', 'cashier': 'rwcu', 'supervisor': 'rwcu', 'admin': 'rwcu'},
    'grass.cash.close.wizard': {'cashier': 'rwcu', 'supervisor': 'rwcu', 'admin': 'rwcu'},
    'grass.payment.cancel.wizard': {'supervisor': 'rwcu', 'admin': 'rwcu'},
    'grass.sale.cancel.wizard': {'supervisor': 'rwcu', 'admin': 'rwcu'},
    'grass.cash.move.cancel.wizard': {'supervisor': 'rwcu', 'admin': 'rwcu'},
}
OPERATIONS = {'r': 'read', 'w': 'write', 'c': 'create', 'u': 'unlink'}

# menú -> rol mínimo que lo ve
MENUS = {
    'menu_grass_court_panel': 'operator', 'menu_grass_availability': 'operator', 'menu_grass_reservation': 'operator',
    'menu_grass_payment': 'receptionist', 'menu_grass_customers': 'receptionist',
    'menu_grass_pos': 'cashier', 'menu_grass_sale': 'cashier', 'menu_grass_cash': 'cashier',
    'menu_grass_cash_move': 'cashier', 'menu_grass_product': 'cashier',
    'menu_grass_dashboard': 'supervisor', 'menu_grass_reports': 'supervisor', 'menu_grass_session': 'supervisor',
    'menu_grass_config': 'admin', 'menu_grass_audit_log': 'admin',
}


@tagged('post_install', '-at_install')
class TestGrassSecurity(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        isolate_from_demo(cls.env)
        cls.env.company.write({'grass_require_cash_session': False, 'grass_timezone': 'America/Lima',
                               'grass_opening_time': 8.0, 'grass_closing_time': 23.0})
        cls.users = {role: new_test_user(cls.env, 'grass_sec_%s' % role, groups='grass_management.group_grass_%s' % role)
                     for role in ROLES}
        cls.court = cls.env['grass.court'].create({'name': 'SEC1', 'price_hour': 60})
        cls.partner = cls.env['res.partner'].create({'name': 'Cliente Seguridad'})
        cls.cash = cls.env.ref('grass_management.payment_method_cash')

    # --- permisos por modelo ------------------------------------------------------
    def test_every_module_model_has_access_rules(self):
        models_ = self.env['ir.model'].search([('model', '=like', 'grass.%')])
        self.assertTrue(models_)
        for model in models_.filtered(lambda m: not self.env[m.model]._abstract):
            self.assertTrue(
                self.env['ir.model.access'].sudo().search_count([('model_id', '=', model.id)]),
                "El modelo %s no tiene reglas de acceso" % model.model)

    def test_access_matrix(self):
        for model, allowed_by_role in MATRIX.items():
            for role, user in self.users.items():
                allowed = allowed_by_role.get(role, '')
                for letter, operation in OPERATIONS.items():
                    granted = self.env[model].with_user(user).has_access(operation)
                    self.assertEqual(
                        granted, letter in allowed,
                        "%s / %s / %s: esperado %s" % (model, role, operation, letter in allowed))

    def test_portal_and_public_have_no_access(self):
        portal = new_test_user(self.env, 'grass_portal', groups='base.group_portal')
        for model in MATRIX:
            for operation in OPERATIONS.values():
                self.assertFalse(self.env[model].with_user(portal).has_access(operation), model)

    # --- menús ----------------------------------------------------------------------
    def test_menu_visibility_by_role(self):
        for role, user in self.users.items():
            visible = self.env['ir.ui.menu'].with_user(user)._visible_menu_ids()
            for xml_id, minimum in MENUS.items():
                menu = self.env.ref('grass_management.%s' % xml_id)
                expected = ROLES.index(role) >= ROLES.index(minimum)
                self.assertEqual(menu.id in visible, expected, "%s visto por %s" % (xml_id, role))

    def test_settings_menu_needs_odoo_administrator(self):
        """Ajustes escribe en la compañía: además del rol Administrador de Grass exige ser administrador de Odoo."""
        menu = self.env.ref('grass_management.menu_grass_settings')
        self.assertNotIn(menu.id, self.env['ir.ui.menu'].with_user(self.users['admin'])._visible_menu_ids())
        root = new_test_user(self.env, 'grass_sec_root', groups='base.group_system')
        self.assertIn(menu.id, self.env['ir.ui.menu'].with_user(root)._visible_menu_ids())

    # --- guardas en el servidor -----------------------------------------------------
    def _paid_reservation(self):
        res = self.env['grass.reservation'].create({
            'partner_id': self.partner.id, 'court_id': self.court.id,
            'start_datetime': fields.Datetime.now() + timedelta(days=3), 'duration_minutes': 60})
        res.action_reserve()
        wizard = self.env['grass.payment.wizard'].with_user(self.users['receptionist']).create(
            {'reservation_id': res.id, 'amount': 20, 'method_id': self.cash.id})
        wizard.action_confirm()
        return res, res.payment_ids

    def test_only_supervisor_cancels_payments(self):
        _res, payment = self._paid_reservation()
        for role in ('operator', 'receptionist', 'cashier'):
            with self.assertRaises(AccessError, msg=role):
                payment.with_user(self.users[role]).action_cancel_payment('prueba')
        payment.with_user(self.users['supervisor']).action_cancel_payment('prueba')
        self.assertEqual(payment.state, 'cancelled')

    def test_court_status_only_supervisor(self):
        for role in ('operator', 'receptionist', 'cashier'):
            with self.assertRaises(AccessError, msg=role):
                self.court.with_user(self.users[role]).action_set_maintenance()
        self.court.with_user(self.users['supervisor']).action_set_maintenance()
        self.assertEqual(self.court.manual_status, 'maintenance')

    def test_reports_dashboard_and_export_are_supervisor_only(self):
        for role in ('operator', 'receptionist', 'cashier'):
            user = self.users[role]
            with self.assertRaises(AccessError, msg=role):
                self.env['grass.report.wizard'].with_user(user).create({'report_type': 'reservations'})
            with self.assertRaises(AccessError, msg=role):
                self.env['grass.dashboard'].with_user(user).get_data()
        wizard = self.env['grass.report.wizard'].with_user(self.users['supervisor']).create(
            {'report_type': 'reservations', 'period': 'today'})
        wizard.action_export_xlsx()
        # defensa en profundidad: aunque se quitara el permiso del modelo, el método sigue exigiendo rol
        with self.assertRaises(AccessError):
            wizard.with_user(self.users['cashier'])._require_supervisor()

    def test_opening_hours_enforced_for_normal_users(self):
        start = self.env['grass.reservation']._to_local(fields.Datetime.now(), self.env.company)  # noqa: F841
        res = self.env['grass.reservation'].with_user(self.users['receptionist'])
        import pytz
        from datetime import datetime, time
        tz = pytz.timezone('America/Lima')
        day = pytz.utc.localize(fields.Datetime.now()).astimezone(tz).date() + timedelta(days=4)
        late = tz.localize(datetime.combine(day, time(22, 30))).astimezone(pytz.utc).replace(tzinfo=None)
        with self.assertRaises(Exception) as ctx:
            res.create({'partner_id': self.partner.id, 'court_id': self.court.id,
                        'start_datetime': late, 'duration_minutes': 90})
        self.assertIn('horario de atención', str(ctx.exception))

    # --- multi-compañía -----------------------------------------------------------
    def test_company_isolation(self):
        other = self.env['res.company'].create({'name': 'Otra sede'})
        foreign = self.env['grass.court'].with_company(other).create(
            {'name': 'AJENA', 'price_hour': 10, 'company_id': other.id})
        court_ids = self.env['grass.court'].with_user(self.users['admin']).search([]).ids
        self.assertNotIn(foreign.id, court_ids)
        with self.assertRaises(AccessError):
            foreign.with_user(self.users['admin']).read(['name'])

    # --- bitácora -------------------------------------------------------------------
    def test_audit_log_registers_sensitive_actions(self):
        Log = self.env['grass.audit.log']
        _res, payment = self._paid_reservation()
        payment.with_user(self.users['supervisor']).action_cancel_payment('Error de monto')
        entry = Log.search([('event_type', '=', 'payment_cancel'), ('res_id', '=', payment.id)])
        self.assertEqual(len(entry), 1)
        self.assertEqual(entry.user_id, self.users['supervisor'])
        self.assertIn('Error de monto', entry.details)

        self.court.with_user(self.users['supervisor']).action_set_maintenance()
        self.assertTrue(Log.search([('event_type', '=', 'court_status'), ('res_id', '=', self.court.id)]))

        self.env.company.write({'grass_tax_rate': 7.0})
        change = Log.search([('event_type', '=', 'settings_change')], limit=1)
        self.assertIn('7.0', change.details)

        wizard = self.env['grass.report.wizard'].with_user(self.users['supervisor']).create(
            {'report_type': 'cash_daily', 'period': 'today'})
        wizard.action_export_xlsx()
        self.assertTrue(Log.search([('event_type', '=', 'report_export'), ('user_id', '=', self.users['supervisor'].id)]))

    def test_audit_log_is_immutable_and_admin_only(self):
        Log = self.env['grass.audit.log']
        entry = Log.log('settings_change', self.env.company, 'Prueba')
        with self.assertRaises(UserError):
            entry.write({'description': 'alterado'})
        with self.assertRaises(UserError):
            entry.sudo().unlink()
        with self.assertRaises(UserError):             # nadie crea entradas "a mano"
            Log.with_user(self.users['admin']).create({'event_type': 'cash_open', 'description': 'x'})
        self.assertIn(entry.id, Log.with_user(self.users['admin']).search([]).ids)
        for role in ('operator', 'receptionist', 'cashier', 'supervisor'):
            with self.assertRaises(AccessError, msg=role):
                Log.with_user(self.users[role]).search([])
