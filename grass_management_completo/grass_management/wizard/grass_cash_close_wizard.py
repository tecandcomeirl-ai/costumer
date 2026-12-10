from odoo import api, fields, models, _
from odoo.exceptions import UserError

# Billetes y monedas del Perú (soles)
DENOMINATIONS = (200.0, 100.0, 50.0, 20.0, 10.0, 5.0, 2.0, 1.0, 0.5, 0.2, 0.1)


class GrassCashCloseWizardLine(models.TransientModel):
    _name = 'grass.cash.close.wizard.line'
    _description = 'Arqueo (línea del asistente)'
    _order = 'value desc'

    wizard_id = fields.Many2one('grass.cash.close.wizard', required=True, ondelete='cascade')
    currency_id = fields.Many2one(related='wizard_id.currency_id')
    value = fields.Float(string='Denominación', digits=(8, 2), readonly=True)
    quantity = fields.Integer(string='Cantidad')
    subtotal = fields.Monetary(string='Subtotal', compute='_compute_subtotal')

    @api.depends('value', 'quantity')
    def _compute_subtotal(self):
        for line in self:
            line.subtotal = line.value * line.quantity


class GrassCashCloseWizard(models.TransientModel):
    _name = 'grass.cash.close.wizard'
    _description = 'Cerrar caja (arqueo)'

    session_id = fields.Many2one('grass.cash.session', string='Caja', required=True)
    currency_id = fields.Many2one(related='session_id.currency_id')
    expected_cash = fields.Monetary(related='session_id.expected_cash', string='Efectivo esperado')
    line_ids = fields.One2many('grass.cash.close.wizard.line', 'wizard_id', string='Arqueo')
    counted_cash = fields.Monetary(
        string='Efectivo contado', compute='_compute_counted', store=True, readonly=False)
    difference = fields.Monetary(string='Diferencia', compute='_compute_difference')
    notes = fields.Text(string='Motivo de la diferencia / notas')

    @api.model
    def default_get(self, fields_list):
        vals = super().default_get(fields_list)
        if 'line_ids' in fields_list:
            vals['line_ids'] = [(0, 0, {'value': value, 'quantity': 0}) for value in DENOMINATIONS]
        return vals

    @api.depends('line_ids.quantity', 'line_ids.value')
    def _compute_counted(self):
        for wiz in self:
            if wiz.line_ids:
                wiz.counted_cash = sum(line.value * line.quantity for line in wiz.line_ids)

    @api.depends('counted_cash', 'expected_cash')
    def _compute_difference(self):
        for wiz in self:
            wiz.difference = wiz.counted_cash - wiz.expected_cash

    def action_confirm(self):
        self.ensure_one()
        if self.counted_cash < 0:
            raise UserError(_("El efectivo contado no puede ser negativo."))
        lines = [(line.value, line.quantity) for line in self.line_ids if line.quantity > 0]
        self.session_id.action_close(self.counted_cash, self.notes, lines)
        return {'type': 'ir.actions.act_window_close'}
