import time
from collections import defaultdict, deque

from odoo import http
from odoo.http import request

# Límite de consultas por dirección IP a la página pública: MAX_REQUESTS por ventana de WINDOW segundos.
# Se lleva en memoria de cada proceso; con varios procesos el límite efectivo es por proceso.
MAX_REQUESTS = 20
WINDOW = 60
_hits = defaultdict(deque)


def _rate_limited(ip, now=None):
    now = now if now is not None else time.monotonic()
    hits = _hits[ip]
    while hits and now - hits[0] > WINDOW:
        hits.popleft()
    if len(hits) >= MAX_REQUESTS:
        return True
    hits.append(now)
    if len(_hits) > 5000:               # evita que la tabla crezca sin límite
        for key in [k for k, v in _hits.items() if not v or now - v[-1] > WINDOW]:
            _hits.pop(key, None)
    return False


class LotteryController(http.Controller):

    @http.route('/lottery/validate', type='http', auth='public', website=True, sitemap=False)
    def validate_ticket(self, code=None, **kwargs):
        ticket = request.env['lottery.ticket'].sudo().browse()
        error = None
        limited = False
        if code:
            if _rate_limited(request.httprequest.remote_addr or 'unknown'):
                limited = True
            else:
                ticket = request.env['lottery.ticket']._find_public(code)
                if not ticket:
                    # Mismo mensaje para "no existe" y "mal escrito": no se confirma qué códigos existen.
                    error = 'No encontramos un ticket con ese código. Revise que esté bien escrito.'
        company = ticket.company_id or request.env.company
        response = request.render('lottery_qr.validate_template', {
            'ticket': ticket, 'error': error, 'limited': limited, 'code': (code or '')[:40],
            'company': company.sudo(), 'campaign': ticket.campaign_id,
        })
        if limited:
            response.status_code = 429
        return response

    @http.route('/lottery/rules/<int:campaign_id>', type='http', auth='public', website=True, sitemap=False)
    def campaign_rules(self, campaign_id, **kwargs):
        """Bases del sorteo. Solo de campañas ya publicadas (iniciadas): los borradores no se muestran."""
        campaign = request.env['lottery.campaign'].sudo().search(
            [('id', '=', campaign_id), ('state', '!=', 'draft'), ('active', '=', True)], limit=1)
        if not campaign:
            return request.not_found()
        return request.render('lottery_qr.rules_template', {
            'campaign': campaign, 'company': campaign.company_id.sudo(),
            'rules': campaign._public_rules_lines(),
            'products': campaign.product_ids.mapped('display_name'),
            'prizes': [(prize.name, prize.quantity, prize.description) for prize in campaign.prize_ids],
        })
