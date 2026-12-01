from odoo import fields, models


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    grass_sellable = fields.Boolean(
        string='Vender en Grass', default=False,
        help="Aparece en el punto de venta de golosinas y bebidas.")
    grass_min_stock = fields.Float(
        string='Stock mínimo (Grass)', default=0.0,
        help="Por debajo de esta cantidad el producto se marca con stock bajo.")

    _grass_min_stock_positive = models.Constraint(
        'CHECK(grass_min_stock >= 0)', 'El stock mínimo no puede ser negativo.')
