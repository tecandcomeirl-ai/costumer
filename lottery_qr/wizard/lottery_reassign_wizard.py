from odoo import api, fields, models


class LotteryReassignWizard(models.TransientModel):
    _name = 'lottery.reassign.wizard'
    _description = 'Reasignar premio vacante'

    campaign_id = fields.Many2one('lottery.campaign', required=True, readonly=True)
    vacant_prize_ids = fields.Many2many('lottery.prize', compute='_compute_vacant_prizes')
    prize_id = fields.Many2one('lottery.prize', string='Premio', required=True,
                               domain="[('id', 'in', vacant_prize_ids)]")
    reason = fields.Char(string='Motivo', required=True)

    @api.depends('campaign_id')
    def _compute_vacant_prizes(self):
        for wizard in self:
            wizard.vacant_prize_ids = wizard.campaign_id._vacant_prizes()

    def action_confirm(self):
        self.ensure_one()
        self.campaign_id.action_reassign_prize(self.prize_id, self.reason)
        return {'type': 'ir.actions.act_window_close'}
