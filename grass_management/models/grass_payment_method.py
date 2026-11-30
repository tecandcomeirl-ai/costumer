from odoo import fields, models


class GrassPaymentMethod(models.Model):
    _name = 'grass.payment.method'
    _description = 'Método de pago'
    _order = 'sequence, name'

    name = fields.Char(string='Nombre', required=True, translate=True)
    code = fields.Char(string='Código', required=True)
    method_type = fields.Selection([
        ('cash', 'Efectivo'),
        ('yape', 'Yape'),
        ('plin', 'Plin'),
        ('transfer', 'Transferencia bancaria'),
        ('card', 'Tarjeta'),
        ('other', 'Otros'),
    ], string='Tipo', required=True, default='other',
        help="Agrupa los pagos en el resumen de caja.")
    requires_reference = fields.Boolean(
        string='Requiere referencia', help="Exige número de operación al cobrar.")
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        'res.company', string='Compañía',
        help="Vacío = compartido entre compañías.")

    _code_company_uniq = models.Constraint(
        'UNIQUE(code, company_id)', 'El código del método de pago debe ser único por compañía.')
