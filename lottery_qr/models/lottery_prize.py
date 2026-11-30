from odoo import models, fields

class LotteryPrize(models.Model):
    _name = 'lottery.prize'
    _description = 'Premio de Sorteo'

    name = fields.Char(string='Nombre del Premio', required=True)
    campaign_id = fields.Many2one('lottery.campaign', string='Campaña', ondelete='cascade')
    quantity = fields.Integer(string='Cantidad', default=1)
    description = fields.Text(string='Descripción')
