from odoo import fields, models


class GrassCashMoveCancelWizard(models.TransientModel):
    _name = 'grass.cash.move.cancel.wizard'
    _description = 'Anular movimiento de caja'

    move_id = fields.Many2one('grass.cash.move', string='Movimiento', required=True)
    reason = fields.Char(string='Motivo de la anulación', required=True)

    def action_confirm(self):
        self.move_id.action_cancel_move(self.reason)
        return {'type': 'ir.actions.act_window_close'}
