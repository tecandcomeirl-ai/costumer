import secrets
from odoo import models, fields
from odoo.exceptions import UserError

class LotteryCampaign(models.Model):
    _name = 'lottery.campaign'
    _description = 'Campaña de Sorteo'

    name = fields.Char(string='Nombre de Campaña', required=True)
    date_start = fields.Date(string='Fecha Inicio', required=True)
    date_end = fields.Date(string='Fecha Fin', required=True)
    draw_date = fields.Date(string='Fecha del Sorteo')
    claim_deadline_days = fields.Integer(string='Días para Reclamar', default=30)
    product_ids = fields.Many2many('product.product', string='Productos Participantes')
    prize_ids = fields.One2many('lottery.prize', 'campaign_id', string='Premios')
    ticket_ids = fields.One2many('lottery.ticket', 'campaign_id', string='Tickets')
    active = fields.Boolean(string='Activo', default=True)
    state = fields.Selection([
        ('draft', 'Borrador'),
        ('running', 'En Curso'),
        ('drawn', 'Sorteado'),
        ('closed', 'Cerrado'),
    ], string='Estado', default='draft')

    def action_start(self):
        self.ensure_one()
        if not self.prize_ids:
            raise UserError('Debe configurar al menos un premio antes de iniciar la campaña.')
        self.state = 'running'

    def action_draw_winners(self):
        self.ensure_one()
        if self.state != 'running':
            raise UserError('La campaña debe estar en curso para ejecutar el sorteo.')
        tickets = self.ticket_ids.filtered(lambda t: t.state == 'pending')
        if not tickets:
            raise UserError('No hay tickets pendientes para sortear.')
        total_prizes = sum(p.quantity for p in self.prize_ids)
        ids = tickets.ids
        rng = secrets.SystemRandom()
        winners = rng.sample(ids, min(total_prizes, len(ids)))
        idx = 0
        for prize in self.prize_ids:
            for _ in range(prize.quantity):
                if idx < len(winners):
                    self.env['lottery.ticket'].browse(winners[idx]).write({
                        'state': 'winner', 'prize_id': prize.id,
                    })
                    idx += 1
        remaining = tickets.filtered(lambda t: t.id not in winners)
        remaining.write({'state': 'not_winner'})
        self.state = 'drawn'
