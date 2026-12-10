from datetime import timedelta

import pytz

from odoo import api, fields, models, _
from odoo.exceptions import AccessError


class GrassCourt(models.Model):
    _name = 'grass.court'
    _description = 'Cancha de grass sintético'
    _inherit = ['mail.thread']
    _order = 'sequence, name'

    name = fields.Char(string='Nombre / Código', required=True, tracking=True)
    code = fields.Char(string='Código interno', copy=False)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    description = fields.Text(string='Descripción')
    notes = fields.Text(string='Observaciones')
    capacity = fields.Integer(string='Capacidad (jugadores)', default=10, required=True)
    company_id = fields.Many2one(
        'res.company', string='Compañía', required=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related='company_id.currency_id')

    price_hour = fields.Monetary(string='Precio por hora', required=True, tracking=True)
    price_half_hour = fields.Monetary(string='Precio por media hora', tracking=True)
    price_extra_minute = fields.Monetary(string='Precio por minuto adicional', tracking=True)
    tariff_rule_ids = fields.One2many('grass.tariff.rule', 'court_id', string='Tarifas por día y horario')

    manual_status = fields.Selection([
        ('active', 'Operativa'),
        ('maintenance', 'Mantenimiento'),
        ('inactive', 'Inactiva'),
    ], string='Situación', default='active', required=True, tracking=True)
    state = fields.Selection([
        ('available', 'Disponible'),
        ('reserved', 'Reservada'),
        ('playing', 'En juego'),
        ('time_up', 'Tiempo finalizado'),
        ('maintenance', 'Mantenimiento'),
        ('inactive', 'Inactiva'),
    ], string='Estado', compute='_compute_state')

    _name_company_uniq = models.Constraint(
        'UNIQUE(name, company_id)', 'Ya existe una cancha con ese nombre en la compañía.')
    _code_company_uniq = models.Constraint(
        'UNIQUE(code, company_id)', 'Ya existe una cancha con ese código en la compañía.')
    _capacity_positive = models.Constraint(
        'CHECK(capacity > 0)', 'La capacidad debe ser mayor que cero.')
    _prices_positive = models.Constraint(
        'CHECK(price_hour >= 0 AND price_half_hour >= 0 AND price_extra_minute >= 0)',
        'Los precios no pueden ser negativos.')

    # ------------------------------------------------------------------
    # Estado (las fases 3-4 amplían este cálculo con reservas y sesiones)
    # ------------------------------------------------------------------
    RESERVED_WINDOW_MINUTES = 60  # una reserva que empieza en menos de esto marca la cancha como "Reservada"

    def state_label(self):
        self.ensure_one()
        return dict(self._fields['state'].selection).get(self.state, '')

    @api.depends('manual_status')
    def _compute_state(self):
        now = fields.Datetime.now()
        soon = now + timedelta(minutes=self.RESERVED_WINDOW_MINUTES)
        active = self.filtered(lambda c: c.manual_status == 'active')
        found, live = {}, {}
        if active:
            rows = self.env['grass.reservation'].sudo()._read_group(
                [('court_id', 'in', active.ids),
                 '|', ('state', '=', 'in_game'),
                 '&', '&', ('state', 'in', ('reserved', 'confirmed')),
                 ('end_datetime', '>', now), ('start_datetime', '<=', soon)],
                ['court_id', 'state'], ['__count'])
            for court, state, _count in rows:
                found.setdefault(court.id, set()).add(state)
            sessions = self.env['grass.session'].sudo().search([
                ('court_id', 'in', active.ids), ('state', 'in', ('running', 'paused'))])
            for session in sessions:
                remaining = session._time_metrics(now)['remaining']
                live[session.court_id.id] = 'time_up' if remaining <= 0 else 'playing'
        for court in self:
            if court.manual_status != 'active':
                court.state = court.manual_status
            elif court.id in live:
                court.state = live[court.id]
            else:
                states = found.get(court.id, set())
                court.state = 'playing' if 'in_game' in states else ('reserved' if states else 'available')

    @api.onchange('price_hour')
    def _onchange_price_hour(self):
        for court in self:
            if court.price_hour:
                if not court.price_half_hour:
                    court.price_half_hour = court.price_hour / 2
                if not court.price_extra_minute:
                    court.price_extra_minute = court.price_hour / 60

    # ------------------------------------------------------------------
    # Acciones de situación (solo supervisor o superior)
    # ------------------------------------------------------------------
    def _check_can_change_status(self):
        if not self.env.user.has_group('grass_management.group_grass_supervisor'):
            raise AccessError(_("Solo un supervisor o administrador puede cambiar la situación de una cancha."))

    def _set_manual_status(self, status):
        self._check_can_change_status()
        for court in self:
            if court.manual_status != status:
                self.env['grass.audit.log'].log('court_status', court, _("Cancha %(court)s: %(old)s → %(new)s", court=court.name,
                    old=court.manual_status, new=status))
            court.manual_status = status

    def action_set_active(self):
        self._set_manual_status('active')

    def action_set_maintenance(self):
        self._set_manual_status('maintenance')

    def action_set_inactive(self):
        self._set_manual_status('inactive')

    # ------------------------------------------------------------------
    # Motor de tarifas (usado por reservas y sesiones en fases posteriores)
    # ------------------------------------------------------------------
    def _get_prices(self, when=None):
        """Devuelve las tarifas vigentes para la fecha/hora UTC (naive) indicada.

        Se elige la regla activa que coincide con el día y la hora local
        (zona horaria del negocio); gana la de mayor prioridad y, a igual
        prioridad, la específica de la cancha. Los precios en 0 de la regla
        caen a los de la cancha.
        """
        self.ensure_one()
        when = when or fields.Datetime.now()
        tz = pytz.timezone(self.company_id.grass_timezone or 'America/Lima')
        local = pytz.utc.localize(when).astimezone(tz)
        hour = local.hour + local.minute / 60.0
        rules = self.env['grass.tariff.rule'].search([
            ('court_id', 'in', [self.id, False]),
            ('company_id', '=', self.company_id.id),
        ]).filtered(lambda r: r._applies_to(local.weekday(), hour))
        rule = rules.sorted(key=lambda r: (-r.priority, not r.court_id, r.sequence, r.id))[:1]
        return {
            'rule_id': rule.id,
            'hour': rule.price_hour or self.price_hour,
            'half_hour': (rule.price_half_hour if rule else 0.0) or self.price_half_hour,
            'extra_minute': (rule.price_extra_minute if rule else 0.0) or self.price_extra_minute,
        }
