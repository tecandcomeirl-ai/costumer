import logging

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import float_compare

_logger = logging.getLogger(__name__)

LOCK_NAMESPACE = 7304
GROUP_SALE = 'grass_management.group_grass_cashier'
GROUP_SUPERVISOR = 'grass_management.group_grass_supervisor'
CHARGEABLE_RESERVATION_STATES = ('reserved', 'confirmed', 'in_game', 'finished')
PROTECTED_FIELDS = {'state', 'date', 'amount_untaxed', 'amount_tax', 'amount_total', 'amount_paid',
                    'amount_balance', 'picking_id', 'return_picking_id', 'user_id',
                    'cancel_reason', 'cancelled_by', 'cancelled_at'}


class GrassSale(models.Model):
    """Venta de golosinas y bebidas. Al confirmar descuenta stock y registra el cobro."""
    _name = 'grass.sale'
    _description = 'Venta de productos'
    _inherit = ['mail.thread']
    _order = 'id desc'

    name = fields.Char(string='Venta', default='Nuevo', copy=False, readonly=True, index=True)
    state = fields.Selection([
        ('draft', 'Borrador'), ('confirmed', 'Confirmada'), ('cancelled', 'Anulada'),
    ], string='Estado', default='draft', required=True, index=True, tracking=True, copy=False)
    company_id = fields.Many2one(
        'res.company', string='Compañía', required=True, default=lambda self: self.env.company, index=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    user_id = fields.Many2one('res.users', string='Vendedor', default=lambda self: self.env.user,
                              copy=False, index=True)
    date = fields.Datetime(string='Fecha de venta', copy=False, index=True)
    date_label = fields.Char(string='Fecha (hora local)', compute='_compute_date_label', store=True)
    sale_date = fields.Date(string='Día (hora local)', compute='_compute_date_label', store=True, index=True)
    partner_id = fields.Many2one('res.partner', string='Cliente', index=True)
    reservation_id = fields.Many2one(
        'grass.reservation', string='Reserva', index=True, ondelete='restrict',
        domain=[('state', 'in', CHARGEABLE_RESERVATION_STATES)])
    payment_mode = fields.Selection([
        ('now', 'Pagar ahora'), ('reservation', 'Cargar a la reserva'),
    ], string='Forma de cobro', default='now', required=True)
    method_id = fields.Many2one('grass.payment.method', string='Método de pago')
    reference = fields.Char(string='N.º de operación')
    note = fields.Char(string='Nota')
    line_ids = fields.One2many('grass.sale.line', 'sale_id', string='Productos')
    amount_untaxed = fields.Monetary(string='Subtotal', compute='_compute_amounts', store=True)
    amount_tax = fields.Monetary(string='Impuesto', compute='_compute_amounts', store=True)
    amount_total = fields.Monetary(string='Total', compute='_compute_amounts', store=True, tracking=True)
    payment_ids = fields.One2many('grass.payment', 'sale_id', string='Pagos')
    amount_paid = fields.Monetary(string='Pagado', compute='_compute_paid', store=True)
    amount_balance = fields.Monetary(string='Saldo', compute='_compute_paid', store=True)
    picking_id = fields.Many2one('stock.picking', string='Salida de inventario', copy=False)
    return_picking_id = fields.Many2one('stock.picking', string='Devolución de inventario', copy=False)
    idempotency_key = fields.Char(copy=False, index=True)
    cancel_reason = fields.Char(string='Motivo de anulación', copy=False)
    cancelled_by = fields.Many2one('res.users', copy=False)
    cancelled_at = fields.Datetime(copy=False)

    _idempotency_uniq = models.Constraint(
        'UNIQUE(idempotency_key)', 'Esta venta ya fue registrada (clave de operación repetida).')

    # ------------------------------------------------------------------
    # Cálculos
    # ------------------------------------------------------------------
    @api.depends('line_ids.amount_untaxed', 'line_ids.amount_tax', 'line_ids.amount_total')
    def _compute_amounts(self):
        for sale in self:
            sale.amount_untaxed = sum(sale.line_ids.mapped('amount_untaxed'))
            sale.amount_tax = sum(sale.line_ids.mapped('amount_tax'))
            sale.amount_total = sum(sale.line_ids.mapped('amount_total'))

    @api.depends('payment_ids.amount', 'payment_ids.state', 'amount_total')
    def _compute_paid(self):
        for sale in self:
            paid = sum(sale.payment_ids.filtered(lambda p: p.state == 'posted').mapped('amount'))
            sale.amount_paid = paid
            sale.amount_balance = sale.amount_total - paid

    @api.depends('date', 'company_id.grass_timezone')
    def _compute_date_label(self):
        for sale in self:
            if sale.date:
                local = self.env['grass.reservation']._to_local(sale.date, sale.company_id)
                sale.date_label = local.strftime('%d/%m/%Y %H:%M')
                sale.sale_date = local.date()
            else:
                sale.date_label = ''
                sale.sale_date = False

    # ------------------------------------------------------------------
    # CRUD protegido
    # ------------------------------------------------------------------
    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not self.env.su:
                for field_name in PROTECTED_FIELDS:
                    vals.pop(field_name, None)
            if vals.get('reservation_id') and not vals.get('partner_id'):
                vals['partner_id'] = self.env['grass.reservation'].browse(vals['reservation_id']).partner_id.id
            if vals.get('name', 'Nuevo') == 'Nuevo':
                vals['name'] = self.env['ir.sequence'].next_by_code('grass.sale') or 'Nuevo'
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su:
            if PROTECTED_FIELDS & set(vals):
                raise AccessError(_("Esos campos solo los modifica el sistema."))
            if any(sale.state != 'draft' for sale in self):
                raise UserError(_("Una venta confirmada o anulada no puede modificarse."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_only_draft(self):
        if any(sale.state != 'draft' for sale in self):
            raise UserError(_("Solo se pueden eliminar ventas en borrador; las confirmadas se anulan."))

    @api.constrains('reservation_id', 'payment_mode', 'company_id')
    def _check_reservation_mode(self):
        for sale in self:
            if sale.payment_mode == 'reservation' and not sale.reservation_id:
                raise ValidationError(_("Para cargar la venta a una reserva debe seleccionar la reserva."))
            if sale.reservation_id and sale.reservation_id.company_id != sale.company_id:
                raise ValidationError(_("La reserva pertenece a otra compañía."))

    # ------------------------------------------------------------------
    # Inventario
    # ------------------------------------------------------------------
    def _require(self, group=GROUP_SALE):
        if not self.env.user.has_group(group):
            raise AccessError(_("No tiene permiso para realizar esta acción."))

    def _get_warehouse(self):
        self.ensure_one()
        warehouse = self.company_id.grass_warehouse_id or self.env['stock.warehouse'].sudo().search(
            [('company_id', '=', self.company_id.id)], limit=1)
        if not warehouse:
            raise UserError(_("No hay un almacén configurado para esta compañía."))
        return warehouse.sudo()

    def _check_stock(self):
        self.ensure_one()
        if self.company_id.grass_allow_negative_stock:
            return
        location = self._get_warehouse().lot_stock_id
        needed = {}
        for line in self.line_ids:
            if line.product_id.is_storable:
                needed[line.product_id] = needed.get(line.product_id, 0.0) + line.quantity
        for product, qty in needed.items():
            available = product.sudo().with_context(location=location.id).qty_available
            if float_compare(available, qty, precision_rounding=product.uom_id.rounding) < 0:
                raise UserError(_(
                    "Stock insuficiente de %(product)s: disponible %(available)s, solicitado %(qty)s.",
                    product=product.display_name, available=available, qty=qty))

    def _create_picking(self, direction='out'):
        """Movimiento de inventario estándar, validado automáticamente."""
        self.ensure_one()
        warehouse = self._get_warehouse()
        customers = self.env.ref('stock.stock_location_customers').sudo()
        picking_type = warehouse.out_type_id if direction == 'out' else warehouse.in_type_id
        source, dest = (warehouse.lot_stock_id, customers) if direction == 'out' \
            else (customers, warehouse.lot_stock_id)
        Move = self.env['stock.move']
        moves = []
        for line in self.line_ids.filtered(lambda l: l.product_id.is_storable):
            vals = {
                'product_id': line.product_id.id, 'product_uom_qty': line.quantity,
                'product_uom': line.product_id.uom_id.id,
                'location_id': source.id, 'location_dest_id': dest.id,
            }
            if 'name' in Move._fields:
                vals['name'] = line.product_id.display_name
            moves.append((0, 0, vals))
        if not moves:
            return self.env['stock.picking']
        origin = self.name if direction == 'out' else _("Anulación %s", self.name)
        picking = self.env['stock.picking'].sudo().create({
            'picking_type_id': picking_type.id, 'location_id': source.id, 'location_dest_id': dest.id,
            'origin': origin, 'move_ids': moves, 'company_id': self.company_id.id,
        })
        picking.action_confirm()
        picking.action_assign()
        for move in picking.move_ids:
            move.quantity = move.product_uom_qty
            move.picked = True
        result = picking.with_context(skip_backorder=True).button_validate()
        if result is not True:
            raise UserError(_("No se pudo validar automáticamente el movimiento de inventario %s.", picking.name))
        return picking

    # ------------------------------------------------------------------
    # Confirmación
    # ------------------------------------------------------------------
    def action_confirm(self):
        self._require()
        for sale in self:
            sale._confirm_one()
        return True

    def _confirm_one(self):
        self.ensure_one()
        self.env.cr.execute("SELECT pg_advisory_xact_lock(%s, %s)", (LOCK_NAMESPACE, self.id))
        self.invalidate_recordset()
        if self.state != 'draft':
            raise UserError(_("La venta %s ya fue procesada.", self.name))
        if not self.line_ids:
            raise UserError(_("Agregue al menos un producto."))
        company = self.company_id
        is_supervisor = self.env.user.has_group(GROUP_SUPERVISOR)
        for line in self.line_ids:
            if not line.product_id.grass_sellable:
                raise UserError(_("%s no está habilitado para la venta.", line.product_id.display_name))
            if not is_supervisor:
                if self.currency_id.compare_amounts(line.price_unit, line.product_id.lst_price) != 0:
                    raise AccessError(_("Solo un supervisor puede cambiar el precio de un producto."))
                if line.discount > company.grass_cashier_max_discount:
                    raise AccessError(_(
                        "Solo un supervisor puede aplicar descuentos de más de %s %%.",
                        company.grass_cashier_max_discount))
        if is_supervisor:
            for line in self.line_ids:
                if self.currency_id.compare_amounts(line.price_unit, line.product_id.lst_price) != 0 \
                        or line.discount > company.grass_cashier_max_discount:
                    self.env['grass.audit.log'].log('override', self, _(
                        "Venta %(sale)s: precio o descuento autorizado en %(product)s", sale=self.name,
                        product=line.product_id.display_name), details={
                            'Precio de lista': line.product_id.lst_price, 'Precio aplicado': line.price_unit,
                            'Descuento %': line.discount})
        self._check_stock()
        reservation = self.reservation_id
        if self.payment_mode == 'reservation':
            if reservation.state not in CHARGEABLE_RESERVATION_STATES:
                raise UserError(_("La reserva %s no admite consumos en su estado actual.", reservation.name))
        elif self.amount_total > 0 and not self.method_id:
            raise UserError(_("Seleccione el método de pago."))

        picking = self._create_picking('out')
        self.sudo().write({'state': 'confirmed', 'date': fields.Datetime.now(), 'picking_id': picking.id,
                           'user_id': self.env.user.id})
        if self.payment_mode == 'now' and self.amount_total > 0:
            self.env['grass.payment'].create({
                'sale_id': self.id, 'payment_type': 'sale', 'amount': self.amount_total,
                'method_id': self.method_id.id, 'reference': self.reference,
                'idempotency_key': 'sale-%s' % self.id,
            })
        self.message_post(body=_("Venta confirmada por %s.", self.env.user.name))

    # ------------------------------------------------------------------
    # Anulación (solo supervisor)
    # ------------------------------------------------------------------
    def action_cancel_sale(self, reason):
        self._require(GROUP_SUPERVISOR)
        reason = (reason or '').strip()
        if not reason:
            raise UserError(_("Indique el motivo de la anulación."))
        for sale in self:
            self.env.cr.execute("SELECT pg_advisory_xact_lock(%s, %s)", (LOCK_NAMESPACE, sale.id))
            sale.invalidate_recordset()
            if sale.state != 'confirmed':
                raise UserError(_("Solo se pueden anular ventas confirmadas."))
            reservation = sale.reservation_id
            if sale.payment_mode == 'reservation' and reservation and \
                    reservation.currency_id.compare_amounts(
                        reservation.amount_paid, reservation.amount_total - sale.amount_total) > 0:
                raise UserError(_(
                    "La reserva %s ya cobró este consumo. Anule primero el pago correspondiente.",
                    reservation.name))
            for payment in sale.payment_ids.filtered(lambda p: p.state == 'posted'):
                payment.action_cancel_payment(_("Venta %(name)s anulada: %(reason)s", name=sale.name, reason=reason))
            returned = sale._create_picking('in')
            sale.sudo().write({
                'state': 'cancelled', 'cancel_reason': reason, 'cancelled_by': self.env.user.id,
                'cancelled_at': fields.Datetime.now(), 'return_picking_id': returned.id})
            self.env['grass.audit.log'].log('sale_cancel', sale, _("Venta %s anulada", sale.name),
                                            details={'Motivo': reason, 'Importe': sale.amount_total})
            sale.sudo().message_post(body=_("Venta anulada por %(user)s. Motivo: %(reason)s",
                                            user=self.env.user.name, reason=reason))
        return True

    def action_open_cancel_wizard(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _('Anular venta'),
                'res_model': 'grass.sale.cancel.wizard', 'view_mode': 'form', 'target': 'new',
                'context': {'default_sale_id': self.id}}

    def action_print(self):
        action = self.env.ref('grass_management.action_report_grass_sale').report_action(self)
        action['close_on_report_download'] = True
        return action

    # ------------------------------------------------------------------
    # Punto de venta
    # ------------------------------------------------------------------
    @api.model
    def get_pos_data(self):
        self._require()
        company = self.env.company
        Reservation = self.env['grass.reservation']
        warehouse = self.new({'company_id': company.id})._get_warehouse()
        products = self.env['product.product'].search([
            ('grass_sellable', '=', True), ('company_id', 'in', [False, company.id])])
        rows, categories = [], {}
        for product in products.sudo().with_context(location=warehouse.lot_stock_id.id):
            storable = bool(product.is_storable)
            qty = product.qty_available if storable else 0.0
            status = 'ok'
            if storable and qty <= 0:
                status = 'out'
            elif storable and qty <= product.grass_min_stock:
                status = 'low'
            categories[product.categ_id.id] = product.categ_id.name
            rows.append({'id': product.id, 'name': product.display_name, 'code': product.default_code or '',
                         'price': product.lst_price, 'categ_id': product.categ_id.id, 'qty': qty,
                         'storable': storable, 'min_stock': product.grass_min_stock, 'status': status})
        now = fields.Datetime.now()
        today = Reservation._to_local(now, company).date()
        reservations = Reservation.search([
            '|', ('state', '=', 'in_game'),
            '&', ('state', 'in', ('reserved', 'confirmed', 'finished')), ('reservation_date', '=', today)])
        state_labels = dict(Reservation._fields['state'].selection)
        currency = company.currency_id
        return {
            'categories': [{'id': cid, 'name': name} for cid, name in sorted(categories.items(), key=lambda i: i[1])],
            'products': rows,
            'methods': [{'id': m.id, 'name': m.name, 'requires_reference': m.requires_reference}
                        for m in self.env['grass.payment.method'].search(
                            [('company_id', 'in', [False, company.id])])],
            'reservations': [{
                'id': r.id, 'partner_id': r.partner_id.id, 'partner': r.partner_id.name,
                'label': "%s · %s · %s (%s)" % (r.name, r.partner_id.name, r.court_id.name, state_labels[r.state]),
            } for r in reservations],
            'currency': {'symbol': currency.symbol, 'position': currency.position,
                         'decimals': currency.decimal_places},
            'tax': {'rate': company.grass_tax_rate, 'included': company.grass_prices_include_tax},
            'max_discount': 100.0 if self.env.user.has_group(GROUP_SUPERVISOR) else company.grass_cashier_max_discount,
            'allow_negative': company.grass_allow_negative_stock,
            'cash': self.env['grass.cash.session'].get_cash_status(),
        }

    @api.model
    def pos_checkout(self, payload):
        """Crea y confirma la venta en una sola operación. Los precios SIEMPRE salen del servidor."""
        self._require()
        key = payload.get('idempotency_key')
        if key:
            existing = self.search([('idempotency_key', '=', key)], limit=1)
            if existing:
                return existing._pos_result()
        if not payload.get('lines'):
            raise UserError(_("El carrito está vacío."))
        try:
            discount = float(payload.get('discount') or 0.0)
        except (TypeError, ValueError):
            raise UserError(_("Descuento inválido."))
        lines = []
        for item in payload['lines']:
            try:
                product_id, qty = int(item['product_id']), float(item['qty'])
            except (KeyError, TypeError, ValueError):
                raise UserError(_("Línea de venta inválida."))
            if qty <= 0 or not self.env['product.product'].browse(product_id).exists():
                raise UserError(_("Línea de venta inválida."))
            lines.append((0, 0, {'product_id': product_id, 'quantity': qty, 'discount': discount}))
        sale = self.create({
            'partner_id': payload.get('partner_id') or False,
            'reservation_id': payload.get('reservation_id') or False,
            'payment_mode': payload.get('payment_mode') or 'now',
            'method_id': payload.get('method_id') or False,
            'reference': payload.get('reference') or False,
            'idempotency_key': key or False,
            'line_ids': lines,
        })
        sale.action_confirm()
        return sale._pos_result()

    def _pos_result(self):
        self.ensure_one()
        return {'sale_id': self.id, 'name': self.name, 'amount_total': self.amount_total,
                'amount_total_label': self.currency_id.format(self.amount_total),
                'payment_mode': self.payment_mode}
