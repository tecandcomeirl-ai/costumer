from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    grass_timezone = fields.Selection(related='company_id.grass_timezone', readonly=False)
    grass_opening_time = fields.Float(related='company_id.grass_opening_time', readonly=False)
    grass_closing_time = fields.Float(related='company_id.grass_closing_time', readonly=False)
    grass_min_rental_minutes = fields.Integer(
        related='company_id.grass_min_rental_minutes', readonly=False)
    grass_billing_increment = fields.Integer(
        related='company_id.grass_billing_increment', readonly=False)
    grass_grace_minutes = fields.Integer(related='company_id.grass_grace_minutes', readonly=False)
    grass_alert_minutes = fields.Integer(related='company_id.grass_alert_minutes', readonly=False)
    grass_deduct_pauses = fields.Boolean(related='company_id.grass_deduct_pauses', readonly=False)
    grass_tax_rate = fields.Float(related='company_id.grass_tax_rate', readonly=False)
    grass_prices_include_tax = fields.Boolean(
        related='company_id.grass_prices_include_tax', readonly=False)
    grass_warehouse_id = fields.Many2one(related='company_id.grass_warehouse_id', readonly=False)
    grass_allow_negative_stock = fields.Boolean(
        related='company_id.grass_allow_negative_stock', readonly=False)
    grass_cashier_max_discount = fields.Float(
        related='company_id.grass_cashier_max_discount', readonly=False)
    grass_require_cash_session = fields.Boolean(
        related='company_id.grass_require_cash_session', readonly=False)
