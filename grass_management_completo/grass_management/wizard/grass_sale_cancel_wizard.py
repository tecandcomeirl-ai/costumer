from odoo import fields, models


class GrassSaleCancelWizard(models.TransientModel):
    _name = 'grass.sale.cancel.wizard'
    _description = 'Anular venta'

    sale_id = fields.Many2one('grass.sale', string='Venta', required=True)
    reason = fields.Char(string='Motivo de la anulación', required=True)

    def action_confirm(self):
        self.sale_id.action_cancel_sale(self.reason)
        return {'type': 'ir.actions.act_window_close'}
