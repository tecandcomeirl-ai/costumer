from odoo import http
from odoo.http import request

class LotteryController(http.Controller):

    @http.route('/lottery/validate', type='http', auth='public', website=True)
    def validate_ticket(self, code=None, **kwargs):
        ticket = None
        error = None
        if code:
            ticket = request.env['lottery.ticket'].sudo().search([('name', '=', code)], limit=1)
            if not ticket:
                error = 'El código ingresado no es válido.'
        return request.render('lottery_qr.validate_template', {
            'ticket': ticket, 'error': error, 'code': code or '',
        })
