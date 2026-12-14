from odoo import api, fields, models


class LotteryPrize(models.Model):
    _name = 'lottery.prize'
    _description = 'Premio de Sorteo'

    name = fields.Char(string='Nombre del Premio', required=True)
    campaign_id = fields.Many2one('lottery.campaign', string='Campaña', ondelete='cascade')
    quantity = fields.Integer(string='Cantidad', default=1)
    substitutes = fields.Integer(string='Suplentes', default=0,
                                 help="Tickets suplentes por premio: pasan a ganadores si el ganador no reclama.")
    description = fields.Text(string='Descripción')
    holder_count = fields.Integer(string='Entregados o por entregar', compute='_compute_holders')
    vacant_qty = fields.Integer(string='Vacantes', compute='_compute_holders')

    _quantity_positive = models.Constraint('CHECK(quantity > 0)', 'La cantidad del premio debe ser mayor que cero.')

    @api.depends('quantity', 'campaign_id.state', 'campaign_id.ticket_ids.state', 'campaign_id.ticket_ids.prize_id')
    def _compute_holders(self):
        Ticket = self.env['lottery.ticket'].sudo()
        for prize in self:
            holders = Ticket.search_count([('prize_id', '=', prize.id), ('state', 'in', ('winner', 'claimed'))]) \
                if prize.id else 0
            prize.holder_count = holders
            prize.vacant_qty = max(prize.quantity - holders, 0) if prize.id and prize.campaign_id.state in (
                'drawn', 'closed') else 0
