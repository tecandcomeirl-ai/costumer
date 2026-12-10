from odoo import fields, models


class GrassPaymentCancelWizard(models.TransientModel):
    _name = 'grass.payment.cancel.wizard'
    _description = 'Anular pago'

    payment_id = fields.Many2one('grass.payment', string='Pago', required=True)
    reason = fields.Char(string='Motivo de la anulación', required=True)

    def action_confirm(self):
        self.payment_id.action_cancel_payment(self.reason)
        return {'type': 'ir.actions.act_window_close'}
