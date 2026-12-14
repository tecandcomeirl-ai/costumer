from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError


class LotteryDraw(models.Model):
    """Acta de un sorteo (o de una reasignación de premio). Inmutable: es la constancia del resultado."""
    _name = 'lottery.draw'
    _description = 'Sorteo realizado'
    _order = 'id desc'

    name = fields.Char(string='Acta', required=True, readonly=True)
    campaign_id = fields.Many2one('lottery.campaign', string='Campaña', required=True, readonly=True,
                                  ondelete='cascade', index=True)
    company_id = fields.Many2one('res.company', related='campaign_id.company_id', store=True, index=True)
    kind = fields.Selection([('main', 'Sorteo'), ('reassign', 'Reasignación de premio')],
                            string='Tipo', required=True, readonly=True, default='main')
    date = fields.Datetime(string='Fecha y hora', required=True, readonly=True, default=fields.Datetime.now)
    user_id = fields.Many2one('res.users', string='Ejecutado por', required=True, readonly=True,
                              default=lambda self: self.env.user)
    participants = fields.Integer(string='Tickets participantes', readonly=True)
    tickets_hash = fields.Char(
        string='Huella de participantes', readonly=True,
        help="SHA-256 de la lista ordenada de códigos que participaron. Permite comprobar después que la lista no cambió.")
    note = fields.Text(string='Observaciones / motivo', readonly=True)
    line_ids = fields.One2many('lottery.draw.line', 'draw_id', string='Resultado', readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            raise AccessError(_("Las actas las genera el sistema al sortear."))
        return super().create(vals_list)

    def write(self, vals):
        raise UserError(_("Las actas de sorteo son inmutables."))

    @api.ondelete(at_uninstall=True)
    def _unlink_never(self):
        raise UserError(_("Las actas de sorteo no pueden eliminarse."))

    def action_print_report(self):
        return self.env.ref('lottery_qr.action_report_lottery_draw').report_action(self)


class LotteryDrawLine(models.Model):
    _name = 'lottery.draw.line'
    _description = 'Resultado de un sorteo'
    _order = 'draw_id, rank desc, sequence'

    draw_id = fields.Many2one('lottery.draw', required=True, ondelete='cascade', index=True, readonly=True)
    sequence = fields.Integer(readonly=True)
    rank = fields.Selection([('winner', 'Ganador'), ('substitute', 'Suplente')], required=True, readonly=True)
    prize_id = fields.Many2one('lottery.prize', string='Premio', readonly=True)
    ticket_id = fields.Many2one('lottery.ticket', string='Ticket', readonly=True, ondelete='set null')
    ticket_code = fields.Char(string='Código', readonly=True)
    partner_name = fields.Char(string='Cliente', readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            raise AccessError(_("Las actas las genera el sistema al sortear."))
        return super().create(vals_list)

    def write(self, vals):
        raise UserError(_("Las actas de sorteo son inmutables."))
