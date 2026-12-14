from odoo import fields, models


class LotteryTicketCancelWizard(models.TransientModel):
    _name = 'lottery.ticket.cancel.wizard'
    _description = 'Anular ticket de sorteo'

    reason = fields.Char(string='Motivo', required=True)

    def action_confirm(self):
        tickets = self.env['lottery.ticket'].browse(self.env.context.get('active_ids', []))
        tickets.action_cancel(self.reason)
        return {'type': 'ir.actions.act_window_close'}
