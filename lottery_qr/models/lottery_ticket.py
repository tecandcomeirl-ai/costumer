import base64
import io
import logging
import re
import secrets
from urllib.parse import quote

import qrcode

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

# 32 símbolos (5 bits cada uno): sin I, O, 0 ni 1 para evitar confusiones al leer o dictar un código.
CODE_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'
CODE_LENGTH = 10
CODE_STEP = 0x9E3779B97F4A7      # separa los códigos de los tickets 2, 3... de una misma orden
_logger = logging.getLogger(__name__)
GROUP_USER = 'lottery_qr.group_lottery_user'
GROUP_MANAGER = 'lottery_qr.group_lottery_manager'


class LotteryTicket(models.Model):
    _name = 'lottery.ticket'
    _description = 'Ticket de Sorteo'
    _order = 'id desc'

    name = fields.Char(string='N.º de participación', required=True, copy=False, readonly=True, index=True)
    code = fields.Char(string='Código público', required=True, copy=False, readonly=True, index=True,
                       help="Código aleatorio que imprime el ticket y que el cliente usa para validar.")
    display_code = fields.Char(string='Código', compute='_compute_display_code')
    legacy_name_lookup = fields.Boolean(
        string='Validable por N.º antiguo', readonly=True, default=False,
        help="Tickets emitidos antes de la versión 19.0.1.1.0, cuyo QR impreso usa el N.º de participación.")
    campaign_id = fields.Many2one('lottery.campaign', string='Campaña', required=True, ondelete='cascade',
                                  index=True, readonly=True)
    company_id = fields.Many2one('res.company', related='campaign_id.company_id', store=True, index=True)
    ticket_index = fields.Integer(string='N.º dentro de la orden', default=0, readonly=True)
    substitute_order = fields.Integer(string='Orden de suplencia', readonly=True)
    claimed_by = fields.Many2one('res.users', string='Entregado por', readonly=True)
    claimed_date = fields.Datetime(string='Fecha de entrega', readonly=True)
    partner_id = fields.Many2one('res.partner', string='Cliente', readonly=True)
    pos_order_id = fields.Many2one('pos.order', string='Orden POS', readonly=True, index=True, ondelete='set null')
    prize_id = fields.Many2one('lottery.prize', string='Premio Ganado', readonly=True)
    claim_deadline = fields.Date(string='Fecha Límite de Reclamo', readonly=True)
    qr_image = fields.Binary(string='Código QR', compute='_compute_qr_image')
    cancel_reason = fields.Char(string='Motivo de anulación', readonly=True)
    notified_date = fields.Datetime(string='Aviso enviado', readonly=True)
    public_url = fields.Char(string='Enlace de validación', compute='_compute_public_url')
    whatsapp_url = fields.Char(string='Enlace de WhatsApp', compute='_compute_whatsapp_url')
    state = fields.Selection([
        ('pending', 'Pendiente'),
        ('winner', 'Ganador'),
        ('not_winner', 'No Ganador'),
        ('substitute', 'Suplente'),
        ('claimed', 'Reclamado'),
        ('expired', 'Expirado'),
        ('cancelled', 'Anulado'),
    ], string='Estado', default='pending', readonly=True, index=True)

    _code_uniq = models.Constraint('UNIQUE(code)', 'El código del ticket debe ser único.')
    _order_index_uniq = models.Constraint(
        'UNIQUE(campaign_id, pos_order_id, ticket_index)',
        'Esa orden del POS ya generó ese ticket de la campaña.')

    # --- códigos -------------------------------------------------------------------
    @api.model
    def _generate_code(self):
        return ''.join(secrets.choice(CODE_ALPHABET) for _i in range(CODE_LENGTH))

    @api.model
    def _code_from_uuid(self, order_uuid, index=0):
        """Código derivado del UUID de la orden del POS (y del N.º de ticket dentro de la orden). El recibo del
        POS lo calcula con el mismo algoritmo (static/src/js/lottery_code.js), de modo que coincide con el
        ticket que se crea al sincronizar."""
        digits = (order_uuid or '').replace('-', '')[:13]
        try:
            number = (int(digits, 16) + index * CODE_STEP) % (1 << 50)
        except ValueError:
            return self._generate_code()
        chars = []
        for _i in range(CODE_LENGTH):
            chars.append(CODE_ALPHABET[number & 31])
            number >>= 5
        return ''.join(reversed(chars))

    @api.model
    def _normalize_code(self, raw):
        return re.sub(r'[^A-Za-z0-9]', '', raw or '').upper()

    @api.model
    def _find_public(self, raw):
        """Busca un ticket por el código que escribió o escaneó el cliente (sin distinguir mayúsculas ni guiones)."""
        code = self._normalize_code(raw)
        if not code:
            return self.browse()
        ticket = self.sudo().search([('code', '=', code)], limit=1)
        if not ticket and raw:
            legacy = (raw or '').strip().upper()
            ticket = self.sudo().search([('legacy_name_lookup', '=', True), ('name', '=', legacy)], limit=1)
        return ticket

    @api.depends('code')
    def _compute_display_code(self):
        for ticket in self:
            code = ticket.code or ''
            ticket.display_code = '%s-%s' % (code[:5], code[5:]) if len(code) == CODE_LENGTH else code

    def _base_url(self):
        return (self.env['ir.config_parameter'].sudo().get_param('web.base.url') or '').rstrip('/')

    @api.depends('code')
    def _compute_public_url(self):
        base_url = self._base_url()
        for ticket in self:
            ticket.public_url = '%s/lottery/validate?code=%s' % (base_url, ticket.code) if ticket.code else False

    def _whatsapp_number(self):
        """Teléfono del cliente solo con dígitos y código de país (el de la compañía si no lo trae)."""
        self.ensure_one()
        raw = (self.partner_id.phone or '').strip()
        digits = re.sub(r'\D', '', raw)
        if not digits:
            return False
        if raw.startswith('+'):
            return digits
        if digits.startswith('00'):
            return digits[2:]
        prefix = self.company_id.country_id.phone_code
        return '%s%s' % (prefix, digits.lstrip('0')) if prefix and len(digits) <= 10 else digits

    @api.depends('partner_id.phone', 'partner_id.name', 'prize_id', 'claim_deadline', 'state', 'code')
    def _compute_whatsapp_url(self):
        for ticket in self:
            number = ticket._whatsapp_number() if ticket.partner_id else False
            if not number or ticket.state != 'winner':
                ticket.whatsapp_url = False
                continue
            text = _("Hola %(name)s, ¡felicidades! Ganaste «%(prize)s» en la campaña %(campaign)s. "
                     "Tu código es %(code)s. Preséntalo antes del %(date)s.",
                     name=ticket.partner_id.name, prize=ticket.prize_id.name, campaign=ticket.campaign_id.name,
                     code=ticket.display_code, date=ticket.claim_deadline or '-')
            ticket.whatsapp_url = 'https://wa.me/%s?text=%s' % (number, quote(text))

    @api.depends('code')
    def _compute_qr_image(self):
        """El QR se arma al momento con la URL base vigente: ya no se guarda un adjunto por ticket."""
        base_url = (self.env['ir.config_parameter'].sudo().get_param('web.base.url') or '').rstrip('/')
        for ticket in self:
            if not ticket.code:
                ticket.qr_image = False
                continue
            qr = qrcode.QRCode(version=1, box_size=10, border=4)
            qr.add_data('%s/lottery/validate?code=%s' % (base_url, ticket.code))
            qr.make(fit=True)
            buffer = io.BytesIO()
            qr.make_image(fill_color='black', back_color='white').save(buffer, format='PNG')
            ticket.qr_image = base64.b64encode(buffer.getvalue())

    # --- protección de datos -----------------------------------------------------------
    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            raise AccessError(_("Los tickets los emite el sistema al vender; no se crean a mano."))
        for vals in vals_list:
            if not vals.get('name'):
                vals['name'] = self.env['ir.sequence'].next_by_code('lottery.ticket') or 'LOT-000000'
            if not vals.get('code'):
                vals['code'] = self._generate_code()
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su:
            raise AccessError(_("Los tickets no se modifican a mano: use las acciones Reclamar o Anular."))
        return super().write(vals)

    def unlink(self):
        if not self.env.su:
            raise AccessError(_("Los tickets no se eliminan: si corresponde, anúlelos con su motivo."))
        return super().unlink()

    # --- acciones -----------------------------------------------------------------------
    def action_claim(self):
        if not self.env.user.has_group(GROUP_USER):
            raise AccessError(_("No tiene permiso para entregar premios."))
        today = fields.Date.context_today(self)
        for ticket in self:
            if ticket.state != 'winner':
                raise UserError(_("Solo se pueden reclamar tickets ganadores."))
            if ticket.claim_deadline and ticket.claim_deadline < today:
                raise UserError(_(
                    "El plazo para reclamar el ticket %(code)s venció el %(date)s.",
                    code=ticket.display_code, date=ticket.claim_deadline))
        self.sudo().write({'state': 'claimed', 'claimed_by': self.env.user.id,
                           'claimed_date': fields.Datetime.now()})
        return True

    def action_cancel(self, reason=None):
        """Anula un ticket (por ejemplo, de una compra devuelta). Solo el administrador de sorteos."""
        if not self.env.user.has_group(GROUP_MANAGER):
            raise AccessError(_("Solo un administrador de sorteos puede anular tickets."))
        reason = (reason or self.env.context.get('cancel_reason') or '').strip()
        if not reason:
            raise UserError(_("Indique el motivo de la anulación."))
        for ticket in self:
            if ticket.state in ('claimed', 'cancelled'):
                raise UserError(_("El ticket %(code)s ya está %(state)s y no puede anularse.",
                                  code=ticket.display_code,
                                  state=dict(self._fields['state'].selection)[ticket.state].lower()))
        self.sudo().write({'state': 'cancelled', 'cancel_reason': reason})
        return True

    # --- avisos al ganador ---------------------------------------------------------------
    def _notify_winner(self):
        """Correo al ganador con su premio, código y plazo. Nunca interrumpe la operación si el envío falla."""
        template = self.env.ref('lottery_qr.mail_template_winner', raise_if_not_found=False)
        sent = self.browse()
        for ticket in self.filtered(lambda t: t.state == 'winner' and t.partner_id.email):
            try:
                with self.env.cr.savepoint():
                    template.sudo().send_mail(ticket.id, force_send=False)
                sent |= ticket
            except Exception:                                   # noqa: BLE001 - un correo no debe frenar un sorteo
                _logger.warning("lottery_qr: no se pudo preparar el aviso del ticket %s", ticket.code, exc_info=True)
        sent.sudo().write({'notified_date': fields.Datetime.now()})
        return sent

    def action_notify_winner(self):
        if not self.env.user.has_group(GROUP_USER):
            raise AccessError(_("No tiene permiso para avisar a los ganadores."))
        for ticket in self:
            if ticket.state != 'winner':
                raise UserError(_("Solo se avisa a tickets ganadores."))
            if not ticket.partner_id.email:
                raise UserError(_("El ticket %(code)s no tiene un cliente con correo registrado.",
                                  code=ticket.display_code))
        self._notify_winner()
        return {'type': 'ir.actions.client', 'tag': 'display_notification', 'params': {
            'title': _("Aviso enviado"), 'type': 'success', 'sticky': False,
            'message': _("Se puso en cola el correo para %s.", ', '.join(self.mapped('partner_id.name')))}}

    def action_whatsapp(self):
        self.ensure_one()
        if not self.env.user.has_group(GROUP_USER):
            raise AccessError(_("No tiene permiso para avisar a los ganadores."))
        if not self.whatsapp_url:
            raise UserError(_("Este ticket no es ganador o su cliente no tiene teléfono registrado."))
        return {'type': 'ir.actions.act_url', 'url': self.whatsapp_url, 'target': 'new'}

    @api.model
    def _cron_expire_tickets(self):
        """Los premios no reclamados a tiempo pasan a Expirado y quedan disponibles para reasignar."""
        today = fields.Date.context_today(self)
        expired = self.sudo().search([('state', '=', 'winner'), ('claim_deadline', '<', today)])
        expired.write({'state': 'expired'})
        return len(expired)

    def action_print_ticket(self):
        return self.env.ref('lottery_qr.action_report_lottery_ticket').report_action(self)
