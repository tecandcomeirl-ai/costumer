from datetime import timedelta
from odoo import models, fields, api

class PosOrder(models.Model):
    _inherit = 'pos.order'

    lottery_ticket_id = fields.Many2one('lottery.ticket', string='Ticket de Sorteo', readonly=True)
    lottery_ticket_code = fields.Char(related='lottery_ticket_id.name', string='Código Ticket', readonly=True)
    lottery_ticket_qr = fields.Binary(related='lottery_ticket_id.qr_image', string='QR Ticket', readonly=True)

    @api.model
    def _process_order(self, order, draft, existing_order):
        order_id = super()._process_order(order, draft, existing_order)
        pos_order = self.browse(order_id)
        campaigns = self.env['lottery.campaign'].search([
            ('state', '=', 'running'),
            ('active', '=', True),
        ])
        for campaign in campaigns:
            matched = campaign.product_ids & pos_order.lines.mapped('product_id')
            if matched:
                deadline = None
                if campaign.draw_date:
                    deadline = campaign.draw_date + timedelta(days=campaign.claim_deadline_days)
                ticket = self.env['lottery.ticket'].create({
                    'campaign_id': campaign.id,
                    'partner_id': pos_order.partner_id.id if pos_order.partner_id else False,
                    'pos_order_id': pos_order.id,
                    'claim_deadline': deadline,
                })
                pos_order.lottery_ticket_id = ticket.id
                break
        return order_id
