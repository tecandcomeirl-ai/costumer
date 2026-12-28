import pytz

from odoo import api, fields, models, _
from odoo.exceptions import ValidationError

_TZ_SELECTION = [
    (tz, tz) for tz in sorted(
        pytz.all_timezones, key=lambda t: '_' if t.startswith('Etc/') else t
    )
]


class ResCompany(models.Model):
    _inherit = 'res.company'

    grass_timezone = fields.Selection(
        _TZ_SELECTION, string='Zona horaria del negocio', default='America/Lima')
    grass_opening_time = fields.Float(string='Hora de apertura', default=8.0)
    grass_closing_time = fields.Float(string='Hora de cierre', default=23.0)
    grass_min_rental_minutes = fields.Integer(string='Tiempo mínimo de alquiler (min)', default=30)
    grass_billing_increment = fields.Integer(
        string='Incremento facturable (min)', default=5,
        help="El tiempo adicional se factura en bloques de estos minutos.")
    grass_grace_minutes = fields.Integer(string='Tolerancia (min)', default=5)
    grass_alert_minutes = fields.Integer(string='Alerta antes de finalizar (min)', default=10)
    grass_deduct_pauses = fields.Boolean(
        string='Descontar pausas del tiempo facturable', default=True)
    grass_tax_rate = fields.Float(string='Impuesto (%)', digits=(5, 2), default=0.0)
    grass_prices_include_tax = fields.Boolean(string='Precios incluyen impuesto', default=True)
    grass_warehouse_id = fields.Many2one(
        'stock.warehouse', string='Almacén de golosinas', check_company=True,
        help="Almacén del que se descuenta el stock. Vacío = el primero de la compañía.")
    grass_require_cash_session = fields.Boolean(
        string='Exigir caja abierta para cobrar', default=True,
        help="Si está activo, no se registran cobros mientras no haya una caja abierta.")
    grass_allow_negative_stock = fields.Boolean(
        string='Permitir vender sin stock', default=False)
    grass_cashier_max_discount = fields.Float(
        string='Descuento máximo del cajero (%)', default=0.0, digits=(5, 2),
        help="Hasta este porcentaje el cajero puede descontar; más requiere un supervisor.")

    def write(self, vals):
        changed = [name for name in vals if name.startswith('grass_')]
        before = {c.id: {name: c[name] for name in changed} for c in self} if changed else {}
        result = super().write(vals)
        for company in self if changed else []:
            diff = {self._fields[n].string: '%s → %s' % (before[company.id][n], company[n])
                    for n in changed if before[company.id][n] != company[n]}
            if diff:
                self.env['grass.audit.log'].log('settings_change', company, _(
                    "Ajustes de Grass modificados en %s", company.name), details=diff)
        return result

    @api.constrains('grass_opening_time', 'grass_closing_time', 'grass_min_rental_minutes',
                    'grass_billing_increment', 'grass_grace_minutes', 'grass_alert_minutes',
                    'grass_tax_rate')
    def _check_grass_settings(self):
        for company in self:
            if not (0 <= company.grass_opening_time < company.grass_closing_time <= 24):
                raise ValidationError(_("El horario de atención es inválido: la apertura debe ser anterior al cierre (0-24 h)."))
            if company.grass_min_rental_minutes < 0 or company.grass_grace_minutes < 0 \
                    or company.grass_alert_minutes < 0:
                raise ValidationError(_("Los tiempos configurados no pueden ser negativos."))
            if company.grass_billing_increment < 1:
                raise ValidationError(_("El incremento facturable debe ser de al menos 1 minuto."))
            if not 0 <= company.grass_tax_rate <= 100:
                raise ValidationError(_("El impuesto debe estar entre 0 y 100 %."))
            if not 0 <= company.grass_cashier_max_discount <= 100:
                raise ValidationError(_("El descuento máximo debe estar entre 0 y 100 %."))
