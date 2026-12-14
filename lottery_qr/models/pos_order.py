from datetime import timedelta  # noqa: F401  (compatibilidad)

from odoo import _, api, fields, models
from odoo.exceptions import AccessError

PAID_STATES = ('paid', 'done', 'invoiced')


class PosOrder(models.Model):
    _inherit = 'pos.order'

    lottery_ticket_id = fields.Many2one('lottery.ticket', string='Ticket de Sorteo', readonly=True, copy=False)
    x_lottery_code = fields.Char(related='lottery_ticket_id.display_code', string='Código Ticket', readonly=True)

    lottery_ticket_count = fields.Integer(string='Tickets de sorteo', compute='_compute_lottery_ticket_count')

    def _compute_lottery_ticket_count(self):
        data = dict(self.env['lottery.ticket'].sudo()._read_group(
            [('pos_order_id', 'in', self.ids)], ['pos_order_id'], ['__count']))
        for order in self:
            order.lottery_ticket_count = data.get(order, 0)

    def action_view_lottery_tickets(self):
        self.ensure_one()
        if not self.env.user.has_group('lottery_qr.group_lottery_user'):
            raise AccessError(_("No tiene permiso para ver los tickets de sorteo."))
        return {
            'type': 'ir.actions.act_window', 'name': _("Tickets de sorteo"), 'res_model': 'lottery.ticket',
            'view_mode': 'list,form', 'domain': [('pos_order_id', '=', self.id)],
        }

    @api.model
    def _process_order(self, order, *args):
        # Odoo 19 la llama con (order, existing_order); en versiones anteriores era (order, draft, existing_order).
        order_id = super()._process_order(order, *args)
        pos_order = self.browse(order_id)
        pos_order._lottery_issue_ticket()
        pos_order._lottery_apply_refunds()
        return order_id

    def _lottery_local_date(self):
        """Fecha de la venta en la zona horaria del usuario (la misma que ve el cajero en el POS)."""
        self.ensure_one()
        return fields.Datetime.context_timestamp(self, self.date_order or fields.Datetime.now()).date()

    def _lottery_issue_ticket(self):
        """Emite los tickets de sorteo de una orden pagada. Es idempotente: reprocesar la orden no crea más."""
        self.ensure_one()
        if self.state not in PAID_STATES or self.amount_total < 0:
            return
        Ticket = self.env['lottery.ticket'].sudo()
        existing = Ticket.search([('pos_order_id', '=', self.id)], order='ticket_index', limit=1)
        if existing:
            if not self.lottery_ticket_id:
                self.lottery_ticket_id = existing
            return
        local_date = self._lottery_local_date()
        campaigns = self.env['lottery.campaign'].sudo().search([
            ('state', '=', 'running'), ('active', '=', True), ('company_id', '=', self.company_id.id)], order='id')
        for campaign in campaigns:
            lines = self.lines.filtered(lambda l: l.product_id in campaign.product_ids and l.qty > 0)
            if not lines or not campaign._is_open_on(local_date):
                continue
            quantity = campaign._ticket_quantity(sum(lines.mapped('price_subtotal_incl')))
            if not quantity or (campaign.require_partner and not self.partner_id):
                continue
            allowed = quantity
            if campaign.max_tickets_per_partner and self.partner_id:
                already = Ticket.search_count([('campaign_id', '=', campaign.id), ('state', '!=', 'cancelled'),
                                               ('partner_id', '=', self.partner_id.id)])
                allowed = max(min(quantity, campaign.max_tickets_per_partner - already), 0)
            tickets = Ticket.create([{
                'campaign_id': campaign.id,
                'partner_id': self.partner_id.id,
                'pos_order_id': self.id,
                'ticket_index': index,
                'code': Ticket._code_from_uuid(self.uuid, index),
                # Los que exceden el tope por cliente salen Anulados (el recibo ya pudo imprimir su código).
                **({} if index < allowed else {
                    'state': 'cancelled', 'cancel_reason': 'Excede el máximo de tickets por cliente'}),
            } for index in range(quantity)])
            self.lottery_ticket_id = tickets[0]
            break

    def _lottery_apply_refunds(self):
        """Una devolución reduce los tickets de la compra original, que salen del sorteo."""
        self.ensure_one()
        if self.state not in PAID_STATES:
            return
        for original in self.lines.refunded_orderline_id.order_id:
            original._lottery_sync_after_refund()

    def _lottery_sync_after_refund(self):
        self.ensure_one()
        Ticket = self.env['lottery.ticket'].sudo()
        valid = Ticket.search([('pos_order_id', '=', self.id), ('state', '!=', 'cancelled')])
        for campaign in valid.campaign_id:
            tickets = valid.filtered(lambda t: t.campaign_id == campaign).sorted('ticket_index', reverse=True)
            remaining = 0.0
            for line in self.lines.filtered(lambda l: l.product_id in campaign.product_ids and l.qty > 0):
                remaining += line.price_subtotal_incl * (line.qty - line.refunded_qty) / line.qty
            entitled = campaign._ticket_quantity(remaining)
            # Se anulan primero los de mayor número; un premio ya entregado no se puede deshacer aquí.
            excess = [t for t in tickets if t.state != 'claimed'][:max(len(tickets) - entitled, 0)]
            for ticket in excess:
                ticket.write({'state': 'cancelled', 'cancel_reason': 'Devolución de la compra %s' % self.name})
