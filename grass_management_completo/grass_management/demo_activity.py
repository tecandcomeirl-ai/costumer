"""Datos demo de actividad: usuarios por rol, historial de 6 días y la jornada de hoy.

Se carga solo si se instala con datos de demostración. Usa los flujos reales del módulo
(reservas, juegos, cobros, ventas y caja), de modo que los reportes y el dashboard tienen datos coherentes.
"""
import logging
import uuid
from datetime import datetime, time, timedelta

import pytz

from odoo import fields

_logger = logging.getLogger(__name__)

DEMO_PASSWORD = 'grass1234'
DEMO_USERS = [
    ('grass_operador', 'Operador Demo', 'operator'),
    ('grass_recepcion', 'Recepcionista Demo', 'receptionist'),
    ('grass_cajero', 'Cajero Demo', 'cashier'),
    ('grass_supervisor', 'Supervisor Demo', 'supervisor'),
    ('grass_admin', 'Administrador Demo', 'admin'),
]
# (hora local de inicio, minutos, cancha, método): reservas terminadas de cada día de historial
HISTORY = [(18, 60, 'demo_court_1', 'cash'), (19, 90, 'demo_court_2', 'yape'),
           (20, 60, 'demo_court_1', 'cash'), (21, 60, 'demo_court_2', 'cash')]


def _users(env):
    users = {}
    for login, name, role in DEMO_USERS:
        user = env['res.users'].search([('login', '=', login)], limit=1)
        if not user:
            group = env.ref('grass_management.group_grass_%s' % role)
            user = env['res.users'].with_context(no_reset_password=True).create({
                'name': name, 'login': login, 'password': DEMO_PASSWORD, 'email': '%s@example.com' % login,
                'group_ids': [(6, 0, [group.id])]})
        users[role] = user
    return users


def _utc(company, day, hour):
    tz = pytz.timezone(company.grass_timezone or 'America/Lima')
    return tz.localize(datetime.combine(day, time(hour))).astimezone(pytz.utc).replace(tzinfo=None)


def _history(env, users, partners):
    company = env.company
    today = env['grass.reservation']._to_local(fields.Datetime.now(), company).date()
    for back in range(6, 0, -1):
        day = today - timedelta(days=back)
        session = env['grass.cash.session'].create({
            'user_id': users['cashier'].id, 'opening_balance': 100.0,
            'opened_at': _utc(company, day, 8), 'state': 'closed',
            'closed_at': _utc(company, day, 23), 'closed_by': users['cashier'].id})
        cash_total = 100.0
        for index, (hour, minutes, court_xml, method) in enumerate(HISTORY):
            if (back + index) % 3 == 0:       # no todos los días tienen el mismo movimiento
                continue
            court = env.ref('grass_management.%s' % court_xml)
            res = env['grass.reservation'].create({
                'partner_id': partners[(back + index) % len(partners)].id, 'court_id': court.id,
                'start_datetime': _utc(company, day, hour), 'duration_minutes': minutes, 'state': 'finished'})
            payment = env['grass.payment'].create({
                'reservation_id': res.id, 'payment_type': 'balance', 'amount': res.amount_total,
                'method_id': env.ref('grass_management.payment_method_%s' % method).id,
                'reference': ('DEMO-%s-%s' % (day.strftime('%m%d'), index)) if method != 'cash' else False,
                'date': _utc(company, day, hour + 1), 'cash_session_id': session.id,
                'user_id': users['cashier'].id, 'idempotency_key': uuid.uuid4().hex})
            if method == 'cash':
                cash_total += payment.amount
        session.write({'counted_cash': cash_total})


def _today(env, users, partners):
    company = env.company
    cash = env['grass.cash.session'].with_user(users['cashier']).create({'opening_balance': 100.0})
    env['grass.cash.move'].with_user(users['cashier']).create({
        'session_id': cash.id, 'move_type': 'expense', 'category': 'purchase',
        'concept': 'Compra de hielo y bebidas', 'amount': 25.0})
    env['grass.cash.move'].with_user(users['cashier']).create({
        'session_id': cash.id, 'move_type': 'income', 'category': 'other_income',
        'concept': 'Alquiler de chalecos', 'amount': 10.0})
    # Juego en curso en la cancha 1, con adelanto cobrado
    res = env['grass.reservation'].create({
        'partner_id': partners[0].id, 'court_id': env.ref('grass_management.demo_court_1').id,
        'start_datetime': fields.Datetime.now(), 'duration_minutes': 60})
    res.action_reserve()
    res.action_confirm()
    res.with_user(users['receptionist'])._register_payment({
        'amount': 20.0, 'method_id': env.ref('grass_management.payment_method_cash').id,
        'payment_type': 'advance', 'idempotency_key': uuid.uuid4().hex})
    env['grass.session'].with_user(users['supervisor']).action_start_game(res.id)
    # Ventas de golosinas
    for lines, method, reference in (
            ([('demo_product_cola', 2), ('demo_product_cookies', 1)], 'cash', False),
            ([('demo_product_energy', 1)], 'yape', 'DEMO-VTA-001'),
            ([('demo_product_water', 3), ('demo_product_chocolate', 2)], 'cash', False)):
        sale = env['grass.sale'].with_user(users['cashier']).create({
            'partner_id': partners[1].id, 'payment_mode': 'now',
            'method_id': env.ref('grass_management.payment_method_%s' % method).id, 'reference': reference,
            'line_ids': [(0, 0, {'product_id': env.ref('grass_management.%s' % xml).id, 'quantity': qty})
                         for xml, qty in lines]})
        sale.action_confirm()


def load_demo_activity(env):
    if not env.ref('grass_management.demo_court_1', raise_if_not_found=False):
        return
    if env['grass.cash.session'].search_count([]):
        return                                  # ya hay actividad: no duplicar
    partners = [env.ref('grass_management.demo_partner_1'), env.ref('grass_management.demo_partner_2')]
    try:
        with env.cr.savepoint():
            users = _users(env)
            _history(env, users, partners)
            _today(env, users, partners)
    except Exception as error:      # los datos demo nunca deben impedir la instalación
        _logger.warning("grass_management: no se pudo cargar la actividad demo: %s", error, exc_info=True)
