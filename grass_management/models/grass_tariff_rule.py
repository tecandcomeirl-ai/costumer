from odoo import api, fields, models, _
from odoo.exceptions import ValidationError

WEEKDAY_FIELDS = ('monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday')


class GrassTariffRule(models.Model):
    _name = 'grass.tariff.rule'
    _description = 'Regla de tarifa por día y horario'
    _order = 'priority desc, sequence, id'

    name = fields.Char(string='Nombre', required=True)
    active = fields.Boolean(default=True)
    sequence = fields.Integer(default=10)
    priority = fields.Integer(
        string='Prioridad', default=1,
        help="Si varias reglas coinciden, gana la de mayor prioridad. "
             "A igual prioridad, gana la específica de cancha sobre la general.")
    company_id = fields.Many2one(
        'res.company', string='Compañía', required=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related='company_id.currency_id')
    court_id = fields.Many2one(
        'grass.court', string='Cancha', ondelete='cascade', index=True,
        help="Vacío = aplica a todas las canchas.")

    monday = fields.Boolean(string='Lunes', default=True)
    tuesday = fields.Boolean(string='Martes', default=True)
    wednesday = fields.Boolean(string='Miércoles', default=True)
    thursday = fields.Boolean(string='Jueves', default=True)
    friday = fields.Boolean(string='Viernes', default=True)
    saturday = fields.Boolean(string='Sábado', default=True)
    sunday = fields.Boolean(string='Domingo', default=True)
    hour_from = fields.Float(string='Desde', default=0.0)
    hour_to = fields.Float(string='Hasta', default=24.0)

    price_hour = fields.Monetary(string='Precio por hora', required=True)
    price_half_hour = fields.Monetary(
        string='Precio por media hora', help="0 = usar el precio de la cancha.")
    price_extra_minute = fields.Monetary(
        string='Precio por minuto adicional', help="0 = usar el precio de la cancha.")

    _prices_positive = models.Constraint(
        'CHECK(price_hour >= 0 AND price_half_hour >= 0 AND price_extra_minute >= 0)',
        'Los precios no pueden ser negativos.')

    @api.constrains('hour_from', 'hour_to')
    def _check_hours(self):
        for rule in self:
            if not (0 <= rule.hour_from < rule.hour_to <= 24):
                raise ValidationError(_("Rango horario inválido en la regla '%s': 'Desde' debe ser menor que 'Hasta' (0-24).", rule.name))

    @api.constrains(*WEEKDAY_FIELDS)
    def _check_days(self):
        for rule in self:
            if not any(rule[f] for f in WEEKDAY_FIELDS):
                raise ValidationError(_("La regla '%s' debe aplicarse al menos a un día.", rule.name))

    @api.constrains('court_id', 'company_id')
    def _check_company(self):
        for rule in self:
            if rule.court_id and rule.court_id.company_id != rule.company_id:
                raise ValidationError(_("La cancha de la regla '%s' pertenece a otra compañía.", rule.name))

    def _applies_to(self, weekday, hour):
        """weekday: 0=lunes … 6=domingo; hour: hora local decimal."""
        self.ensure_one()
        return bool(self[WEEKDAY_FIELDS[weekday]]) and self.hour_from <= hour < self.hour_to
