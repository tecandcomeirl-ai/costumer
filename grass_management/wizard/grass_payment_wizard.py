import uuid

from odoo import api, fields, models, _
from odoo.exceptions import UserError


class GrassPaymentWizard(models.TransientModel):
    _name = 'grass.payment.wizard'
    _description = 'Registrar pago de reserva'

    reservation_id = fields.Many2one('grass.reservation', string='Reserva', required=True)
    partner_id = fields.Many2one(related='reservation_id.partner_id')
    currency_id = fields.Many2one(related='reservation_id.currency_id')
    amount_total = fields.Monetary(related='reservation_id.amount_total')
    amount_paid = fields.Monetary(related='reservation_id.amount_paid')
    amount_balance = fields.Monetary(related='reservation_id.amount_balance')

    payment_type = fields.Selection([
        ('advance', 'Adelanto'),
        ('balance', 'Saldo / cobro final'),
        ('extra_time', 'Tiempo extra'),
    ], string='Tipo', compute='_compute_defaults', store=True, readonly=False, required=True, precompute=True)
    amount = fields.Monetary(
        string='Importe a cobrar', compute='_compute_defaults', store=True, readonly=False, required=True, precompute=True)
    method_id = fields.Many2one(
        'grass.payment.method', string='Método de pago', required=True,
        default=lambda self: self.env['grass.payment.method'].search(
            [('method_type', '=', 'cash')], limit=1))
    requires_reference = fields.Boolean(related='method_id.requires_reference')
    reference = fields.Char(string='N.º de operación')
    note = fields.Char(string='Nota')
    idempotency_key = fields.Char(default=lambda self: uuid.uuid4().hex)

    @api.depends('reservation_id')
    def _compute_defaults(self):
        for wiz in self:
            reservation = wiz.reservation_id
            wiz.amount = reservation.amount_balance if reservation else 0.0
            wiz.payment_type = 'advance' if reservation.state in ('quote', 'reserved', 'confirmed') else 'balance'

    def _create_payment(self):
        self.ensure_one()
        reservation = self.reservation_id
        if self.amount <= 0:
            raise UserError(_("El importe debe ser mayor que cero."))
        if reservation.currency_id.compare_amounts(self.amount, reservation.amount_balance) > 0:
            raise UserError(_(
                "El importe supera el saldo pendiente (%s).", reservation.currency_id.format(reservation.amount_balance)))
        return reservation._register_payment({
            'amount': self.amount, 'method_id': self.method_id.id, 'reference': self.reference,
            'payment_type': self.payment_type, 'note': self.note,
            'idempotency_key': self.idempotency_key,
        })

    def action_confirm(self):
        self._create_payment()
        return {'type': 'ir.actions.act_window_close'}

    def action_confirm_print(self):
        return self._create_payment().action_print()
