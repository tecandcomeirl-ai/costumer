import logging

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError

_logger = logging.getLogger(__name__)

GROUP_CASHIER = 'grass_management.group_grass_cashier'
LOCK_NAMESPACE = 7306
METHOD_TYPES = ('cash', 'yape', 'plin', 'transfer', 'card', 'other')
PROTECTED_FIELDS = {'state', 'closed_at', 'closed_by', 'counted_cash', 'close_notes', 'user_id',
                    'opened_at', 'company_id', 'opening_balance'}


class GrassCashCountLine(models.Model):
    """Línea del arqueo: cuántos billetes o monedas de cada denominación había al cerrar."""
    _name = 'grass.cash.count.line'
    _description = 'Arqueo de efectivo'
    _order = 'value desc'

    session_id = fields.Many2one('grass.cash.session', required=True, index=True, ondelete='restrict')
    company_id = fields.Many2one(related='session_id.company_id', store=True, index=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    value = fields.Float(string='Denominación', required=True, digits=(8, 2))
    quantity = fields.Integer(string='Cantidad', required=True)
    subtotal = fields.Monetary(string='Subtotal', compute='_compute_subtotal', store=True)

    @api.depends('value', 'quantity')
    def _compute_subtotal(self):
        for line in self:
            line.subtotal = line.value * line.quantity


class GrassCashSession(models.Model):
    """Caja del establecimiento. Hay una sola abierta a la vez por compañía (caja compartida)."""
    _name = 'grass.cash.session'
    _description = 'Sesión de caja'
    _inherit = ['mail.thread']
    _order = 'id desc'

    name = fields.Char(string='Caja', default='Nuevo', copy=False, readonly=True, index=True)
    company_id = fields.Many2one('res.company', string='Compañía', required=True,
                                 default=lambda self: self.env.company, index=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    user_id = fields.Many2one('res.users', string='Abierta por', default=lambda self: self.env.user,
                              readonly=True, copy=False)
    state = fields.Selection([('open', 'Abierta'), ('closed', 'Cerrada')], string='Estado',
                             default='open', required=True, index=True, tracking=True, copy=False)
    opened_at = fields.Datetime(string='Apertura', default=fields.Datetime.now, readonly=True, copy=False)
    closed_at = fields.Datetime(string='Cierre', readonly=True, copy=False)
    closed_by = fields.Many2one('res.users', string='Cerrada por', readonly=True, copy=False)
    opened_label = fields.Char(compute='_compute_labels')
    closed_label = fields.Char(compute='_compute_labels')

    opening_balance = fields.Monetary(
        string='Saldo inicial', required=True, default=lambda self: self._default_opening_balance())
    notes = fields.Text(string='Observaciones')
    close_notes = fields.Text(string='Motivo de la diferencia / notas de cierre', readonly=True)

    payment_ids = fields.One2many('grass.payment', 'cash_session_id', string='Cobros')
    move_ids = fields.One2many('grass.cash.move', 'session_id', string='Movimientos')
    count_line_ids = fields.One2many('grass.cash.count.line', 'session_id', string='Arqueo')

    amount_cash = fields.Monetary(string='Efectivo', compute='_compute_totals', store=True)
    amount_yape = fields.Monetary(string='Yape', compute='_compute_totals', store=True)
    amount_plin = fields.Monetary(string='Plin', compute='_compute_totals', store=True)
    amount_transfer = fields.Monetary(string='Transferencias', compute='_compute_totals', store=True)
    amount_card = fields.Monetary(string='Tarjetas', compute='_compute_totals', store=True)
    amount_other = fields.Monetary(string='Otros', compute='_compute_totals', store=True)
    amount_collected = fields.Monetary(string='Total cobrado', compute='_compute_totals', store=True)
    amount_rentals = fields.Monetary(string='Cobros de reservas', compute='_compute_totals', store=True)
    amount_sales = fields.Monetary(string='Ventas directas de productos', compute='_compute_totals', store=True)
    amount_income = fields.Monetary(string='Otros ingresos', compute='_compute_totals', store=True)
    amount_expense = fields.Monetary(string='Egresos', compute='_compute_totals', store=True)
    expected_cash = fields.Monetary(string='Efectivo esperado', compute='_compute_totals', store=True)
    counted_cash = fields.Monetary(string='Efectivo contado', readonly=True, copy=False)
    difference = fields.Monetary(string='Diferencia', compute='_compute_difference', store=True)

    def init(self):
        super().init()
        self.env.cr.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS grass_cash_session_one_open_uniq
            ON grass_cash_session (company_id) WHERE state = 'open'""")

    # ------------------------------------------------------------------
    # Cálculos
    # ------------------------------------------------------------------
    @api.model
    def _default_opening_balance(self):
        last = self.sudo().search([('company_id', '=', self.env.company.id), ('state', '=', 'closed')],
                                  order='closed_at desc, id desc', limit=1)
        return last.counted_cash if last else 0.0

    @api.depends('opened_at', 'closed_at', 'company_id.grass_timezone')
    def _compute_labels(self):
        Reservation = self.env['grass.reservation']
        for session in self:
            session.opened_label = Reservation._to_local(session.opened_at, session.company_id).strftime(
                '%d/%m/%Y %H:%M') if session.opened_at else ''
            session.closed_label = Reservation._to_local(session.closed_at, session.company_id).strftime(
                '%d/%m/%Y %H:%M') if session.closed_at else ''

    @api.depends('opening_balance', 'payment_ids.amount', 'payment_ids.state', 'payment_ids.method_type',
                 'payment_ids.reservation_id', 'payment_ids.sale_id',
                 'move_ids.amount', 'move_ids.state', 'move_ids.move_type')
    def _compute_totals(self):
        for session in self:
            posted = session.payment_ids.filtered(lambda p: p.state == 'posted')
            by_type = dict.fromkeys(METHOD_TYPES, 0.0)
            for payment in posted:
                by_type[payment.method_type or 'other'] += payment.amount
            moves = session.move_ids.filtered(lambda m: m.state == 'posted')
            session.amount_cash = by_type['cash']
            session.amount_yape = by_type['yape']
            session.amount_plin = by_type['plin']
            session.amount_transfer = by_type['transfer']
            session.amount_card = by_type['card']
            session.amount_other = by_type['other']
            session.amount_collected = sum(posted.mapped('amount'))
            session.amount_rentals = sum(posted.filtered('reservation_id').mapped('amount'))
            session.amount_sales = sum(posted.filtered('sale_id').mapped('amount'))
            session.amount_income = sum(moves.filtered(lambda m: m.move_type == 'income').mapped('amount'))
            session.amount_expense = sum(moves.filtered(lambda m: m.move_type == 'expense').mapped('amount'))
            session.expected_cash = (session.opening_balance + by_type['cash']
                                     + session.amount_income - session.amount_expense)

    @api.depends('state', 'counted_cash', 'expected_cash')
    def _compute_difference(self):
        for session in self:
            session.difference = session.counted_cash - session.expected_cash if session.state == 'closed' else 0.0

    # ------------------------------------------------------------------
    # CRUD protegido
    # ------------------------------------------------------------------
    def _require(self):
        if not self.env.user.has_group(GROUP_CASHIER):
            raise AccessError(_("Solo un cajero o superior puede operar la caja."))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            self._require()
        for vals in vals_list:
            if not self.env.su:
                for field_name in PROTECTED_FIELDS - {'opening_balance'}:
                    vals.pop(field_name, None)
            if (vals.get('opening_balance') or 0.0) < 0:
                raise UserError(_("El saldo inicial no puede ser negativo."))
            company_id = vals.get('company_id') or self.env.company.id
            self.env.cr.execute("SELECT pg_advisory_xact_lock(%s, %s)", (LOCK_NAMESPACE, company_id))
            existing = self.sudo().search([('company_id', '=', company_id), ('state', '=', 'open')], limit=1)
            if existing:
                raise UserError(_("Ya hay una caja abierta (%s). Ciérrela antes de abrir otra.", existing.name))
            if vals.get('name', 'Nuevo') == 'Nuevo':
                vals['name'] = self.env['ir.sequence'].next_by_code('grass.cash.session') or 'Nuevo'
        sessions = super().create(vals_list)
        for session in sessions:
            self.env['grass.audit.log'].log('cash_open', session, _("Caja %s abierta", session.name),
                details={'Saldo inicial': session.opening_balance})
            session.message_post(body=_("Caja abierta por %(user)s con saldo inicial %(amount)s.",
                                        user=self.env.user.name,
                                        amount=session.currency_id.format(session.opening_balance)))
        return sessions

    def write(self, vals):
        if not self.env.su:
            if set(vals) - {'notes'}:
                raise AccessError(_("La caja solo se modifica con las acciones de apertura y cierre."))
            if any(session.state == 'closed' for session in self):
                raise UserError(_("Una caja cerrada no puede modificarse."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_never(self):
        raise UserError(_("Las cajas no pueden eliminarse."))

    # ------------------------------------------------------------------
    # Acciones
    # ------------------------------------------------------------------
    @api.model
    def get_cash_status(self):
        company = self.env.company
        session = self.sudo().search([('company_id', '=', company.id), ('state', '=', 'open')], limit=1)
        return {'open': bool(session), 'name': session.name or '',
                'required': company.grass_require_cash_session,
                'can_open': self.env.user.has_group(GROUP_CASHIER)}

    @api.model
    def action_open_cash(self):
        """Abre el formulario de apertura (guardar = abrir la caja)."""
        self._require()
        return {'type': 'ir.actions.act_window', 'name': _('Abrir caja'), 'res_model': 'grass.cash.session',
                'view_mode': 'form', 'views': [[False, 'form']], 'target': 'current'}

    def action_new_move(self, move_type):
        self.ensure_one()
        if self.state != 'open':
            raise UserError(_("La caja está cerrada."))
        return {'type': 'ir.actions.act_window',
                'name': _('Registrar ingreso') if move_type == 'income' else _('Registrar egreso'),
                'res_model': 'grass.cash.move', 'view_mode': 'form', 'views': [[False, 'form']], 'target': 'new',
                'context': {'default_session_id': self.id, 'default_move_type': move_type,
                            'default_category': 'other_income' if move_type == 'income' else 'purchase'}}

    def action_new_income(self):
        return self.action_new_move('income')

    def action_new_expense(self):
        return self.action_new_move('expense')

    def action_open_close_wizard(self):
        self.ensure_one()
        self._require()
        if self.state != 'open':
            raise UserError(_("La caja ya está cerrada."))
        return {'type': 'ir.actions.act_window', 'name': _('Cerrar caja'), 'res_model': 'grass.cash.close.wizard',
                'view_mode': 'form', 'target': 'new', 'context': {'default_session_id': self.id}}

    def action_close(self, counted_cash, notes=None, lines=None):
        """Cierra la caja con el efectivo contado. ``lines`` = [(denominación, cantidad)]."""
        self.ensure_one()
        self._require()
        self.env.cr.execute("SELECT pg_advisory_xact_lock(%s, %s)", (LOCK_NAMESPACE, self.company_id.id))
        self.invalidate_recordset()
        session = self.sudo()
        if session.state != 'open':
            raise UserError(_("La caja %s ya está cerrada.", session.name))
        currency = session.currency_id
        counted_cash = currency.round(float(counted_cash or 0.0))
        if counted_cash < 0:
            raise UserError(_("El efectivo contado no puede ser negativo."))
        lines = [(float(v), int(q)) for v, q in (lines or []) if int(q) > 0]
        if lines and currency.compare_amounts(sum(v * q for v, q in lines), counted_cash) != 0:
            raise UserError(_("El efectivo contado no coincide con el desglose por denominaciones."))
        difference = counted_cash - session.expected_cash
        notes = (notes or '').strip()
        if not currency.is_zero(difference) and not notes:
            raise UserError(_("Hay una diferencia de %s: indique el motivo.", currency.format(difference)))
        session.write({'state': 'closed', 'closed_at': fields.Datetime.now(), 'closed_by': self.env.user.id,
                       'counted_cash': counted_cash, 'close_notes': notes or False})
        for value, quantity in lines:
            self.env['grass.cash.count.line'].sudo().create(
                {'session_id': session.id, 'value': value, 'quantity': quantity})
        self.env['grass.audit.log'].log('cash_close', session, _("Caja %s cerrada", session.name),
            details={'Esperado': session.expected_cash, 'Contado': counted_cash, 'Diferencia': difference,
                     'Motivo': notes})
        session.message_post(body=_(
            "Caja cerrada por %(user)s. Esperado %(expected)s, contado %(counted)s, diferencia %(diff)s.",
            user=self.env.user.name, expected=currency.format(session.expected_cash),
            counted=currency.format(counted_cash), diff=currency.format(difference)))
        return {'session_id': session.id, 'difference': difference, 'difference_label': currency.format(difference)}

    def action_print(self):
        return self.env.ref('grass_management.action_report_grass_cash_session').report_action(self)
