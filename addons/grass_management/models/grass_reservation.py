import logging
from datetime import datetime, time, timedelta

import psycopg2
import pytz

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError, ValidationError

_logger = logging.getLogger(__name__)

BLOCKING_STATES = ('reserved', 'confirmed', 'in_game')
EDITABLE_STATES = ('quote', 'reserved', 'confirmed')
SCHEDULE_FIELDS = {'court_id', 'start_datetime', 'end_datetime', 'duration_minutes'}
# Campos calculados que nadie puede escribir directamente (ni por RPC)
PROTECTED_FIELDS = {'amount_untaxed', 'amount_tax', 'amount_extra', 'amount_total', 'amount_balance',
                    'rate_hour', 'tariff_rule_id', 'reservation_date', 'amount_paid', 'payment_status', 'amount_products'}
LOCK_NAMESPACE = 7301
SLOT_MINUTES = 30


class GrassReservation(models.Model):
    _name = 'grass.reservation'
    _description = 'Reserva de cancha'
    _inherit = ['mail.thread']
    _order = 'start_datetime desc, id desc'
    _rec_names_search = ['name', 'partner_id']

    name = fields.Char(string='Reserva', default='Nuevo', copy=False, readonly=True, index=True)
    state = fields.Selection([
        ('quote', 'Cotización'),
        ('reserved', 'Reservada'),
        ('confirmed', 'Confirmada'),
        ('in_game', 'En juego'),
        ('finished', 'Finalizada'),
        ('cancelled', 'Cancelada'),
        ('no_show', 'No asistió'),
    ], string='Estado', default='quote', required=True, index=True, tracking=True, copy=False)

    partner_id = fields.Many2one(
        'res.partner', string='Cliente', required=True, index=True, tracking=True, ondelete='restrict')
    customer_phone = fields.Char(
        string='Celular', compute='_compute_customer_phone', inverse='_inverse_customer_phone',
        store=True, readonly=False)
    customer_vat = fields.Char(related='partner_id.vat', string='DNI / RUC', readonly=False)
    customer_email = fields.Char(related='partner_id.email', string='Correo', readonly=False)
    customer_address = fields.Char(related='partner_id.contact_address', string='Dirección')
    game_mode = fields.Selection(
        [('football', 'Fútbol'), ('volley', 'Vóley')], string='Modo de juego',
        default='football', required=True, tracking=True)
    customer_image = fields.Image(related='partner_id.image_128', string='Foto')
    customer_website = fields.Char(related='partner_id.website', string='Sitio web')
    customer_tag_ids = fields.Many2many(related='partner_id.category_id', string='Etiquetas')
    customer_notes = fields.Html(related='partner_id.comment', string='Notas del cliente')
    court_id = fields.Many2one(
        'grass.court', string='Cancha', required=True, index=True, tracking=True, ondelete='restrict')
    company_id = fields.Many2one(
        'res.company', related='court_id.company_id', store=True, index=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    user_id = fields.Many2one(
        'res.users', string='Registrado por', default=lambda self: self.env.user, copy=False)

    start_datetime = fields.Datetime(
        string='Inicio programado', required=True, tracking=True, copy=False,
        default=lambda self: self._default_start())
    duration_minutes = fields.Integer(string='Duración (min)', default=60, required=True, tracking=True)
    end_datetime = fields.Datetime(
        string='Fin programado', compute='_compute_end_datetime', inverse='_inverse_end_datetime',
        store=True, readonly=False, copy=False)
    reservation_date = fields.Date(
        string='Fecha', compute='_compute_reservation_date', store=True, index=True)

    tariff_rule_id = fields.Many2one(
        'grass.tariff.rule', string='Regla de tarifa', compute='_compute_amounts',
        store=True, ondelete='set null')
    rate_hour = fields.Monetary(string='Tarifa aplicada (por hora)', compute='_compute_amounts', store=True)
    amount_untaxed = fields.Monetary(string='Subtotal (alquiler)', compute='_compute_amounts', store=True)
    amount_tax = fields.Monetary(string='Impuesto (alquiler)', compute='_compute_amounts', store=True)
    amount_extra = fields.Monetary(
        string='Tiempo adicional', default=0.0, copy=False,
        help="Tiempo agregado y excedido durante el juego. Lo escribe el control de tiempo.")
    amount_total = fields.Monetary(string='Importe total', compute='_compute_amounts', store=True)
    amount_paid = fields.Monetary(string='Pagado', compute='_compute_paid', store=True)
    amount_balance = fields.Monetary(
        string='Saldo pendiente', compute='_compute_balance', store=True)
    payment_status = fields.Selection([
        ('unpaid', 'Sin pago'), ('partial', 'Pago parcial'), ('paid', 'Pagado'),
    ], string='Estado de pago', compute='_compute_payment_status', store=True, index=True)
    amount_products = fields.Monetary(
        string='Consumos (productos)', compute='_compute_products', store=True,
        help="Ventas de productos cargadas a la cuenta de esta reserva.")
    sale_ids = fields.One2many('grass.sale', 'reservation_id', string='Ventas de productos')
    payment_ids = fields.One2many('grass.payment', 'reservation_id', string='Pagos')
    payment_count = fields.Integer(compute='_compute_payment_count')
    schedule_label = fields.Char(string='Horario', compute='_compute_schedule_label')
    notes = fields.Text(string='Observaciones')
    session_ids = fields.One2many('grass.session', 'reservation_id', string='Juegos')
    session_count = fields.Integer(compute='_compute_session_count')

    _duration_positive = models.Constraint(
        'CHECK(duration_minutes > 0)', 'La duración debe ser mayor que cero.')
    _end_after_start = models.Constraint(
        'CHECK(end_datetime > start_datetime)', 'El fin debe ser posterior al inicio.')
    _paid_positive = models.Constraint(
        'CHECK(amount_paid >= 0)', 'El adelanto no puede ser negativo.')

    def init(self):
        """Índice de consulta y restricción de exclusión (red de seguridad en PostgreSQL).

        La restricción es DEFERRABLE INITIALLY DEFERRED para que, en el caso normal, el
        usuario reciba el mensaje amigable de ``_check_schedule`` antes de que PostgreSQL
        intervenga. Solo actúa de respaldo ante condiciones de carrera.
        """
        super().init()
        cr = self.env.cr
        cr.execute("""CREATE INDEX IF NOT EXISTS grass_reservation_court_start_idx
                      ON grass_reservation (court_id, start_datetime)""")
        cr.execute("SELECT 1 FROM pg_constraint WHERE conname = 'grass_reservation_no_overlap'")
        if cr.fetchone():
            return
        try:
            with cr.savepoint():
                cr.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")
                cr.execute("""
                    ALTER TABLE grass_reservation
                    ADD CONSTRAINT grass_reservation_no_overlap
                    EXCLUDE USING gist (court_id WITH =, tsrange(start_datetime, end_datetime) WITH &&)
                    WHERE (state IN ('reserved', 'confirmed', 'in_game'))
                    DEFERRABLE INITIALLY DEFERRED
                """)
        except psycopg2.Error as error:
            _logger.warning(
                "grass_management: no se pudo crear la restricción de exclusión en PostgreSQL "
                "(¿extensión btree_gist no disponible o datos solapados?). Se mantiene la "
                "validación en Python. Detalle: %s", error)

    # ------------------------------------------------------------------
    # Utilidades de fecha/hora
    # ------------------------------------------------------------------
    @api.model
    def _default_start(self):
        now = fields.Datetime.now().replace(second=0, microsecond=0)
        extra = (now.minute // SLOT_MINUTES + 1) * SLOT_MINUTES
        return now.replace(minute=0) + timedelta(minutes=extra)

    @api.model
    def _get_tz(self, company=None):
        company = company or self.env.company
        return pytz.timezone(company.grass_timezone or 'America/Lima')

    @api.model
    def _to_local(self, dt, company=None):
        return pytz.utc.localize(dt).astimezone(self._get_tz(company))

    # ------------------------------------------------------------------
    # Campos calculados
    # ------------------------------------------------------------------
    @api.depends('name', 'partner_id', 'court_id')
    def _compute_display_name(self):
        for res in self:
            if res.partner_id and res.court_id:
                res.display_name = "%s · %s" % (res.partner_id.name, res.court_id.name)
            else:
                res.display_name = res.name or ''

    @api.depends('partner_id', 'partner_id.phone')
    def _compute_customer_phone(self):
        for res in self:
            partner = res.partner_id
            phone = False
            if partner:
                if 'mobile' in partner._fields and partner.mobile:
                    phone = partner.mobile
                else:
                    phone = partner.phone
            res.customer_phone = phone or False

    def _inverse_customer_phone(self):
        """Guarda en el contacto el celular escrito en la reserva."""
        for res in self:
            partner = res.partner_id
            if not partner or not res.customer_phone:
                continue
            name = 'mobile' if 'mobile' in partner._fields and partner.mobile else 'phone'
            if partner[name] != res.customer_phone:
                partner[name] = res.customer_phone

    @api.depends('start_datetime', 'duration_minutes')
    def _compute_end_datetime(self):
        for res in self:
            if res.start_datetime and res.duration_minutes:
                res.end_datetime = res.start_datetime + timedelta(minutes=res.duration_minutes)
            else:
                res.end_datetime = False

    def _inverse_end_datetime(self):
        for res in self:
            if res.start_datetime and res.end_datetime:
                res.duration_minutes = int(round(
                    (res.end_datetime - res.start_datetime).total_seconds() / 60.0))

    @api.depends('start_datetime', 'court_id.company_id.grass_timezone')
    def _compute_reservation_date(self):
        for res in self:
            if res.start_datetime:
                res.reservation_date = self._to_local(
                    res.start_datetime, res.court_id.company_id).date()
            else:
                res.reservation_date = False

    @api.model
    def _base_amount(self, minutes, prices):
        """Importe por ``minutes`` según tarifas: horas completas + media hora + minutos sueltos."""
        hours, rest = divmod(int(minutes), 60)
        amount = hours * prices['hour']
        if rest >= 30:
            amount += prices['half_hour'] or prices['hour'] / 2.0
            rest -= 30
        amount += rest * prices['extra_minute']
        return amount

    @api.model
    def _split_tax(self, base, company):
        """(subtotal, impuesto, total) según la configuración fiscal de la compañía."""
        currency = company.currency_id
        tax_rate = company.grass_tax_rate or 0.0
        if company.grass_prices_include_tax:
            total = currency.round(base)
            tax = currency.round(total * tax_rate / (100.0 + tax_rate))
            return total - tax, tax, total
        untaxed = currency.round(base)
        tax = currency.round(untaxed * tax_rate / 100.0)
        return untaxed, tax, untaxed + tax

    @api.depends('session_ids')
    def _compute_session_count(self):
        for res in self:
            res.session_count = len(res.session_ids)

    def _register_payment(self, vals):
        """Registra un pago de forma idempotente: la misma clave devuelve el pago ya existente."""
        self.ensure_one()
        if not self.env.user.has_group('grass_management.group_grass_receptionist'):
            raise AccessError(_("No tiene permiso para registrar pagos."))
        self.env.cr.execute("SELECT pg_advisory_xact_lock(%s, %s)", (7303, self.id))
        key = vals.get('idempotency_key')
        if key:
            existing = self.env['grass.payment'].search([('idempotency_key', '=', key)], limit=1)
            if existing:
                return existing
        return self.env['grass.payment'].create(dict(vals, reservation_id=self.id))

    def action_register_payment(self):
        self.ensure_one()
        if self.state not in ('reserved', 'confirmed', 'in_game', 'finished'):
            raise UserError(_("Reserve o confirme la reserva antes de cobrar."))
        if self.currency_id.is_zero(self.amount_balance) or self.amount_balance < 0:
            raise UserError(_("La reserva %s no tiene saldo pendiente.", self.name))
        return {
            'type': 'ir.actions.act_window', 'name': _('Registrar pago'),
            'res_model': 'grass.payment.wizard', 'view_mode': 'form', 'target': 'new',
            'context': {'default_reservation_id': self.id},
        }

    def action_view_payments(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _('Pagos'), 'res_model': 'grass.payment',
            'view_mode': 'list,form', 'domain': [('reservation_id', '=', self.id)],
        }

    def action_view_session(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _('Juego'), 'res_model': 'grass.session',
            'view_mode': 'form', 'res_id': self.session_ids[:1].id,
        }

    def action_start_game(self):
        self.ensure_one()
        self.env['grass.session'].action_start_game(self.id)
        return {'type': 'ir.actions.client', 'tag': 'grass_management.court_panel'}

    @api.depends('sale_ids.amount_total', 'sale_ids.state', 'sale_ids.payment_mode')
    def _compute_products(self):
        for res in self:
            charged = res.sale_ids.filtered(
                lambda s: s.state == 'confirmed' and s.payment_mode == 'reservation')
            res.amount_products = sum(charged.mapped('amount_total'))

    @api.depends('start_datetime', 'duration_minutes', 'court_id', 'amount_extra', 'amount_products')
    def _compute_amounts(self):
        for res in self:
            company = res.court_id.company_id or self.env.company
            currency = company.currency_id
            rule = self.env['grass.tariff.rule']
            rate = base = 0.0
            if res.court_id and res.start_datetime and res.duration_minutes > 0:
                prices = res.court_id._get_prices(res.start_datetime)
                rule = rule.browse(prices['rule_id'])
                rate = prices['hour']
                base = self._base_amount(res.duration_minutes, prices)
            untaxed, tax, total = self._split_tax(base, company)
            res.tariff_rule_id = rule
            res.rate_hour = rate
            res.amount_untaxed = untaxed
            res.amount_tax = tax
            res.amount_total = total + (res.amount_extra or 0.0) + (res.amount_products or 0.0)

    @api.depends('payment_ids.amount', 'payment_ids.state')
    def _compute_paid(self):
        for res in self:
            res.amount_paid = sum(res.payment_ids.filtered(lambda p: p.state == 'posted').mapped('amount'))

    @api.depends('amount_total', 'amount_paid')
    def _compute_balance(self):
        for res in self:
            res.amount_balance = res.amount_total - res.amount_paid

    @api.depends('amount_total', 'amount_paid')
    def _compute_payment_status(self):
        for res in self:
            currency = res.currency_id or self.env.company.currency_id
            if res.amount_total and currency.is_zero(res.amount_total - res.amount_paid):
                res.payment_status = 'paid'
            elif res.amount_paid > 0:
                res.payment_status = 'partial'
            else:
                res.payment_status = 'unpaid'

    @api.depends('payment_ids')
    def _compute_payment_count(self):
        for res in self:
            res.payment_count = len(res.payment_ids)

    @api.depends('start_datetime', 'end_datetime', 'court_id')
    def _compute_schedule_label(self):
        for res in self:
            res.schedule_label = res._format_local_range() if res.start_datetime and res.end_datetime else ''

    # ------------------------------------------------------------------
    # Validaciones
    # ------------------------------------------------------------------
    def _format_local_range(self):
        self.ensure_one()
        start = self._to_local(self.start_datetime, self.court_id.company_id)
        end = self._to_local(self.end_datetime, self.court_id.company_id)
        return "%s %s - %s" % (start.strftime('%d/%m/%Y'), start.strftime('%H:%M'), end.strftime('%H:%M'))

    @api.constrains('start_datetime', 'end_datetime', 'duration_minutes', 'court_id', 'state')
    def _check_schedule(self):
        for res in self:
            if not res.start_datetime or not res.end_datetime or res.end_datetime <= res.start_datetime:
                raise ValidationError(_("La hora de finalización debe ser posterior a la de inicio."))
            if res.state in ('finished', 'cancelled', 'no_show'):
                continue
            company = res.court_id.company_id
            if res.state in EDITABLE_STATES:
                if res.duration_minutes < company.grass_min_rental_minutes:
                    raise ValidationError(_(
                        "El tiempo mínimo de alquiler es de %s minutos.", company.grass_min_rental_minutes))
            if res.state in ('reserved', 'confirmed') and res.court_id.manual_status != 'active':
                raise ValidationError(_(
                    "La cancha %s no está operativa (mantenimiento o inactiva).", res.court_id.name))
            if res.state in BLOCKING_STATES:
                res._check_overlap()

    def _check_opening_hours(self):
        """Horario de atención. Se invoca desde create/write y no desde una restricción: en Odoo 19
        las restricciones corren como superusuario y ya no distinguirían al usuario real."""
        for res in self:
            if res.state not in EDITABLE_STATES or not res.start_datetime or not res.end_datetime:
                continue
            company = res.court_id.company_id
            start = self._to_local(res.start_datetime, company)
            end = self._to_local(res.end_datetime, company)
            midnight = start.replace(hour=0, minute=0, second=0, microsecond=0)
            start_h = (start - midnight).total_seconds() / 3600.0
            end_h = (end - midnight).total_seconds() / 3600.0
            if start_h < company.grass_opening_time or end_h > company.grass_closing_time:
                raise ValidationError(_(
                    "La reserva está fuera del horario de atención (%(open)s - %(close)s).",
                    open=self._float_to_time(company.grass_opening_time),
                    close=self._float_to_time(company.grass_closing_time)))

    @api.model
    def _float_to_time(self, value):
        hours, minutes = divmod(int(round(value * 60)), 60)
        return "%02d:%02d" % (hours, minutes)

    def _check_overlap(self):
        self.ensure_one()
        # Serializa las comprobaciones concurrentes sobre la misma cancha.
        self.env.cr.execute("SELECT pg_advisory_xact_lock(%s, %s)", (LOCK_NAMESPACE, self.court_id.id))
        conflict = self.sudo().search([
            ('id', '!=', self.id),
            ('court_id', '=', self.court_id.id),
            ('state', 'in', BLOCKING_STATES),
            ('start_datetime', '<', self.end_datetime),
            ('end_datetime', '>', self.start_datetime),
        ], limit=1)
        if conflict:
            raise ValidationError(_(
                "La cancha %(court)s ya está ocupada en ese horario por la reserva %(number)s (%(range)s).",
                court=self.court_id.name, number=conflict.name, range=conflict._format_local_range()))

    @api.constrains('amount_paid', 'amount_total', 'state')
    def _check_payment(self):
        for res in self:
            if res.state in EDITABLE_STATES and \
                    res.currency_id.compare_amounts(res.amount_paid, res.amount_total) > 0:
                raise ValidationError(_(
                    "El importe total no puede quedar por debajo de lo ya cobrado (%s).",
                    res.currency_id.format(res.amount_paid)))

    # ------------------------------------------------------------------
    # CRUD con control de permisos
    # ------------------------------------------------------------------
    @api.model_create_multi
    def create(self, vals_list):
        privileged = self.env.su
        for vals in vals_list:
            if vals.get('name', 'Nuevo') in ('Nuevo', False):
                vals['name'] = self.env['ir.sequence'].next_by_code('grass.reservation') or 'Nuevo'
            for field_name in PROTECTED_FIELDS:
                vals.pop(field_name, None)
            if not privileged:
                vals.pop('state', None)
        records = super().create(vals_list)
        if not privileged:
            records._check_opening_hours()
        return records

    def write(self, vals):
        if 'game_mode' in vals and any(
                res.session_ids and res.game_mode != vals['game_mode'] for res in self):
            raise ValidationError(_("El modo de juego no se puede cambiar con el juego iniciado."))
        if 'state' in vals and not self.env.su:
            raise AccessError(_("El estado solo puede cambiarse con los botones de la reserva."))
        if PROTECTED_FIELDS & set(vals) and not self.env.su:
            raise AccessError(_("Los importes calculados no pueden modificarse manualmente."))
        if SCHEDULE_FIELDS & set(vals):
            is_supervisor = self.env.user.has_group('grass_management.group_grass_supervisor')
            for res in self:
                if res.state not in EDITABLE_STATES:
                    raise UserError(_(
                        "No se puede modificar el horario de la reserva %(name)s en estado '%(state)s'.",
                        name=res.name, state=dict(self._fields['state'].selection)[res.state]))
                if res.state == 'confirmed' and not is_supervisor:
                    raise AccessError(_(
                        "Solo un supervisor puede modificar el horario de una reserva confirmada."))
        result = super().write(vals)
        if SCHEDULE_FIELDS & set(vals) and not self.env.su:
            self._check_opening_hours()
        return result

    @api.ondelete(at_uninstall=False)
    def _unlink_except_active(self):
        for res in self:
            if res.state not in ('quote', 'cancelled'):
                raise UserError(_("Solo se pueden eliminar cotizaciones o reservas canceladas."))

    # ------------------------------------------------------------------
    # Transiciones de estado
    # ------------------------------------------------------------------
    def _transition(self, new_state, allowed_from):
        for res in self:
            if res.state not in allowed_from:
                raise UserError(_(
                    "La reserva %(name)s no puede pasar a '%(new)s' desde '%(old)s'.",
                    name=res.name,
                    new=dict(self._fields['state'].selection)[new_state],
                    old=dict(self._fields['state'].selection)[res.state]))
        self.sudo().write({'state': new_state})  # permisos ya verificados por cada acción

    def action_reserve(self):
        self._transition('reserved', ('quote',))

    def action_confirm(self):
        self._transition('confirmed', ('reserved',))

    def action_cancel(self):
        if not self.env.user.has_group('grass_management.group_grass_supervisor') \
                and any(res.state == 'confirmed' for res in self):
            raise AccessError(_("Solo un supervisor puede cancelar una reserva confirmada."))
        previous = {res.id: res.state for res in self}
        self._transition('cancelled', EDITABLE_STATES)
        for res in self:
            self.env['grass.audit.log'].log('reservation_cancel', res, _("Reserva %s cancelada", res.name),
                details={'Estado previo': previous[res.id], 'Adelanto cobrado': res.amount_paid})
        for res in self.filtered(lambda r: r.amount_paid > 0):
            res.message_post(body=_(
                "Reserva cancelada con un adelanto de %s registrado: gestione la devolución o el crédito.",
                res.currency_id.format(res.amount_paid)))

    def action_no_show(self):
        if not self.env.user.has_group('grass_management.group_grass_supervisor'):
            now = fields.Datetime.now()
            if any(res.start_datetime > now for res in self):
                raise UserError(_("No se puede marcar 'No asistió' antes de la hora de inicio."))
        self._transition('no_show', ('reserved', 'confirmed'))
        for res in self:
            self.env['grass.audit.log'].log('reservation_no_show', res, _("Reserva %s marcada como No asistió", res.name))

    def action_reset_quote(self):
        if not self.env.user.has_group('grass_management.group_grass_supervisor'):
            raise AccessError(_("Solo un supervisor puede reabrir una reserva."))
        self._transition('quote', ('cancelled', 'no_show'))
        for res in self:
            self.env['grass.audit.log'].log('reservation_reopen', res, _("Reserva %s reabierta como cotización", res.name))

    # ------------------------------------------------------------------
    # Disponibilidad en tiempo real (grilla visual)
    # ------------------------------------------------------------------
    @api.model
    def get_availability(self, date_str=None):
        company = self.env.company
        tz = self._get_tz(company)
        now_utc = fields.Datetime.now()
        now_local = pytz.utc.localize(now_utc).astimezone(tz)
        day = fields.Date.to_date(date_str) if date_str else now_local.date()

        first = int(round(company.grass_opening_time * 60))
        last = int(round(company.grass_closing_time * 60))
        slots = []
        for minute in range(first, last, SLOT_MINUTES):
            start_local = tz.localize(datetime.combine(day, time()) + timedelta(minutes=minute))
            end_local = tz.localize(datetime.combine(day, time()) + timedelta(minutes=minute + SLOT_MINUTES))
            slots.append({
                'start': start_local.astimezone(pytz.utc).replace(tzinfo=None),
                'end': end_local.astimezone(pytz.utc).replace(tzinfo=None),
                'hour': start_local.hour,
            })

        header = []
        for slot in slots:
            if header and header[-1]['hour'] == slot['hour']:
                header[-1]['span'] += 1
            else:
                header.append({'hour': slot['hour'], 'label': "%02d:00" % slot['hour'], 'span': 1})

        courts = self.env['grass.court'].search([('company_id', '=', company.id)])
        reservations = self.env['grass.reservation']
        if slots and courts:
            reservations = self.sudo().search([
                ('court_id', 'in', courts.ids),
                ('state', 'in', BLOCKING_STATES),
                ('start_datetime', '<', slots[-1]['end']),
                ('end_datetime', '>', slots[0]['start']),
            ])
        by_court = {}
        for res in reservations:
            by_court.setdefault(res.court_id.id, []).append(res)

        mergeable = BLOCKING_STATES + ('maintenance',)
        rows = []
        for court in courts:
            cells = []
            for slot in slots:
                res = next((r for r in by_court.get(court.id, [])
                            if r.start_datetime < slot['end'] and r.end_datetime > slot['start']), None)
                if court.manual_status != 'active':
                    cell = {'status': 'maintenance', 'reservation_id': False, 'label': court.state_label()}
                elif res:
                    local_start = self._to_local(res.start_datetime, company)
                    local_end = self._to_local(res.end_datetime, company)
                    cell = {
                        'status': res.state, 'reservation_id': res.id,
                        'label': "%s (%s-%s)" % (res.partner_id.name, local_start.strftime('%H:%M'),
                                                 local_end.strftime('%H:%M')),
                    }
                elif slot['end'] <= now_utc:
                    cell = {'status': 'past', 'reservation_id': False, 'label': ''}
                else:
                    cell = {'status': 'free', 'reservation_id': False, 'label': ''}
                cell.update({'colspan': 1, 'start': fields.Datetime.to_string(slot['start'])})
                last_cell = cells[-1] if cells else None
                if last_cell and cell['status'] in mergeable and last_cell['status'] == cell['status'] \
                        and last_cell['reservation_id'] == cell['reservation_id']:
                    last_cell['colspan'] += 1
                else:
                    cells.append(cell)
            rows.append({'id': court.id, 'name': court.name, 'cells': cells})

        return {
            'date': fields.Date.to_string(day),
            'is_today': day == now_local.date(),
            'now': now_local.strftime('%H:%M'),
            'header': header,
            'courts': rows,
        }
