import base64
import io
import qrcode
from odoo import models, fields, api
from odoo.exceptions import UserError

class LotteryTicket(models.Model):
    _name = 'lottery.ticket'
    _description = 'Ticket de Sorteo'

    name = fields.Char(string='Código', required=True, copy=False)
    campaign_id = fields.Many2one('lottery.campaign', string='Campaña', required=True, ondelete='cascade')
    partner_id = fields.Many2one('res.partner', string='Cliente')
    pos_order_id = fields.Many2one('pos.order', string='Orden POS')
    prize_id = fields.Many2one('lottery.prize', string='Premio Ganado')
    claim_deadline = fields.Date(string='Fecha Límite de Reclamo')
    qr_image = fields.Binary(string='Código QR', attachment=True)
    state = fields.Selection([
        ('pending', 'Pendiente'),
        ('winner', 'Ganador'),
        ('not_winner', 'No Ganador'),
        ('claimed', 'Reclamado'),
        ('expired', 'Expirado'),
    ], string='Estado', default='pending')

    def action_claim(self):
        self.ensure_one()
        if self.state != 'winner':
            raise UserError('Solo se pueden reclamar tickets ganadores.')
        self.state = 'claimed'

    def action_print_ticket(self):
        return self.env.ref('lottery_qr.action_report_lottery_ticket').report_action(self)

    @api.model
    def create(self, vals):
        # Odoo 19 puede enviar un diccionario (un registro) o una lista (varios registros)
        if isinstance(vals, list):
            for val in vals:
                if not val.get('name'):
                    val['name'] = self.env['ir.sequence'].next_by_code('lottery.ticket') or 'LOT-000000'
        else:
            if not vals.get('name'):
                vals['name'] = self.env['ir.sequence'].next_by_code('lottery.ticket') or 'LOT-000000'

        # Llamamos al método original para crear el/los registro(s)
        records = super().create(vals)

        # Generamos la imagen QR para cada registro creado
        for record in records:
            if record.name and not record.qr_image:
                base_url = self.env['ir.config_parameter'].sudo().get_param('web.base.url')
                qr_url = f"{base_url}/lottery/validate?code={record.name}"
                qr = qrcode.QRCode(version=1, box_size=10, border=4)
                qr.add_data(qr_url)
                qr.make(fit=True)
                img = qr.make_image(fill_color="black", back_color="white")
                buf = io.BytesIO()
                img.save(buf, format='PNG')
                record.qr_image = base64.b64encode(buf.getvalue())

        return records
