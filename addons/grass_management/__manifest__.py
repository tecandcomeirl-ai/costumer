{
    'name': 'Sistema de Gestión de Grass Sintético',
    'version': '19.0.1.7.0',
    'category': 'Services',
    'summary': 'Reservas, control de tiempo, cobros, ventas y caja para canchas de grass sintético',
    'description': """
Gestión integral de un negocio de alquiler de canchas de grass sintético.
Fase 1-2: canchas, tarifas por día/horario, métodos de pago, ajustes y seguridad.
Fase 3: reservas, calendario y disponibilidad en tiempo real.
Fase 4: control de tiempo de juego con panel de canchas.
Fase 5: cobros, pagos y comprobantes internos.
Fase 6: venta de golosinas y bebidas con inventario.
Fase 7: caja, arqueo y cierre.
Fase 8: dashboard y reportes (PDF y Excel).
Fase 9: seguridad, permisos y bitácora de auditoría.
""",
    'author': 'Grass Management',
    'license': 'LGPL-3',
    'depends': ['base', 'mail', 'contacts', 'product', 'stock', 'web', 'point_of_sale'],
    'data': [
        'security/security.xml',
        'security/ir.model.access.csv',
        'data/sequence_data.xml',
        'data/sequence_payment.xml',
        'data/sequence_sale.xml',
        'data/sequence_cash.xml',
        'data/product_category_data.xml',
        'data/payment_method_data.xml',
        'data/cron_data.xml',
        'views/grass_court_views.xml',
        'views/grass_tariff_rule_views.xml',
        'views/grass_payment_method_views.xml',
        'views/grass_reservation_views.xml',
        'views/grass_availability_views.xml',
        'views/grass_session_views.xml',
        'views/grass_payment_views.xml',
        'views/grass_sale_views.xml',
        'views/grass_cash_views.xml',
        'report/grass_reports.xml',
        'report/grass_report_generic.xml',
        'views/grass_report_views.xml',
        'views/grass_audit_views.xml',
        'views/res_config_settings_views.xml',
        'views/grass_menus.xml',
    ],
    'demo': ['demo/grass_demo.xml', 'demo/grass_reservation_demo.xml', 'demo/grass_product_demo.xml'],
    'assets': {
        'web.assets_backend': [
            'grass_management/static/src/scss/*.scss',
            'grass_management/static/src/js/*.js',
            'grass_management/static/src/xml/*.xml',
        ],
    },
    'post_init_hook': 'post_init_hook',
    'external_dependencies': {'python': ['xlsxwriter']},
    'application': True,
    'installable': True,
}
