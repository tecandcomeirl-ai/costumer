from odoo import _, api, fields, models


class LotteryDrawWizard(models.TransientModel):
    _name = 'lottery.draw.wizard'
    _description = 'Confirmar sorteo'

    campaign_id = fields.Many2one('lottery.campaign', required=True, readonly=True)
    participants = fields.Integer(string='Tickets que participan', compute='_compute_summary')
    prizes_total = fields.Integer(string='Premios a sortear', compute='_compute_summary')
    substitutes_total = fields.Integer(string='Suplentes', compute='_compute_summary')
    warning = fields.Text(string='Advertencias', compute='_compute_summary')
    note = fields.Text(string='Observaciones para el acta')

    @api.depends('campaign_id')
    def _compute_summary(self):
        for wizard in self:
            campaign = wizard.campaign_id
            pending = campaign.ticket_ids.filtered(lambda t: t.state == 'pending')
            wizard.participants = len(pending)
            wizard.prizes_total = sum(campaign.prize_ids.mapped('quantity'))
            wizard.substitutes_total = sum(campaign.prize_ids.mapped('substitutes'))
            warnings = []
            if len(pending) < wizard.prizes_total:
                warnings.append(_("Hay menos tickets (%(t)s) que premios (%(p)s): todos los tickets ganarían y "
                                  "algunos premios quedarían sin entregar.", t=len(pending), p=wizard.prizes_total))
            elif len(pending) < wizard.prizes_total + wizard.substitutes_total:
                warnings.append(_("No alcanzan los tickets para todos los suplentes."))
            wizard.warning = '\n'.join(warnings) or False

    def action_confirm(self):
        self.ensure_one()
        self.campaign_id.action_draw_winners(note=self.note)
        return {'type': 'ir.actions.act_window_close'}
