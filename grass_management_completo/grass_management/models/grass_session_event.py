from odoo import api, fields, models, _
from odoo.exceptions import UserError


class GrassSessionEvent(models.Model):
    """Bitácora inmutable de cada acción sobre un juego (trazabilidad completa)."""
    _name = 'grass.session.event'
    _description = 'Evento de sesión de juego'
    _order = 'timestamp, id'

    session_id = fields.Many2one(
        'grass.session', string='Juego', required=True, index=True, ondelete='restrict')
    reservation_id = fields.Many2one(related='session_id.reservation_id', store=True, index=True)
    court_id = fields.Many2one(related='session_id.court_id', store=True)
    company_id = fields.Many2one(related='session_id.company_id', store=True, index=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    event_type = fields.Selection([
        ('start', 'Inicio'),
        ('pause', 'Pausa'),
        ('resume', 'Reanudación'),
        ('add_time', 'Tiempo agregado'),
        ('extension', 'Prórroga'),
        ('time_up', 'Tiempo cumplido'),
        ('finish', 'Finalización'),
    ], string='Evento', required=True)
    timestamp = fields.Datetime(
        string='Fecha y hora (servidor)', required=True, default=fields.Datetime.now, copy=False)
    user_id = fields.Many2one(
        'res.users', string='Usuario', default=lambda self: self.env.user, copy=False)
    minutes = fields.Integer(string='Minutos')
    amount = fields.Monetary(string='Importe')
    note = fields.Char(string='Nota')

    def write(self, vals):
        raise UserError(_("Los eventos de juego son inmutables y no pueden modificarse."))

    @api.ondelete(at_uninstall=False)
    def _unlink_never(self):
        raise UserError(_("Los eventos de juego no pueden eliminarse."))
