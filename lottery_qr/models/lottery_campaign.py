import hashlib
import logging
import secrets
from datetime import datetime, time, timedelta

import pytz

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

_logger = logging.getLogger(__name__)
GROUP_MANAGER = 'lottery_qr.group_lottery_manager'
PAID_STATES = ('paid', 'done', 'invoiced')
# Campos que definen las reglas de la campaña: una vez iniciada ya no se cambian (la promoción debe ser la misma
# para todos los participantes). Solo se puede mover la fecha de fin/sorteo y los datos de reclamo.
LOCKED_FIELDS = {'product_ids', 'date_start', 'min_amount', 'ticket_mode', 'amount_per_ticket',
                 'max_tickets_per_order', 'max_tickets_per_partner', 'require_partner', 'company_id'}


class LotteryCampaign(models.Model):
    _name = 'lottery.campaign'
    _description = 'Campaña de Sorteo'
    _inherit = ['pos.load.mixin', 'mail.thread']

    name = fields.Char(string='Nombre de Campaña', required=True, tracking=True)
    company_id = fields.Many2one('res.company', string='Compañía', required=True, index=True,
                                 default=lambda self: self.env.company)
    date_start = fields.Date(string='Fecha Inicio', required=True)
    date_end = fields.Date(string='Fecha Fin', required=True)
    draw_date = fields.Date(string='Fecha del Sorteo')
    claim_deadline_days = fields.Integer(string='Días para Reclamar', default=30)
    auto_start = fields.Boolean(
        string='Iniciar automáticamente', help="Inicia la campaña sola en la fecha de inicio (debe tener premios).")
    product_ids = fields.Many2many('product.product', string='Productos Participantes')
    # --- reglas de participación ---
    min_amount = fields.Float(string='Compra mínima', default=0.0,
                              help="Importe mínimo (con impuestos) de productos participantes para obtener ticket.")
    ticket_mode = fields.Selection([
        ('per_order', 'Un ticket por compra'),
        ('per_amount', 'Un ticket por cada monto'),
    ], string='Emisión de tickets', default='per_order', required=True)
    amount_per_ticket = fields.Float(string='Monto por ticket', default=0.0)
    max_tickets_per_order = fields.Integer(string='Máximo de tickets por compra', default=10)
    max_tickets_per_partner = fields.Integer(
        string='Máximo de tickets por cliente', default=0, help="0 = sin tope. Los tickets sobrantes salen Anulados.")
    require_partner = fields.Boolean(string='Exigir cliente identificado')
    prize_ids = fields.One2many('lottery.prize', 'campaign_id', string='Premios')
    ticket_ids = fields.One2many('lottery.ticket', 'campaign_id', string='Tickets')
    draw_ids = fields.One2many('lottery.draw', 'campaign_id', string='Sorteos')
    ticket_count = fields.Integer(string='N.º de tickets', compute='_compute_counts')
    active = fields.Boolean(string='Activo', default=True)
    state = fields.Selection([
        ('draft', 'Borrador'),
        ('running', 'En Curso'),
        ('drawn', 'Sorteado'),
        ('closed', 'Cerrado'),
    ], string='Estado', default='draft', tracking=True)
    rules_text = fields.Html(string='Bases del sorteo', sanitize=True,
                             help="Se publican en la página pública de la campaña (/lottery/rules/<id>).")
    notify_winners = fields.Boolean(string='Avisar a los ganadores por correo', default=True,
                                    help="Al sortear o reasignar, se envía un correo a cada ganador con correo registrado.")
    # --- indicadores ---
    currency_id = fields.Many2one('res.currency', related='company_id.currency_id')
    awarded_count = fields.Integer(string='Premios otorgados', compute='_compute_stats')
    claimed_count = fields.Integer(string='Reclamados', compute='_compute_stats')
    expired_count = fields.Integer(string='Expirados', compute='_compute_stats')
    claim_rate = fields.Float(string='Tasa de reclamo (%)', compute='_compute_stats', digits=(5, 1))
    sales_during = fields.Monetary(string='Ventas de productos participantes en la campaña',
                                   compute='_compute_sales', currency_field='currency_id')
    sales_before = fields.Monetary(string='Ventas en el periodo anterior (misma duración)',
                                   compute='_compute_sales', currency_field='currency_id')
    sales_lift = fields.Float(string='Variación de ventas (%)', compute='_compute_sales', digits=(7, 1))

    # --- validaciones --------------------------------------------------------------------
    @api.constrains('date_start', 'date_end', 'draw_date')
    def _check_dates(self):
        for campaign in self:
            if campaign.date_end < campaign.date_start:
                raise ValidationError(_("La fecha de fin no puede ser anterior a la de inicio."))
            if campaign.draw_date and campaign.draw_date < campaign.date_end:
                raise ValidationError(_("La fecha del sorteo no puede ser anterior a la fecha de fin de la campaña."))

    @api.constrains('ticket_mode', 'amount_per_ticket', 'max_tickets_per_order', 'min_amount',
                    'max_tickets_per_partner', 'claim_deadline_days')
    def _check_rules(self):
        for campaign in self:
            if campaign.ticket_mode == 'per_amount' and campaign.amount_per_ticket <= 0:
                raise ValidationError(_("Indique el monto por ticket (mayor que cero)."))
            if campaign.max_tickets_per_order < 1:
                raise ValidationError(_("El máximo de tickets por compra debe ser al menos 1."))
            if campaign.min_amount < 0 or campaign.max_tickets_per_partner < 0 or campaign.claim_deadline_days < 0:
                raise ValidationError(_("Los montos, topes y plazos no pueden ser negativos."))

    def write(self, vals):
        locked = LOCKED_FIELDS & set(vals)
        if locked:
            for campaign in self.filtered(lambda c: c.state != 'draft'):
                raise UserError(_(
                    "La campaña «%s» ya se inició: sus reglas no pueden modificarse para no cambiar las "
                    "condiciones a mitad de la promoción.", campaign.name))
        return super().write(vals)

    @api.depends('ticket_ids.state')
    def _compute_stats(self):
        counts = {}
        for campaign, state, count in self.env['lottery.ticket']._read_group(
                [('campaign_id', 'in', self.ids)], ['campaign_id', 'state'], ['__count']):
            counts.setdefault(campaign.id, {})[state] = count
        for campaign in self:
            data = counts.get(campaign.id, {})
            claimed, expired = data.get('claimed', 0), data.get('expired', 0)
            awarded = data.get('winner', 0) + claimed + expired
            campaign.awarded_count, campaign.claimed_count, campaign.expired_count = awarded, claimed, expired
            campaign.claim_rate = (claimed / awarded * 100.0) if awarded else 0.0

    def _local_day_start(self, day):
        """Inicio del día (hora local del usuario) expresado en UTC, como se guardan las fechas de las ventas."""
        tz = pytz.timezone(self.env.user.tz or 'UTC')
        return tz.localize(datetime.combine(day, time.min)).astimezone(pytz.utc).replace(tzinfo=None)

    @api.depends('date_start', 'date_end', 'product_ids', 'state', 'company_id')
    def _compute_sales(self):
        """Ventas de los productos participantes durante la campaña frente al periodo anterior de igual duración."""
        Line = self.env['pos.order.line'].sudo()
        for campaign in self:
            campaign.sales_during = campaign.sales_before = campaign.sales_lift = 0.0
            if campaign.state == 'draft' or not campaign.product_ids or not campaign.date_start or not campaign.date_end:
                continue
            length = (campaign.date_end - campaign.date_start).days + 1

            def total(first_day, last_day):
                rows = Line._read_group([
                    ('product_id', 'in', campaign.product_ids.ids), ('qty', '>', 0),
                    ('order_id.state', 'in', PAID_STATES), ('order_id.company_id', '=', campaign.company_id.id),
                    ('order_id.date_order', '>=', campaign._local_day_start(first_day)),
                    ('order_id.date_order', '<', campaign._local_day_start(last_day + timedelta(days=1)))],
                    [], ['price_subtotal_incl:sum'])
                return rows[0][0] or 0.0

            during = total(campaign.date_start, campaign.date_end)
            before = total(campaign.date_start - timedelta(days=length), campaign.date_start - timedelta(days=1))
            campaign.sales_during, campaign.sales_before = during, before
            campaign.sales_lift = ((during - before) / before * 100.0) if before else 0.0

    @api.depends('ticket_ids')
    def _compute_counts(self):
        data = {c.id: n for c, n in self.env['lottery.ticket']._read_group(
            [('campaign_id', 'in', self.ids)], ['campaign_id'], ['__count'])}
        for campaign in self:
            campaign.ticket_count = data.get(campaign.id, 0)

    # --- reglas de emisión (las usa el POS) -----------------------------------------------------
    def _is_open_on(self, date):
        self.ensure_one()
        return self.state == 'running' and self.active and self.date_start <= date <= self.date_end

    def _ticket_quantity(self, basis):
        """Tickets que corresponden a una compra cuyo importe de productos participantes es `basis`."""
        self.ensure_one()
        basis = round(basis, 2)
        if basis <= 0 or basis < self.min_amount:
            return 0
        if self.ticket_mode == 'per_order':
            return 1
        quantity = int(basis / self.amount_per_ticket + 1e-9)
        return min(quantity, self.max_tickets_per_order)

    def _public_rules_lines(self):
        """Resumen de las reglas de participación en lenguaje claro, para la página pública de bases."""
        self.ensure_one()
        money = self.company_id.currency_id.format
        lines = [_("Vigencia: del %(start)s al %(end)s (ambos días incluidos).", start=self.date_start, end=self.date_end)]
        if self.ticket_mode == 'per_amount':
            lines.append(_("Recibes un ticket por cada %(amount)s en productos participantes, hasta %(max)s tickets por compra.",
                           amount=money(self.amount_per_ticket), max=self.max_tickets_per_order))
        else:
            lines.append(_("Recibes un ticket por cada compra que incluya productos participantes."))
        if self.min_amount:
            lines.append(_("Compra mínima en productos participantes: %s.", money(self.min_amount)))
        if self.max_tickets_per_partner:
            lines.append(_("Máximo %s tickets por cliente.", self.max_tickets_per_partner))
        if self.require_partner:
            lines.append(_("Es necesario identificarte como cliente al comprar."))
        lines.append(_("Las compras devueltas pierden sus tickets."))
        lines.append(_("El ganador tiene %s días, contados desde el sorteo, para reclamar su premio.",
                       self.claim_deadline_days))
        return lines

    # --- datos para el POS (el recibo calcula el código sin esperar al servidor) -----------------
    @api.model
    def _load_pos_data_domain(self, data, config):
        return [('state', '=', 'running'), ('active', '=', True), ('company_id', '=', config.company_id.id)]

    @api.model
    def _load_pos_data_fields(self, config):
        return ['id', 'name', 'state', 'product_ids', 'date_start', 'date_end', 'min_amount', 'ticket_mode',
                'amount_per_ticket', 'max_tickets_per_order', 'require_partner']

    # --- acciones -----------------------------------------------------------------------
    def _check_manager(self):
        if not self.env.user.has_group(GROUP_MANAGER):
            raise AccessError(_("Solo un administrador de sorteos puede hacer esto."))

    def action_start(self):
        self._check_manager()
        for campaign in self:
            campaign._start()

    def _start(self):
        self.ensure_one()
        if not self.prize_ids:
            raise UserError(_("Debe configurar al menos un premio antes de iniciar la campaña."))
        if not self.product_ids:
            raise UserError(_("Debe indicar al menos un producto participante antes de iniciar la campaña."))
        self.state = 'running'

    def action_open_draw_wizard(self):
        self._check_manager()
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _("Ejecutar sorteo"), 'res_model': 'lottery.draw.wizard',
            'view_mode': 'form', 'target': 'new', 'context': {'default_campaign_id': self.id},
        }

    def action_open_reassign_wizard(self):
        self._check_manager()
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _("Reasignar premio"), 'res_model': 'lottery.reassign.wizard',
            'view_mode': 'form', 'target': 'new', 'context': {'default_campaign_id': self.id},
        }

    def _lock(self):
        """Bloquea la campaña: dos clics seguidos (o dos usuarios) no pueden sortear dos veces."""
        self.env.cr.execute('SELECT id FROM lottery_campaign WHERE id = %s FOR UPDATE', [self.id])
        self.invalidate_recordset()

    def _record_draw(self, kind, participants, lines, note=False, tickets_hash=False):
        draw = self.env['lottery.draw'].sudo().create({
            'campaign_id': self.id, 'kind': kind, 'participants': participants, 'note': note,
            'name': '%s — %s' % (_("Acta de sorteo") if kind == 'main' else _("Reasignación"), self.name),
            'tickets_hash': tickets_hash, 'user_id': self.env.user.id,
            'line_ids': [(0, 0, {
                'sequence': index, 'rank': rank, 'prize_id': prize.id, 'ticket_id': ticket.id,
                'ticket_code': ticket.display_code, 'partner_name': ticket.sudo().partner_id.name or False,
            }) for index, (rank, prize, ticket) in enumerate(lines)],
        })
        return draw

    def action_draw_winners(self, note=False):
        self._check_manager()
        self.ensure_one()
        self._lock()
        if self.state != 'running':
            raise UserError(_("La campaña debe estar en curso para ejecutar el sorteo."))
        today = fields.Date.context_today(self)
        if today <= self.date_end:
            raise UserError(_(
                "La campaña aún no termina (fin: %(end)s): se siguen emitiendo tickets. "
                "El sorteo se puede ejecutar a partir del día siguiente.", end=self.date_end))
        tickets = self.ticket_ids.filtered(lambda t: t.state == 'pending')
        if not tickets:
            raise UserError(_("No hay tickets pendientes para sortear."))
        winners_total = sum(self.prize_ids.mapped('quantity'))
        substitutes_total = sum(self.prize_ids.mapped('substitutes'))
        picked = secrets.SystemRandom().sample(tickets.ids, min(winners_total + substitutes_total, len(tickets)))
        picked = iter(self.env['lottery.ticket'].browse(picked))
        deadline = today + timedelta(days=self.claim_deadline_days)
        lines = []
        for prize in self.prize_ids:
            for _unit in range(prize.quantity):
                ticket = next(picked, None)
                if ticket:
                    ticket.sudo().write({'state': 'winner', 'prize_id': prize.id, 'claim_deadline': deadline})
                    lines.append(('winner', prize, ticket))
        for prize in self.prize_ids:
            for order in range(1, prize.substitutes + 1):
                ticket = next(picked, None)
                if ticket:
                    ticket.sudo().write({'state': 'substitute', 'prize_id': prize.id, 'substitute_order': order})
                    lines.append(('substitute', prize, ticket))
        tickets.filtered(lambda t: t.state == 'pending').sudo().write({'state': 'not_winner'})
        digest = hashlib.sha256('\n'.join(sorted(tickets.mapped('code'))).encode()).hexdigest()
        draw = self._record_draw('main', len(tickets), lines, note=note, tickets_hash=digest)
        self.state = 'drawn'
        self.message_post(body=_(
            "Sorteo ejecutado por %(user)s: %(participants)s tickets participaron, %(winners)s ganadores y "
            "%(subs)s suplentes. Acta: %(draw)s.", user=self.env.user.name, participants=len(tickets),
            winners=sum(1 for rank, _p, _t in lines if rank == 'winner'),
            subs=sum(1 for rank, _p, _t in lines if rank == 'substitute'), draw=draw.name))
        if self.notify_winners:
            self.env['lottery.ticket'].browse([t.id for rank, _p, t in lines if rank == 'winner'])._notify_winner()

    def _vacant_prizes(self):
        self.ensure_one()
        return self.prize_ids.filtered(lambda p: p.vacant_qty > 0)

    def _next_candidate(self, prize):
        """Primer suplente del premio; si no hay, un ticket al azar entre los que participaron y no ganaron."""
        Ticket = self.env['lottery.ticket'].sudo()
        substitute = Ticket.search([('campaign_id', '=', self.id), ('prize_id', '=', prize.id),
                                    ('state', '=', 'substitute')], order='substitute_order', limit=1)
        if substitute:
            return substitute, 'suplente'
        pool = Ticket.search([('campaign_id', '=', self.id), ('state', '=', 'not_winner')])
        if pool:
            return secrets.SystemRandom().choice(pool), 'al azar'
        return Ticket.browse(), False

    def action_reassign_prize(self, prize, reason):
        """Entrega un premio vacante (ganador anulado o con plazo vencido) al siguiente suplente o a otro ticket."""
        self._check_manager()
        self.ensure_one()
        self._lock()
        reason = (reason or '').strip()
        if not reason:
            raise UserError(_("Indique el motivo de la reasignación."))
        if self.state != 'drawn':
            raise UserError(_("Solo se reasignan premios de una campaña ya sorteada y no cerrada."))
        if prize not in self.prize_ids or prize.vacant_qty <= 0:
            raise UserError(_("Ese premio no tiene unidades vacantes."))
        candidate, how = self._next_candidate(prize)
        if not candidate:
            raise UserError(_("No quedan suplentes ni tickets participantes para reasignar este premio."))
        deadline = fields.Date.context_today(self) + timedelta(days=self.claim_deadline_days)
        candidate.write({'state': 'winner', 'prize_id': prize.id, 'claim_deadline': deadline,
                         'substitute_order': 0})
        self._record_draw('reassign', 1, [('winner', prize, candidate)],
                          note=_("%(reason)s (elegido: %(how)s)", reason=reason, how=how))
        self.message_post(body=_("Premio «%(prize)s» reasignado al ticket %(code)s (%(how)s). Motivo: %(reason)s",
                                 prize=prize.name, code=candidate.display_code, how=how, reason=reason))
        if self.notify_winners:
            candidate._notify_winner()
        return candidate

    def action_close(self):
        self._check_manager()
        for campaign in self:
            if campaign.state != 'drawn':
                raise UserError(_("Solo se puede cerrar una campaña ya sorteada."))
            campaign.state = 'closed'

    def _has_open_items(self):
        """¿Quedan premios por reclamar o vacantes que se puedan reasignar?"""
        self.ensure_one()
        if self.ticket_ids.filtered(lambda t: t.state == 'winner'):
            return True
        return any(self._next_candidate(prize)[0] for prize in self._vacant_prizes())

    @api.model
    def _cron_lifecycle(self):
        """Inicia las campañas automáticas y cierra las ya sorteadas sin pendientes."""
        today = fields.Date.context_today(self)
        for campaign in self.sudo().search([('state', '=', 'draft'), ('auto_start', '=', True),
                                            ('date_start', '<=', today), ('date_end', '>=', today)]):
            if campaign.prize_ids and campaign.product_ids:
                campaign._start()
        for campaign in self.sudo().search([('state', '=', 'drawn')]):
            if not campaign._has_open_items():
                campaign.state = 'closed'
