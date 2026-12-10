from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError, ValidationError

GROUP_SUPERVISOR = 'grass_management.group_grass_supervisor'
SERVER_FIELDS = ('state', 'date', 'user_id', 'cancel_reason', 'cancelled_by', 'cancelled_at')


class GrassCashMove(models.Model):
    """Ingreso o egreso de efectivo ajeno a los cobros (otros ingresos, compras, devoluciones…)."""
    _name = 'grass.cash.move'
    _description = 'Movimiento de caja'
    _order = 'date desc, id desc'

    name = fields.Char(string='Movimiento', default='Nuevo', copy=False, readonly=True, index=True)
    session_id = fields.Many2one('grass.cash.session', string='Caja', required=True, index=True, ondelete='restrict')
    company_id = fields.Many2one(related='session_id.company_id', store=True, index=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    move_type = fields.Selection([('income', 'Ingreso'), ('expense', 'Egreso')], string='Tipo', required=True)
    category = fields.Selection([
        ('other_income', 'Otros ingresos'),
        ('purchase', 'Compra de mercadería'),
        ('service', 'Servicios'),
        ('salary', 'Pago de personal'),
        ('refund', 'Devolución al cliente'),
        ('other_expense', 'Otros egresos'),
    ], string='Categoría', required=True)
    concept = fields.Char(string='Concepto', required=True)
    amount = fields.Monetary(string='Importe', required=True)
    date = fields.Datetime(string='Fecha y hora', default=fields.Datetime.now, readonly=True, copy=False)
    user_id = fields.Many2one('res.users', string='Registrado por', default=lambda self: self.env.user,
                              readonly=True, copy=False)
    move_date = fields.Date(string='Día (hora local)', compute='_compute_move_date', store=True, index=True)
    state = fields.Selection([('posted', 'Registrado'), ('cancelled', 'Anulado')], string='Estado',
                             default='posted', required=True, index=True, copy=False)
    cancel_reason = fields.Char(string='Motivo de anulación', copy=False)
    cancelled_by = fields.Many2one('res.users', copy=False)
    cancelled_at = fields.Datetime(copy=False)

    _amount_positive = models.Constraint('CHECK(amount > 0)', 'El importe debe ser mayor que cero.')

    @api.depends('date', 'company_id.grass_timezone')
    def _compute_move_date(self):
        for move in self:
            move.move_date = self.env['grass.reservation']._to_local(
                move.date, move.company_id).date() if move.date else False

    @api.constrains('category', 'move_type')
    def _check_category(self):
        income = {'other_income'}
        for move in self:
            if (move.move_type == 'income') != (move.category in income):
                raise ValidationError(_("La categoría no corresponde al tipo de movimiento."))

    @api.model_create_multi
    def create(self, vals_list):
        Session = self.env['grass.cash.session']
        for vals in vals_list:
            if (vals.get('amount') or 0.0) <= 0:
                raise ValidationError(_("El importe debe ser mayor que cero."))
            if not self.env.su:
                for field_name in SERVER_FIELDS:
                    vals.pop(field_name, None)
            if not vals.get('session_id'):
                session = Session.sudo().search([('company_id', '=', self.env.company.id), ('state', '=', 'open')], limit=1)
                if not session:
                    raise UserError(_("No hay una caja abierta. Ábrala antes de registrar movimientos."))
                vals['session_id'] = session.id
            if vals.get('name', 'Nuevo') == 'Nuevo':
                vals['name'] = self.env['ir.sequence'].next_by_code('grass.cash.move') or 'Nuevo'
        for session_id in sorted({v['session_id'] for v in vals_list}):
            self.env.cr.execute("SELECT pg_advisory_xact_lock(%s, %s)", (7307, session_id))
        moves = super().create(vals_list)
        for move in moves:
            session = move.session_id.sudo()
            session.invalidate_recordset()
            if session.state != 'open':
                raise UserError(_("La caja %s ya está cerrada.", session.name))
            if move.move_type == 'expense' and session.currency_id.compare_amounts(session.expected_cash, 0) < 0:
                raise ValidationError(_(
                    "El egreso supera el efectivo disponible en la caja (%s).",
                    session.currency_id.format(session.expected_cash + move.amount)))
        return moves

    def write(self, vals):
        if not self.env.su:
            raise AccessError(_("Los movimientos de caja no se modifican; anúlelos y registre uno nuevo."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_never(self):
        raise UserError(_("Los movimientos de caja no pueden eliminarse; solo anularse."))

    def action_open_cancel_wizard(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _('Anular movimiento'),
                'res_model': 'grass.cash.move.cancel.wizard', 'view_mode': 'form', 'target': 'new',
                'context': {'default_move_id': self.id}}

    def action_cancel_move(self, reason):
        if not self.env.user.has_group(GROUP_SUPERVISOR):
            raise AccessError(_("Solo un supervisor puede anular movimientos de caja."))
        reason = (reason or '').strip()
        if not reason:
            raise UserError(_("Indique el motivo de la anulación."))
        for move in self:
            if move.state != 'posted':
                raise UserError(_("El movimiento %s ya está anulado.", move.name))
            if move.session_id.state != 'open':
                raise UserError(_("La caja ya está cerrada: no se pueden anular sus movimientos."))
            if move.move_type == 'income' and move.session_id.currency_id.compare_amounts(
                    move.session_id.expected_cash - move.amount, 0) < 0:
                raise UserError(_("Anular este ingreso dejaría la caja con efectivo negativo."))
        self.sudo().write({'state': 'cancelled', 'cancel_reason': reason,
                           'cancelled_by': self.env.user.id, 'cancelled_at': fields.Datetime.now()})
        for move in self:
            self.env['grass.audit.log'].log('cash_move_cancel', move, _("Movimiento de caja %s anulado", move.name),
                details={'Motivo': reason, 'Importe': move.amount})
        return True
