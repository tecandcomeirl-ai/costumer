import logging

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError, ValidationError

_logger = logging.getLogger(__name__)

PAYABLE_STATES = ('reserved', 'confirmed', 'in_game', 'finished')
LOCK_NAMESPACE = 7303
GROUP_SUPERVISOR = 'grass_management.group_grass_supervisor'
# Campos que el usuario nunca puede fijar al crear un pago
SERVER_FIELDS = ('state', 'date', 'user_id', 'cancel_reason', 'cancelled_by', 'cancelled_at', 'balance_after')


class GrassPayment(models.Model):
    """Pago vinculado a una reserva. Inmutable: solo puede anularse (con motivo) un supervisor."""
    _name = 'grass.payment'
    _description = 'Pago'
    _inherit = ['mail.thread']
    _order = 'date desc, id desc'

    name = fields.Char(string='Comprobante', default='Nuevo', copy=False, readonly=True, index=True)
    reservation_id = fields.Many2one(
        'grass.reservation', string='Reserva', required=True, index=True, ondelete='restrict')
    partner_id = fields.Many2one(related='reservation_id.partner_id', store=True, index=True)
    court_id = fields.Many2one(related='reservation_id.court_id', store=True)
    company_id = fields.Many2one(related='reservation_id.company_id', store=True, index=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    payment_type = fields.Selection([
        ('advance', 'Adelanto'),
        ('balance', 'Saldo / cobro final'),
        ('extra_time', 'Tiempo extra'),
    ], string='Tipo', required=True, default='balance')
    amount = fields.Monetary(string='Importe', required=True, tracking=True)
    method_id = fields.Many2one(
        'grass.payment.method', string='Método de pago', required=True, ondelete='restrict')
    method_type = fields.Selection(related='method_id.method_type', store=True)
    reference = fields.Char(string='Referencia / N.º de operación')
    note = fields.Char(string='Nota')
    date = fields.Datetime(string='Fecha y hora', required=True, default=fields.Datetime.now,
                           copy=False, index=True, readonly=True)
    date_label = fields.Char(string='Fecha (hora local)', compute='_compute_date_label')
    payment_date = fields.Date(string='Día (hora local)', compute='_compute_date_label', store=True, index=True)
    user_id = fields.Many2one('res.users', string='Cobrado por', default=lambda self: self.env.user,
                              copy=False, readonly=True)
    state = fields.Selection([('posted', 'Registrado'), ('cancelled', 'Anulado')],
                             string='Estado', default='posted', required=True, index=True,
                             tracking=True, copy=False)
    cancel_reason = fields.Char(string='Motivo de anulación', copy=False)
    cancelled_by = fields.Many2one('res.users', string='Anulado por', copy=False)
    cancelled_at = fields.Datetime(string='Anulado el', copy=False)
    idempotency_key = fields.Char(copy=False, index=True)
    balance_after = fields.Monetary(string='Saldo tras el pago', copy=False)

    _amount_positive = models.Constraint('CHECK(amount > 0)', 'El importe del pago debe ser mayor que cero.')
    _idempotency_uniq = models.Constraint(
        'UNIQUE(idempotency_key)', 'Este pago ya fue registrado (clave de operación repetida).')

    def init(self):
        super().init()
        # Un mismo N.º de operación (Yape, Plin, transferencia…) no puede cobrarse dos veces.
        self.env.cr.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS grass_payment_method_reference_uniq
            ON grass_payment (method_id, reference)
            WHERE state = 'posted' AND reference IS NOT NULL AND reference <> ''""")

    @api.depends('date', 'company_id.grass_timezone')
    def _compute_date_label(self):
        for pay in self:
            if pay.date:
                local = self.env['grass.reservation']._to_local(pay.date, pay.company_id)
                pay.date_label = local.strftime('%d/%m/%Y %H:%M')
                pay.payment_date = local.date()
            else:
                pay.date_label = ''
                pay.payment_date = False

    # ------------------------------------------------------------------
    # Validaciones
    # ------------------------------------------------------------------
    @api.constrains('amount', 'reservation_id', 'state')
    def _check_against_reservation(self):
        for pay in self.filtered(lambda p: p.state == 'posted'):
            reservation = pay.reservation_id
            if reservation.state not in PAYABLE_STATES:
                raise ValidationError(_(
                    "No se pueden registrar pagos en la reserva %s mientras esté en estado '%s'. "
                    "Resérvela o confírmela primero.",
                    reservation.name, dict(reservation._fields['state'].selection)[reservation.state]))
            rows = self.sudo()._read_group(
                [('reservation_id', '=', reservation.id), ('state', '=', 'posted')], [], ['amount:sum'])
            paid = rows[0][0] if rows else 0.0
            if reservation.currency_id.compare_amounts(paid, reservation.amount_total) > 0:
                raise ValidationError(_(
                    "El pago excede el saldo pendiente de la reserva %(name)s (total %(total)s, ya cobrado %(paid)s).",
                    name=reservation.name,
                    total=reservation.currency_id.format(reservation.amount_total),
                    paid=reservation.currency_id.format(paid - pay.amount)))

    @api.constrains('reference', 'method_id', 'state')
    def _check_reference(self):
        for pay in self.filtered(lambda p: p.state == 'posted'):
            if pay.method_id.requires_reference and not (pay.reference or '').strip():
                raise ValidationError(_("El método %s requiere el número de operación.", pay.method_id.name))
            if pay.reference and self.sudo().search_count([
                    ('id', '!=', pay.id), ('state', '=', 'posted'),
                    ('method_id', '=', pay.method_id.id), ('reference', '=', pay.reference)]):
                raise ValidationError(_(
                    "El número de operación %(ref)s ya fue registrado con %(method)s.",
                    ref=pay.reference, method=pay.method_id.name))

    # ------------------------------------------------------------------
    # CRUD protegido
    # ------------------------------------------------------------------
    @api.model_create_multi
    def create(self, vals_list):
        privileged = self.env.su
        for vals in vals_list:
            if (vals.get('amount') or 0.0) <= 0:
                raise ValidationError(_("El importe del pago debe ser mayor que cero."))
            if not privileged:
                for field_name in SERVER_FIELDS:
                    vals.pop(field_name, None)
            if vals.get('reference'):
                vals['reference'] = vals['reference'].strip().upper()
            if not privileged or vals.get('name', 'Nuevo') == 'Nuevo':
                vals['name'] = self.env['ir.sequence'].next_by_code('grass.payment') or 'Nuevo'
        for reservation_id in sorted({v['reservation_id'] for v in vals_list if v.get('reservation_id')}):
            self.env.cr.execute("SELECT pg_advisory_xact_lock(%s, %s)", (LOCK_NAMESPACE, reservation_id))
        payments = super().create(vals_list)
        for pay in payments:
            pay.sudo().balance_after = pay.reservation_id.amount_balance
        return payments

    def write(self, vals):
        if not self.env.su:
            raise AccessError(_("Los pagos no pueden modificarse. Anule el pago y registre uno nuevo."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_never(self):
        raise UserError(_("Los pagos no pueden eliminarse; solo anularse."))

    # ------------------------------------------------------------------
    # Acciones
    # ------------------------------------------------------------------
    def action_cancel_payment(self, reason):
        if not self.env.user.has_group(GROUP_SUPERVISOR):
            raise AccessError(_("Solo un supervisor puede anular pagos."))
        reason = (reason or '').strip()
        if not reason:
            raise UserError(_("Indique el motivo de la anulación."))
        for pay in self:
            if pay.state != 'posted':
                raise UserError(_("El pago %s ya está anulado.", pay.name))
        self.sudo().write({'state': 'cancelled', 'cancel_reason': reason,
                           'cancelled_by': self.env.user.id, 'cancelled_at': fields.Datetime.now()})
        for pay in self:
            pay.sudo().message_post(body=_("Pago anulado por %(user)s. Motivo: %(reason)s",
                                           user=self.env.user.name, reason=reason))
        return True

    def action_open_cancel_wizard(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': _('Anular pago'),
                'res_model': 'grass.payment.cancel.wizard', 'view_mode': 'form', 'target': 'new',
                'context': {'default_payment_id': self.id}}

    def action_print(self):
        action = self.env.ref('grass_management.action_report_grass_payment').report_action(self)
        action['close_on_report_download'] = True
        return action
