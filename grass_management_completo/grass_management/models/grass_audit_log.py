from odoo import api, fields, models, _
from odoo.exceptions import UserError

EVENTS = [
    ('payment_cancel', 'Anulación de pago'),
    ('sale_cancel', 'Anulación de venta'),
    ('cash_move_cancel', 'Anulación de movimiento de caja'),
    ('cash_open', 'Apertura de caja'),
    ('cash_close', 'Cierre de caja'),
    ('court_status', 'Cambio de situación de cancha'),
    ('reservation_cancel', 'Cancelación de reserva'),
    ('reservation_no_show', 'Reserva marcada "No asistió"'),
    ('reservation_reopen', 'Reapertura de reserva'),
    ('override', 'Autorización de supervisor (precio, descuento o prórroga)'),
    ('report_export', 'Impresión o exportación de reporte'),
    ('settings_change', 'Cambio de ajustes'),
]


class GrassAuditLog(models.Model):
    """Bitácora de seguridad: registra quién hizo qué en las acciones sensibles. Inmutable."""
    _name = 'grass.audit.log'
    _description = 'Bitácora de auditoría de Grass'
    _order = 'id desc'
    _rec_name = 'description'

    date = fields.Datetime(string='Fecha y hora', required=True, default=fields.Datetime.now, readonly=True, index=True)
    user_id = fields.Many2one('res.users', string='Usuario', required=True, readonly=True, index=True,
                              default=lambda self: self.env.user)
    company_id = fields.Many2one('res.company', string='Compañía', required=True, readonly=True, index=True,
                                 default=lambda self: self.env.company)
    event_type = fields.Selection(EVENTS, string='Evento', required=True, readonly=True, index=True)
    model = fields.Char(string='Modelo', readonly=True)
    res_id = fields.Integer(string='ID del registro', readonly=True)
    record_name = fields.Char(string='Registro', readonly=True)
    description = fields.Char(string='Descripción', required=True, readonly=True)
    details = fields.Text(string='Detalle', readonly=True)

    @api.model
    def log(self, event_type, record=None, description='', details=None):
        """Registra un evento. Siempre se escribe como superusuario, atribuido al usuario real."""
        vals = {'event_type': event_type, 'description': description or dict(EVENTS).get(event_type),
                'user_id': self.env.user.id, 'company_id': self.env.company.id}
        if record:
            record = record[:1]
            vals.update({'model': record._name, 'res_id': record.id, 'record_name': record.display_name})
            if record._fields.get('company_id') and record.company_id:
                vals['company_id'] = record.company_id.id
        if details:
            vals['details'] = details if isinstance(details, str) else '\n'.join(
                '%s: %s' % (key, value) for key, value in details.items())
        return self.sudo().create(vals)

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            raise UserError(_("La bitácora solo la escribe el sistema."))
        return super().create(vals_list)

    def write(self, vals):
        raise UserError(_("La bitácora de auditoría es inmutable y no puede modificarse."))

    @api.ondelete(at_uninstall=True)
    def _unlink_never(self):
        if not self.env.context.get('module_uninstall'):
            raise UserError(_("La bitácora de auditoría no puede eliminarse."))
