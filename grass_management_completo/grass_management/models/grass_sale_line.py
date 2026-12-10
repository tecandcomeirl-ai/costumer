from odoo import api, fields, models, _
from odoo.exceptions import UserError


class GrassSaleLine(models.Model):
    _name = 'grass.sale.line'
    _description = 'Línea de venta de productos'
    _order = 'sale_id, id'

    sale_id = fields.Many2one('grass.sale', string='Venta', required=True, index=True, ondelete='cascade')
    company_id = fields.Many2one(related='sale_id.company_id', store=True, index=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    product_id = fields.Many2one(
        'product.product', string='Producto', required=True, ondelete='restrict',
        domain=[('grass_sellable', '=', True)])
    quantity = fields.Float(string='Cantidad', default=1.0, digits=(16, 3))
    price_unit = fields.Monetary(
        string='Precio unitario', compute='_compute_price_unit', store=True, readonly=False, precompute=True)
    discount = fields.Float(string='Descuento (%)', default=0.0, digits=(5, 2))
    amount_untaxed = fields.Monetary(string='Subtotal', compute='_compute_amounts', store=True)
    amount_tax = fields.Monetary(string='Impuesto', compute='_compute_amounts', store=True)
    amount_total = fields.Monetary(string='Total', compute='_compute_amounts', store=True)

    _quantity_positive = models.Constraint('CHECK(quantity > 0)', 'La cantidad debe ser mayor que cero.')
    _discount_range = models.Constraint(
        'CHECK(discount >= 0 AND discount <= 100)', 'El descuento debe estar entre 0 y 100 %.')
    _price_positive = models.Constraint('CHECK(price_unit >= 0)', 'El precio no puede ser negativo.')

    @api.depends('product_id')
    def _compute_price_unit(self):
        for line in self:
            line.price_unit = line.product_id.lst_price if line.product_id else 0.0

    @api.depends('quantity', 'price_unit', 'discount', 'sale_id.company_id')
    def _compute_amounts(self):
        for line in self:
            company = line.sale_id.company_id or self.env.company
            base = line.quantity * line.price_unit * (1.0 - line.discount / 100.0)
            untaxed, tax, total = self.env['grass.reservation']._split_tax(base, company)
            line.amount_untaxed = untaxed
            line.amount_tax = tax
            line.amount_total = total

    # Las ventas confirmadas no se modifican
    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            for vals in vals_list:
                sale = self.env['grass.sale'].browse(vals.get('sale_id'))
                if sale and sale.state != 'draft':
                    raise UserError(_("No se pueden agregar líneas a una venta ya confirmada."))
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su and any(line.sale_id.state != 'draft' for line in self):
            raise UserError(_("Las líneas de una venta confirmada no pueden modificarse."))
        return super().write(vals)

    def unlink(self):
        if not self.env.su and any(line.sale_id.state != 'draft' for line in self):
            raise UserError(_("Las líneas de una venta confirmada no pueden eliminarse."))
        return super().unlink()
