from datetime import timedelta

from odoo import api, fields, models, _
from odoo.exceptions import AccessError

PAYABLE_STATES = ('reserved', 'confirmed', 'in_game', 'finished')
VALID_PERIODS = (7, 14, 30)
METHOD_LABELS = {'cash': 'Efectivo', 'yape': 'Yape', 'plin': 'Plin', 'transfer': 'Transferencia',
                 'card': 'Tarjeta', 'other': 'Otros'}


class GrassDashboard(models.AbstractModel):
    _name = 'grass.dashboard'
    _description = 'Datos del dashboard de Grass'

    @api.model
    def get_data(self, days=14):
        if not self.env.user.has_group('grass_management.group_grass_supervisor'):
            raise AccessError(_("El dashboard está disponible para supervisores y administradores."))
        days = days if days in VALID_PERIODS else 14
        company = self.env.company
        Reservation = self.env['grass.reservation']
        now = fields.Datetime.now()
        today = Reservation._to_local(now, company).date()
        start = today - timedelta(days=days - 1)
        currency = company.currency_id
        base = [('company_id', '=', company.id)]
        period_pay = base + [('state', '=', 'posted'), ('payment_date', '>=', start), ('payment_date', '<=', today)]

        def first(rows, default=0.0):
            return rows[0][0] if rows and rows[0][0] else default

        # ---- tarjetas ----
        courts = self.env['grass.court'].search(base)
        court_states = [court.state for court in courts]
        today_res = Reservation._read_group(
            base + [('reservation_date', '=', today), ('state', 'not in', ('quote', 'cancelled', 'no_show'))],
            [], ['__count'])
        today_pay = self.env['grass.payment']._read_group(
            base + [('state', '=', 'posted'), ('payment_date', '=', today)], ['payment_type'], ['amount:sum'])
        income_today = sum(amount for _kind, amount in today_pay)
        sales_today = first(self.env['grass.sale']._read_group(
            base + [('state', '=', 'confirmed'), ('sale_date', '=', today)], [], ['amount_total:sum']))
        active = self.env['grass.session'].search(base + [('state', 'in', ('running', 'paused'))])
        played_minutes = sum(session._time_metrics(now)['played'] for session in active) / 60.0
        pending = Reservation._read_group(
            base + [('state', 'in', PAYABLE_STATES), ('amount_balance', '>', 0)],
            [], ['amount_balance:sum', '__count'])
        collected = first(self.env['grass.payment']._read_group(period_pay, [], ['amount:sum']))

        # ---- gráficos ----
        by_day = {start + timedelta(days=i): [0.0, 0.0] for i in range(days)}
        for day, payment_type, amount in self.env['grass.payment']._read_group(
                period_pay, ['payment_date:day', 'payment_type'], ['amount:sum']):
            if day in by_day:
                by_day[day][1 if payment_type == 'sale' else 0] += amount

        res_period = base + [('reservation_date', '>=', start), ('reservation_date', '<=', today)]
        rental_row = Reservation._read_group(
            res_period + [('state', 'in', ('in_game', 'finished'))], [], ['amount_total:sum', 'amount_products:sum'])
        rental_total = (rental_row[0][0] or 0.0) - (rental_row[0][1] or 0.0) if rental_row else 0.0
        products_total = first(self.env['grass.sale']._read_group(
            base + [('state', '=', 'confirmed'), ('sale_date', '>=', start), ('sale_date', '<=', today)],
            [], ['amount_total:sum']))

        by_court = [{'label': court.name, 'value': count} for court, count in Reservation._read_group(
            res_period + [('state', 'not in', ('quote', 'cancelled', 'no_show'))], ['court_id'], ['__count'],
            order='__count desc')]
        top_products = [{'label': product.display_name, 'value': qty}
                        for product, qty in self.env['grass.sale.line']._read_group(
            base + [('sale_id.state', '=', 'confirmed'), ('sale_id.sale_date', '>=', start),
                    ('sale_id.sale_date', '<=', today)],
            ['product_id'], ['quantity:sum'], order='quantity:sum desc', limit=6)]
        methods = [{'label': METHOD_LABELS.get(method_type, 'Otros'), 'value': amount}
                   for method_type, amount in self.env['grass.payment']._read_group(
            period_pay, ['method_type'], ['amount:sum'], order='amount:sum desc')]

        return {
            'days': days,
            'currency': {'symbol': currency.symbol, 'position': currency.position, 'decimals': currency.decimal_places},
            'kpis': {
                'courts_available': court_states.count('available'),
                'courts_reserved': court_states.count('reserved'),
                'courts_playing': court_states.count('playing') + court_states.count('time_up'),
                'courts_maintenance': court_states.count('maintenance') + court_states.count('inactive'),
                'courts_total': len(court_states),
                'reservations_today': today_res[0][0] if today_res else 0,
                'income_today': income_today,
                'sales_today': sales_today,
                'active_sessions': len(active),
                'active_minutes': played_minutes,
                'pending_amount': (pending[0][0] or 0.0) if pending else 0.0,
                'pending_count': pending[0][1] if pending else 0,
                'collected_period': collected,
            },
            'income_by_day': [{'label': day.strftime('%d/%m'), 'rentals': v[0], 'products': v[1]}
                              for day, v in sorted(by_day.items())],
            'rental_vs_products': {'rentals': rental_total, 'products': products_total},
            'reservations_by_court': by_court,
            'top_products': top_products,
            'payment_methods': methods,
        }
