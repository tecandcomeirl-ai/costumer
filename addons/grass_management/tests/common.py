ACTIVITY_TABLES = [
    'grass_cash_count_line', 'grass_cash_move', 'grass_payment', 'grass_sale_line', 'grass_sale',
    'grass_session_event', 'grass_session', 'grass_reservation', 'grass_cash_session',
]


def isolate_from_demo(env):
    """Las pruebas no dependen de los datos demo: parten sin actividad previa (cajas, reservas, pagos, ventas)
    y sin tarifas demo. Todo ocurre dentro de la transacción de la prueba, que se revierte al terminar."""
    for table in ACTIVITY_TABLES:
        env.cr.execute('DELETE FROM %s' % table)        # noqa: S608 - nombres fijos
    env.invalidate_all()
    rules = env['grass.tariff.rule'].with_context(active_test=False).search([])
    rules.write({'active': False})
