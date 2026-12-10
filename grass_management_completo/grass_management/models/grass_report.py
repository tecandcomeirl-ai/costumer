import base64
import io
from datetime import date, datetime, time, timedelta

import pytz
import xlsxwriter
from markupsafe import Markup, escape

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError

PAYABLE_STATES = ('reserved', 'confirmed', 'in_game', 'finished')
PREVIEW_ROWS = 200
MAX_DAYS = 366

REPORTS = [
    ('reservations', '1. Reporte de reservas'),
    ('hours', '2. Reporte de horas alquiladas'),
    ('extra_time', '3. Reporte de tiempo adicional'),
    ('court_income', '4. Reporte de ingresos por cancha'),
    ('product_sales', '5. Reporte de ventas de productos'),
    ('top_products', '6. Reporte de productos más vendidos'),
    ('inventory', '7. Reporte de inventario'),
    ('cash_daily', '8. Reporte de caja diaria'),
    ('pending', '9. Reporte de pagos pendientes'),
    ('income_expense', '10. Reporte de ingresos y egresos'),
]
METHOD_TYPES = (('cash', 'Efectivo'), ('yape', 'Yape'), ('plin', 'Plin'),
                ('transfer', 'Transferencia'), ('card', 'Tarjeta'), ('other', 'Otros'))


class GrassReportWizard(models.TransientModel):
    """Asistente único de reportes: filtros + vista previa + PDF + Excel."""
    _name = 'grass.report.wizard'
    _description = 'Reportes de Grass'

    report_type = fields.Selection(REPORTS, string='Reporte', required=True, default='reservations')
    company_id = fields.Many2one('res.company', string='Compañía', required=True,
                                 default=lambda self: self.env.company)
    period = fields.Selection([
        ('today', 'Hoy'), ('yesterday', 'Ayer'), ('week', 'Esta semana'), ('month', 'Este mes'),
        ('last_month', 'Mes anterior'), ('year', 'Este año'), ('custom', 'Personalizado'),
    ], string='Periodo', default='month', required=True)
    date_from = fields.Date(string='Desde', compute='_compute_dates', store=True, readonly=False)
    date_to = fields.Date(string='Hasta', compute='_compute_dates', store=True, readonly=False)
    court_id = fields.Many2one('grass.court', string='Cancha')
    partner_id = fields.Many2one('res.partner', string='Cliente')
    user_id = fields.Many2one('res.users', string='Usuario')
    top_n = fields.Integer(string='Mostrar los N primeros', default=20)
    preview = fields.Html(string='Vista previa', compute='_compute_preview', sanitize=False)

    # ------------------------------------------------------------------
    # Fechas y filtros
    # ------------------------------------------------------------------
    def _local_today(self):
        company = self.company_id or self.env.company
        return self.env['grass.reservation']._to_local(fields.Datetime.now(), company).date()

    @api.depends('period')
    def _compute_dates(self):
        for wiz in self:
            if wiz.period == 'custom' and wiz.date_from and wiz.date_to:
                continue
            today = wiz._local_today()
            start, end = today.replace(day=1), today
            if wiz.period == 'today':
                start = end = today
            elif wiz.period == 'yesterday':
                start = end = today - timedelta(days=1)
            elif wiz.period == 'week':
                start = today - timedelta(days=today.weekday())
            elif wiz.period == 'last_month':
                end = today.replace(day=1) - timedelta(days=1)
                start = end.replace(day=1)
            elif wiz.period == 'year':
                start = today.replace(month=1, day=1)
            wiz.date_from, wiz.date_to = start, end

    def _check_filters(self):
        self.ensure_one()
        if not self.date_from or not self.date_to:
            raise UserError(_("Indique el rango de fechas."))
        if self.date_from > self.date_to:
            raise UserError(_("La fecha inicial no puede ser posterior a la final."))
        if (self.date_to - self.date_from).days > MAX_DAYS:
            raise UserError(_("El rango máximo es de %s días.", MAX_DAYS))

    def _utc_range(self):
        tz = pytz.timezone(self.company_id.grass_timezone or 'America/Lima')
        start = tz.localize(datetime.combine(self.date_from, time.min)).astimezone(pytz.utc).replace(tzinfo=None)
        end = tz.localize(datetime.combine(self.date_to + timedelta(days=1), time.min)).astimezone(
            pytz.utc).replace(tzinfo=None)
        return start, end                      # [inicio, fin)

    def _filters_text(self):
        parts = [_("Del %(a)s al %(b)s", a=self.date_from.strftime('%d/%m/%Y'), b=self.date_to.strftime('%d/%m/%Y'))]
        if self.court_id:
            parts.append(_("Cancha: %s", self.court_id.name))
        if self.partner_id:
            parts.append(_("Cliente: %s", self.partner_id.name))
        if self.user_id:
            parts.append(_("Usuario: %s", self.user_id.name))
        return ' · '.join(parts)

    # ------------------------------------------------------------------
    # Formato
    # ------------------------------------------------------------------
    def _money(self, value):
        return self.company_id.currency_id.format(value or 0.0)

    def _display(self, value, col_type):
        if value is None:
            return ''
        if isinstance(value, str):      # etiquetas como "TOTAL" en la fila de totales
            return value
        if col_type == 'money':
            return self._money(value)
        if col_type == 'int':
            return str(int(value))
        if col_type == 'float':
            return '%.2f' % value
        if col_type == 'pct':
            return '%.1f %%' % value
        return value or ''

    def _local(self, dt, fmt='%d/%m/%Y %H:%M'):
        return self.env['grass.reservation']._to_local(dt, self.company_id).strftime(fmt) if dt else ''

    def _build(self, title, columns, rows, totals=None, note=None):
        types = [t for _label, t in columns]
        return {
            'key': self.report_type, 'title': title, 'filters': self._filters_text(),
            'generated': self._local(fields.Datetime.now()),
            'company': self.company_id.name,
            'columns': [{'label': label, 'type': t} for label, t in columns],
            'rows': rows,
            'display': [[self._display(v, t) for v, t in zip(row, types)] for row in rows],
            'totals': totals,
            'totals_display': [self._display(v, t) for v, t in zip(totals, types)] if totals else None,
            'note': note, 'count': len(rows),
        }

    @staticmethod
    def _sum(rows, index):
        return sum(row[index] or 0.0 for row in rows)

    def _dataset(self):
        self.ensure_one()
        self._check_filters()
        return getattr(self, '_report_%s' % self.report_type)()

    # ------------------------------------------------------------------
    # Dominios base
    # ------------------------------------------------------------------
    def _reservation_domain(self):
        domain = [('company_id', '=', self.company_id.id),
                  ('reservation_date', '>=', self.date_from), ('reservation_date', '<=', self.date_to)]
        if self.court_id:
            domain.append(('court_id', '=', self.court_id.id))
        if self.partner_id:
            domain.append(('partner_id', '=', self.partner_id.id))
        if self.user_id:
            domain.append(('user_id', '=', self.user_id.id))
        return domain

    def _payment_domain(self):
        domain = [('company_id', '=', self.company_id.id), ('state', '=', 'posted'),
                  ('payment_date', '>=', self.date_from), ('payment_date', '<=', self.date_to)]
        if self.court_id:
            domain.append(('court_id', '=', self.court_id.id))
        if self.partner_id:
            domain.append(('partner_id', '=', self.partner_id.id))
        if self.user_id:
            domain.append(('user_id', '=', self.user_id.id))
        return domain

    def _sale_line_domain(self):
        domain = [('company_id', '=', self.company_id.id), ('sale_id.state', '=', 'confirmed'),
                  ('sale_id.sale_date', '>=', self.date_from), ('sale_id.sale_date', '<=', self.date_to)]
        if self.court_id:
            domain.append(('sale_id.reservation_id.court_id', '=', self.court_id.id))
        if self.partner_id:
            domain.append(('sale_id.partner_id', '=', self.partner_id.id))
        if self.user_id:
            domain.append(('sale_id.user_id', '=', self.user_id.id))
        return domain

    # ------------------------------------------------------------------
    # 1-10: reportes
    # ------------------------------------------------------------------
    def _report_reservations(self):
        reservations = self.env['grass.reservation'].search(self._reservation_domain(), order='start_datetime, id')
        states = dict(self.env['grass.reservation']._fields['state'].selection)
        rows = [[r.name, self._local(r.start_datetime, '%d/%m/%Y'), self._local(r.start_datetime, '%H:%M'),
                 self._local(r.end_datetime, '%H:%M'), r.court_id.name, r.partner_id.name,
                 r.customer_phone or '', r.duration_minutes, states[r.state], r.amount_total, r.amount_paid,
                 r.amount_balance, r.user_id.name or ''] for r in reservations]
        columns = [(_("Reserva"), 'text'), (_("Fecha"), 'text'), (_("Inicio"), 'text'), (_("Fin"), 'text'),
                   (_("Cancha"), 'text'), (_("Cliente"), 'text'), (_("Celular"), 'text'),
                   (_("Duración (min)"), 'int'), (_("Estado"), 'text'), (_("Total"), 'money'),
                   (_("Pagado"), 'money'), (_("Saldo"), 'money'), (_("Registrado por"), 'text')]
        totals = [_("TOTAL"), None, None, None, None, None, None, self._sum(rows, 7), None,
                  self._sum(rows, 9), self._sum(rows, 10), self._sum(rows, 11), None]
        return self._build(_("Reporte de reservas"), columns, rows, totals)

    def _report_hours(self):
        reservations = self.env['grass.reservation'].search(
            self._reservation_domain() + [('state', 'in', ('in_game', 'finished'))])
        sessions = self.env['grass.session'].search(
            [('reservation_id', 'in', reservations.ids), ('state', '=', 'finished')])
        data = {}
        for res in reservations:
            row = data.setdefault(res.court_id, [0, 0.0, 0.0, 0.0])
            row[0] += 1
            row[1] += res.duration_minutes / 60.0
            row[3] += res.amount_untaxed + res.amount_tax
        for session in sessions:
            data[session.court_id][2] += session.played_seconds / 3600.0
        rows = [[court.name, v[0], v[1], v[2], v[3]]
                for court, v in sorted(data.items(), key=lambda i: i[0].name)]
        columns = [(_("Cancha"), 'text'), (_("Reservas"), 'int'), (_("Horas contratadas"), 'float'),
                   (_("Horas jugadas"), 'float'), (_("Importe del alquiler"), 'money')]
        totals = [_("TOTAL"), self._sum(rows, 1), self._sum(rows, 2), self._sum(rows, 3), self._sum(rows, 4)]
        return self._build(_("Reporte de horas alquiladas"), columns, rows, totals,
                           note=_("Considera reservas en juego y finalizadas. Horas jugadas = tiempo real descontando pausas."))

    def _report_extra_time(self):
        domain = [('company_id', '=', self.company_id.id),
                  ('reservation_id.reservation_date', '>=', self.date_from),
                  ('reservation_id.reservation_date', '<=', self.date_to),
                  '|', '|', ('extra_minutes', '>', 0), ('free_minutes', '>', 0), ('overrun_minutes', '>', 0)]
        if self.court_id:
            domain.append(('court_id', '=', self.court_id.id))
        if self.partner_id:
            domain.append(('partner_id', '=', self.partner_id.id))
        if self.user_id:
            domain.append(('user_id', '=', self.user_id.id))
        sessions = self.env['grass.session'].search(domain, order='started_at, id')
        rows = [[s.name, self._local(s.started_at, '%d/%m/%Y'), s.court_id.name, s.partner_id.name,
                 s.contracted_minutes, s.extra_minutes, s.free_minutes, s.overrun_minutes, s.amount_extra]
                for s in sessions]
        columns = [(_("Reserva"), 'text'), (_("Fecha"), 'text'), (_("Cancha"), 'text'), (_("Cliente"), 'text'),
                   (_("Contratado (min)"), 'int'), (_("Agregado (min)"), 'int'), (_("Prórroga (min)"), 'int'),
                   (_("Excedido (min)"), 'int'), (_("Importe adicional"), 'money')]
        totals = [_("TOTAL"), None, None, None] + [self._sum(rows, i) for i in range(4, 9)]
        return self._build(_("Reporte de tiempo adicional"), columns, rows, totals,
                           note=_("Prórroga = cortesía sin cobro. Excedido = minutos jugados de más al finalizar."))

    def _report_court_income(self):
        groups = self.env['grass.payment']._read_group(
            self._payment_domain(), ['court_id', 'method_type'], ['amount:sum', '__count'])
        data = {}
        for court, method_type, amount, count in groups:
            row = data.setdefault(court, {'count': 0, 'by': {}})
            row['count'] += count
            row['by'][method_type or 'other'] = row['by'].get(method_type or 'other', 0.0) + amount
        rows = []
        ordered = sorted(data.items(), key=lambda i: (not i[0], i[0].name if i[0] else ''))
        for court, info in ordered:
            by = info['by']
            values = [by.get(key, 0.0) for key, _label in METHOD_TYPES]
            rows.append([court.name if court else _("Ventas de productos (sin cancha)"), info['count']]
                        + values + [sum(values)])
        columns = [(_("Cancha"), 'text'), (_("N.º de pagos"), 'int')] + \
                  [(label, 'money') for _key, label in METHOD_TYPES] + [(_("Total"), 'money')]
        totals = [_("TOTAL")] + [self._sum(rows, i) for i in range(1, 9)]
        return self._build(_("Reporte de ingresos por cancha"), columns, rows, totals,
                           note=_("Cobros registrados en el periodo. Incluye los consumos cargados a la reserva."))

    def _report_product_sales(self):
        lines = self.env['grass.sale.line'].search(self._sale_line_domain(), order='sale_id, id')
        rows = [[l.sale_id.name, l.sale_id.date_label, l.sale_id.partner_id.name or '',
                 l.sale_id.reservation_id.name or '', l.product_id.display_name, l.quantity, l.price_unit,
                 l.discount, l.amount_total, l.sale_id.user_id.name or ''] for l in lines]
        columns = [(_("Venta"), 'text'), (_("Fecha"), 'text'), (_("Cliente"), 'text'), (_("Reserva"), 'text'),
                   (_("Producto"), 'text'), (_("Cantidad"), 'float'), (_("Precio unit."), 'money'),
                   (_("Desc. %"), 'float'), (_("Total"), 'money'), (_("Vendedor"), 'text')]
        totals = [_("TOTAL")] + [None] * 4 + [self._sum(rows, 5), None, None, self._sum(rows, 8), None]
        return self._build(_("Reporte de ventas de productos"), columns, rows, totals)

    def _report_top_products(self):
        domain = self._sale_line_domain()
        top = max(int(self.top_n or 20), 1)
        groups = self.env['grass.sale.line']._read_group(
            domain, ['product_id'], ['quantity:sum', 'amount_total:sum'], order='quantity:sum desc', limit=top)
        grand = self.env['grass.sale.line']._read_group(domain, [], ['amount_total:sum'])
        grand_total = grand[0][0] if grand else 0.0
        rows = [[rank, product.display_name, product.categ_id.name, qty, amount,
                 (amount / grand_total * 100.0) if grand_total else 0.0]
                for rank, (product, qty, amount) in enumerate(groups, start=1)]
        columns = [(_("N.º"), 'int'), (_("Producto"), 'text'), (_("Categoría"), 'text'),
                   (_("Cantidad vendida"), 'float'), (_("Importe"), 'money'), (_("% de las ventas"), 'pct')]
        totals = [_("TOTAL"), None, None, self._sum(rows, 3), self._sum(rows, 4), self._sum(rows, 5)]
        return self._build(_("Reporte de productos más vendidos"), columns, rows, totals,
                           note=_("Ordenado por cantidad vendida. Muestra los %s primeros.", top))

    def _report_inventory(self):
        warehouse = self.env['grass.sale'].new({'company_id': self.company_id.id})._get_warehouse()
        products = self.env['product.product'].search(
            [('grass_sellable', '=', True), ('company_id', 'in', [False, self.company_id.id])], order='name')
        rows = []
        for product in products.sudo().with_context(location=warehouse.lot_stock_id.id):
            if not product.is_storable:
                qty, status = 0.0, _("Sin control de stock")
            else:
                qty = product.qty_available
                status = _("Agotado") if qty <= 0 else (_("Stock bajo") if qty <= product.grass_min_stock else _("Normal"))
            cost = product.standard_price
            rows.append([product.display_name, product.categ_id.name, qty, product.grass_min_stock, status,
                         cost, qty * cost if product.is_storable else 0.0, product.lst_price])
        columns = [(_("Producto"), 'text'), (_("Categoría"), 'text'), (_("Stock"), 'float'),
                   (_("Mínimo"), 'float'), (_("Estado"), 'text'), (_("Costo unit."), 'money'),
                   (_("Valor en stock"), 'money'), (_("Precio de venta"), 'money')]
        totals = [_("TOTAL"), None, None, None, None, None, self._sum(rows, 6), None]
        return self._build(_("Reporte de inventario"), columns, rows, totals,
                           note=_("Existencias a la fecha de emisión (%s). No depende del rango de fechas.",
                                  self._local(fields.Datetime.now())))

    def _report_cash_daily(self):
        start, end = self._utc_range()
        domain = [('company_id', '=', self.company_id.id), ('opened_at', '>=', start), ('opened_at', '<', end)]
        if self.user_id:
            domain.append(('user_id', '=', self.user_id.id))
        sessions = self.env['grass.cash.session'].search(domain, order='opened_at, id')
        rows = []
        for s in sessions:
            closed = s.state == 'closed'
            rows.append([s.name, self._local(s.opened_at), self._local(s.closed_at) if closed else _("Abierta"),
                         s.user_id.name or '', s.opening_balance, s.amount_cash, s.amount_yape, s.amount_plin,
                         s.amount_transfer, s.amount_card, s.amount_other, s.amount_income, s.amount_expense,
                         s.expected_cash, s.counted_cash if closed else None, s.difference if closed else None])
        columns = [(_("Caja"), 'text'), (_("Apertura"), 'text'), (_("Cierre"), 'text'), (_("Responsable"), 'text'),
                   (_("Saldo inicial"), 'money'), (_("Efectivo"), 'money'), (_("Yape"), 'money'),
                   (_("Plin"), 'money'), (_("Transferencias"), 'money'), (_("Tarjetas"), 'money'),
                   (_("Otros"), 'money'), (_("Otros ingresos"), 'money'), (_("Egresos"), 'money'),
                   (_("Esperado"), 'money'), (_("Contado"), 'money'), (_("Diferencia"), 'money')]
        totals = [_("TOTAL"), None, None, None] + [self._sum(rows, i) for i in range(4, 16)]
        return self._build(_("Reporte de caja diaria"), columns, rows, totals,
                           note=_("Contado y diferencia solo de cajas cerradas."))

    def _report_pending(self):
        today = self._local_today()
        reservations = self.env['grass.reservation'].search(
            self._reservation_domain() + [('state', 'in', PAYABLE_STATES), ('amount_balance', '>', 0)],
            order='reservation_date, id')
        states = dict(self.env['grass.reservation']._fields['state'].selection)
        rows = [[r.name, self._local(r.start_datetime, '%d/%m/%Y'), r.court_id.name, r.partner_id.name,
                 r.customer_phone or '', states[r.state], r.amount_total, r.amount_paid, r.amount_balance,
                 max((today - r.reservation_date).days, 0)] for r in reservations]
        columns = [(_("Reserva"), 'text'), (_("Fecha"), 'text'), (_("Cancha"), 'text'), (_("Cliente"), 'text'),
                   (_("Celular"), 'text'), (_("Estado"), 'text'), (_("Total"), 'money'), (_("Pagado"), 'money'),
                   (_("Saldo pendiente"), 'money'), (_("Días de antigüedad"), 'int')]
        totals = [_("TOTAL")] + [None] * 5 + [self._sum(rows, 6), self._sum(rows, 7), self._sum(rows, 8), None]
        return self._build(_("Reporte de pagos pendientes"), columns, rows, totals)

    def _report_income_expense(self):
        payments = self.env['grass.payment']._read_group(
            self._payment_domain(), ['payment_date:day', 'payment_type'], ['amount:sum'])
        move_domain = [('company_id', '=', self.company_id.id), ('state', '=', 'posted'),
                       ('move_date', '>=', self.date_from), ('move_date', '<=', self.date_to)]
        if self.user_id:
            move_domain.append(('user_id', '=', self.user_id.id))
        moves = self.env['grass.cash.move']._read_group(move_domain, ['move_date:day', 'move_type'], ['amount:sum'])
        data = {}
        for day, payment_type, amount in payments:
            row = data.setdefault(day, [0.0, 0.0, 0.0, 0.0])
            row[1 if payment_type == 'sale' else 0] += amount
        for day, move_type, amount in moves:
            row = data.setdefault(day, [0.0, 0.0, 0.0, 0.0])
            row[2 if move_type == 'income' else 3] += amount
        rows = [[day.strftime('%d/%m/%Y'), v[0], v[1], v[2], v[3], v[0] + v[1] + v[2] - v[3]]
                for day, v in sorted(data.items())]
        columns = [(_("Fecha"), 'text'), (_("Cobros de reservas"), 'money'), (_("Ventas directas"), 'money'),
                   (_("Otros ingresos"), 'money'), (_("Egresos"), 'money'), (_("Resultado"), 'money')]
        totals = [_("TOTAL")] + [self._sum(rows, i) for i in range(1, 6)]
        return self._build(_("Reporte de ingresos y egresos"), columns, rows, totals,
                           note=_("Egresos = salidas registradas en caja. Los filtros de cancha y cliente afectan solo a los cobros."))

    # ------------------------------------------------------------------
    # Salidas: pantalla, PDF y Excel
    # ------------------------------------------------------------------
    @api.depends('report_type', 'period', 'date_from', 'date_to', 'court_id', 'partner_id', 'user_id',
                 'top_n', 'company_id')
    def _compute_preview(self):
        for wiz in self:
            try:
                ds = wiz._dataset()
                shown = dict(ds, display=ds['display'][:PREVIEW_ROWS])
                if ds['count'] > PREVIEW_ROWS:
                    shown['note'] = _("Se muestran %(n)s de %(total)s filas; el PDF y el Excel incluyen todas.",
                                      n=PREVIEW_ROWS, total=ds['count'])
                wiz.preview = self.env['ir.qweb']._render('grass_management.report_generic_preview', {'ds': shown})
            except UserError as error:
                wiz.preview = Markup('<div class="alert alert-warning">%s</div>') % escape(str(error))

    def _require_supervisor(self):
        if not self.env.user.has_group('grass_management.group_grass_supervisor'):
            raise AccessError(_("Los reportes están disponibles para supervisores y administradores."))

    def _audit_export(self, kind):
        self.env['grass.audit.log'].log('report_export', self, _(
            "%(kind)s del reporte «%(report)s»", kind=kind,
            report=dict(self._fields['report_type'].selection)[self.report_type]),
            details={'Periodo': '%s a %s' % (self.date_from, self.date_to), 'Filtros': self._filters_text()})

    def action_print_pdf(self):
        self.ensure_one()
        self._require_supervisor()
        self._check_filters()
        self._audit_export('Impresión PDF')
        return self.env.ref('grass_management.action_report_grass_generic').report_action(self)

    def action_export_xlsx(self):
        self.ensure_one()
        self._require_supervisor()
        self._audit_export('Exportación a Excel')
        ds = self._dataset()
        output = io.BytesIO()
        workbook = xlsxwriter.Workbook(output, {'in_memory': True})
        sheet = workbook.add_worksheet(ds['title'][:31].replace('/', '-').replace(':', '-'))
        title_fmt = workbook.add_format({'bold': True, 'font_size': 14})
        head_fmt = workbook.add_format({'bold': True, 'bg_color': '#2f7fd1', 'font_color': '#ffffff', 'border': 1})
        text_fmt = workbook.add_format({'border': 1})
        formats = {
            'text': text_fmt,
            'int': workbook.add_format({'border': 1, 'num_format': '0'}),
            'float': workbook.add_format({'border': 1, 'num_format': '#,##0.00'}),
            'money': workbook.add_format({'border': 1, 'num_format': '#,##0.00'}),
            'pct': workbook.add_format({'border': 1, 'num_format': '0.0"%"'}),
        }
        total_fmt = workbook.add_format({'bold': True, 'border': 1, 'top': 2, 'num_format': '#,##0.00'})
        sheet.write(0, 0, ds['title'], title_fmt)
        sheet.write(1, 0, '%s · %s' % (ds['company'], ds['filters']))
        columns = ds['columns']
        widths = [len(c['label']) + 2 for c in columns]
        for col, column in enumerate(columns):
            sheet.write(3, col, column['label'], head_fmt)
        for r, row in enumerate(ds['rows'], start=4):
            for col, value in enumerate(row):
                kind = columns[col]['type']
                if value is None:
                    sheet.write_blank(r, col, None, text_fmt)
                elif kind == 'text':
                    sheet.write_string(r, col, str(value), text_fmt)
                    widths[col] = max(widths[col], min(len(str(value)) + 2, 45))
                else:
                    sheet.write_number(r, col, float(value), formats[kind])
                    widths[col] = max(widths[col], len('%.2f' % value) + 3)
        if ds['totals']:
            r = 4 + len(ds['rows'])
            for col, value in enumerate(ds['totals']):
                if value is None:
                    sheet.write_blank(r, col, None, total_fmt)
                elif isinstance(value, str):
                    sheet.write_string(r, col, value, total_fmt)
                else:
                    sheet.write_number(r, col, float(value), total_fmt)
        if ds['note']:
            sheet.write(6 + len(ds['rows']), 0, ds['note'])
        for col, width in enumerate(widths):
            sheet.set_column(col, col, width)
        sheet.freeze_panes(4, 0)
        workbook.close()
        attachment = self.env['ir.attachment'].create({
            'name': '%s_%s.xlsx' % (self.report_type, self.date_to.strftime('%Y%m%d')),
            'datas': base64.b64encode(output.getvalue()), 'type': 'binary',
            'res_model': self._name, 'res_id': self.id,
            'mimetype': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        })
        return {'type': 'ir.actions.act_url', 'url': '/web/content/%s?download=true' % attachment.id, 'target': 'self'}
