{
    'name': 'Lottery QR Campaign',
    'version': '19.0.1.0.0',
    'category': 'Point of Sale',
    'summary': 'Sorteos con codigo QR en ticket POS y reporte PDF',
    'depends': ['point_of_sale', 'website'],
    'data': [
        'security/security.xml',
        'security/ir.model.access.csv',
        'data/ir_sequence_data.xml',
        'views/lottery_campaign_views.xml',
        'views/lottery_ticket_views.xml',
        'views/menus.xml',
        'templates/validate_template.xml',
        'report/report_lottery_ticket.xml',
    ],
    'assets': {
        'point_of_sale._assets_pos': [
            'lottery_qr/static/src/xml/order_receipt_inherit.xml',
            'lottery_qr/static/src/js/pos_order_lottery.js',
        ],
    },
    'installable': True,
    'application': True,
    'license': 'LGPL-3',
}
