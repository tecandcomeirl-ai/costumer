import logging
import math
from datetime import timedelta

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError

_logger = logging.getLogger(__name__)

LOCK_NAMESPACE = 7302
START_EARLY_MINUTES = 30      # tolerancia para iniciar antes de la hora programada
MAX_ADD_MINUTES = 240
GROUP_OPERATE = 'grass_management.group_grass_operator'      # iniciar, pausar, reanudar, finalizar
GROUP_MONEY = 'grass_management.group_grass_receptionist'    # agregar tiempo / prórroga
GROUP_SUPERVISOR = 'grass_management.group_grass_supervisor'


class GrassSession(models.Model):
    """Una sesión de juego por reserva. El servidor es la única fuente de verdad del tiempo."""
    _name = 'grass.session'
    _description = 'Sesión de juego'
    _order = 'started_at desc, id desc'

    name = fields.Char(related='reservation_id.name', store=True, string='N.º de reserva')
    reservation_id = fields.Many2one(
        'grass.reservation', string='Reserva', required=True, index=True, ondelete='restrict')
    court_id = fields.Many2one(related='reservation_id.court_id', store=True, index=True)
    partner_id = fields.Many2one(related='reservation_id.partner_id', store=True)
    company_id = fields.Many2one(related='reservation_id.company_id', store=True, index=True)
    currency_id = fields.Many2one(related='company_id.currency_id')

    state = fields.Selection([
        ('running', 'En juego'),
        ('paused', 'Pausado'),
        ('finished', 'Finalizado'),
    ], string='Estado', default='running', required=True, index=True)
    user_id = fields.Many2one('res.users', string='Iniciado por', default=lambda self: self.env.user,
                              copy=False, readonly=True, index=True)
    started_at = fields.Datetime(string='Inicio real', required=True, copy=False)
    paused_at = fields.Datetime(string='Pausado desde', copy=False)
    finished_at = fields.Datetime(string='Fin real', copy=False)
    paused_seconds = fields.Float(string='Segundos en pausa (acumulado)', default=0.0, copy=False)

    contracted_minutes = fields.Integer(string='Minutos contratados', required=True)
    extra_minutes = fields.Integer(string='Minutos agregados (facturados)', default=0)
    free_minutes = fields.Integer(string='Minutos de prórroga (cortesía)', default=0)
    overrun_minutes = fields.Integer(string='Minutos excedidos facturados', default=0)
    played_seconds = fields.Float(string='Tiempo jugado (s)', copy=False)
    played_minutes = fields.Float(string='Tiempo jugado (min)', compute='_compute_played_minutes', digits=(8, 1))

    amount_added = fields.Monetary(string='Importe por tiempo agregado', default=0.0)
    amount_overrun = fields.Monetary(string='Importe por exceso', default=0.0)
    amount_extra = fields.Monetary(
        string='Importe adicional total', compute='_compute_amount_extra', store=True)
    time_up_notified = fields.Boolean(default=False, copy=False)
    event_ids = fields.One2many('grass.session.event', 'session_id', string='Eventos')

    _reservation_uniq = models.Constraint(
        'UNIQUE(reservation_id)', 'La reserva ya tiene un juego registrado.')

    def init(self):
        super().init()
        # Una sola sesión activa (en juego o pausada) por cancha, garantizado en la base de datos.
        self.env.cr.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS grass_session_court_active_uniq
            ON grass_session (court_id) WHERE state IN ('running', 'paused')""")

    # ------------------------------------------------------------------
    # Cálculo de tiempos (siempre en el servidor)
    # ------------------------------------------------------------------
    def _time_metrics(self, now=None):
        """Tiempos en segundos. ``remaining`` negativo = tiempo excedido."""
        self.ensure_one()
        now = now or fields.Datetime.now()
        end = self.finished_at or now
        paused = self.paused_seconds or 0.0
        if self.state == 'paused' and self.paused_at:
            paused += max((end - self.paused_at).total_seconds(), 0.0)
        gross = max((end - self.started_at).total_seconds(), 0.0)
        played = max(gross - paused, 0.0) if self.company_id.grass_deduct_pauses else gross
        budget = (self.contracted_minutes + self.extra_minutes + self.free_minutes) * 60.0
        return {'played': played, 'remaining': budget - played, 'budget': budget,
                'paused': paused, 'gross': gross}

    def _extra_charge(self, minutes):
        """(minutos redondeados al incremento facturable, importe con impuestos)."""
        self.ensure_one()
        company = self.company_id
        increment = max(company.grass_billing_increment, 1)
        minutes = int(math.ceil(minutes / float(increment)) * increment)
        prices = self.court_id._get_prices(self.started_at)
        reservation = self.reservation_id
        base = reservation._base_amount(minutes, prices)
        return minutes, reservation._split_tax(base, company)[2]

    def _overrun_billing(self, metrics):
        """Exceso facturable: los primeros minutos de tolerancia no se cobran."""
        self.ensure_one()
        over = -metrics['remaining']
        grace = (self.company_id.grass_grace_minutes or 0) * 60.0
        if over <= grace:
            return 0, 0.0
        return self._extra_charge(math.ceil((over - grace) / 60.0))

    @api.depends('amount_added', 'amount_overrun')
    def _compute_amount_extra(self):
        for session in self:
            session.amount_extra = session.amount_added + session.amount_overrun

    @api.depends('state', 'started_at', 'finished_at', 'paused_seconds', 'paused_at')
    def _compute_played_minutes(self):
        for session in self:
            session.played_minutes = (
                session._time_metrics()['played'] / 60.0 if session.started_at else 0.0)

    # ------------------------------------------------------------------
    # Utilidades internas
    # ------------------------------------------------------------------
    def _require(self, group):
        if not self.env.user.has_group(group):
            raise AccessError(_("No tiene permiso para realizar esta acción."))

    def _locked(self):
        """Devuelve la sesión (sudo) bloqueando su fila: evita que dos clics simultáneos se pisen."""
        self.ensure_one()
        self.check_access('read')
        self.env.cr.execute("SELECT id FROM grass_session WHERE id = %s FOR UPDATE", (self.id,))
        session = self.sudo()
        session.invalidate_recordset()
        return session

    def _log(self, event_type, minutes=0, amount=0.0, note=False, timestamp=None):
        vals = {'session_id': self.id, 'event_type': event_type, 'minutes': minutes,
                'amount': amount, 'note': note, 'user_id': self.env.user.id}
        if timestamp:
            vals['timestamp'] = timestamp
        return self.env['grass.session.event'].sudo().create(vals)

    def _format_money(self, amount):
        return self.currency_id.format(amount)

    # ------------------------------------------------------------------
    # Acciones
    # ------------------------------------------------------------------
    @api.model
    def action_start_game(self, reservation_id):
        self._require(GROUP_OPERATE)
        reservation = self.env['grass.reservation'].browse(reservation_id)
        reservation.check_access('read')
        reservation = reservation.sudo()
        court = reservation.court_id
        self.env.cr.execute("SELECT pg_advisory_xact_lock(%s, %s)", (LOCK_NAMESPACE, court.id))
        reservation.invalidate_recordset()
        if reservation.state not in ('reserved', 'confirmed'):
            raise UserError(_("Solo se puede iniciar el juego de una reserva en estado Reservada o Confirmada."))
        if court.manual_status != 'active':
            raise UserError(_("La cancha %s no está operativa.", court.name))
        now = fields.Datetime.now()
        if not self.env.user.has_group(GROUP_SUPERVISOR):
            if now < reservation.start_datetime - timedelta(minutes=START_EARLY_MINUTES):
                raise UserError(_(
                    "Aún es temprano: el juego puede iniciarse hasta %s minutos antes de la hora programada.",
                    START_EARLY_MINUTES))
            if now > reservation.end_datetime:
                raise UserError(_(
                    "El horario de esta reserva ya terminó. Solicite a un supervisor que la gestione."))
        if self.sudo().search_count([('court_id', '=', court.id), ('state', 'in', ('running', 'paused'))]):
            raise UserError(_("La cancha %s ya tiene un juego en curso.", court.name))
        session = self.sudo().create({
            'reservation_id': reservation.id,
            'started_at': now,
            'contracted_minutes': reservation.duration_minutes,
        })
        session._log('start', minutes=reservation.duration_minutes, timestamp=now)
        reservation.write({'state': 'in_game'})
        return session.id

    def action_pause(self):
        self._require(GROUP_OPERATE)
        session = self._locked()
        if session.state != 'running':
            raise UserError(_("Solo se puede pausar un juego en curso."))
        now = fields.Datetime.now()
        session.write({'state': 'paused', 'paused_at': now})
        session._log('pause', timestamp=now)
        return True

    def action_resume(self):
        self._require(GROUP_OPERATE)
        session = self._locked()
        if session.state != 'paused':
            raise UserError(_("El juego no está en pausa."))
        now = fields.Datetime.now()
        paused_for = max((now - session.paused_at).total_seconds(), 0.0)
        session.write({'state': 'running', 'paused_at': False,
                       'paused_seconds': session.paused_seconds + paused_for})
        session._log('resume', timestamp=now, note=_("Pausa de %s s", int(paused_for)))
        return True

    def action_add_time(self, minutes):
        """Agrega tiempo facturable. Devuelve un aviso si choca con la siguiente reserva."""
        self._require(GROUP_MONEY)
        session = self._locked()
        if session.state not in ('running', 'paused'):
            raise UserError(_("Solo se puede agregar tiempo a un juego activo."))
        minutes = int(minutes)
        if not 0 < minutes <= MAX_ADD_MINUTES:
            raise UserError(_("Indique entre 1 y %s minutos.", MAX_ADD_MINUTES))
        minutes, amount = session._extra_charge(minutes)
        session.write({
            'extra_minutes': session.extra_minutes + minutes,
            'amount_added': session.amount_added + amount,
            'time_up_notified': False,
        })
        session.reservation_id.write({'amount_extra': session.amount_added})
        session._log('add_time', minutes=minutes, amount=amount)
        return {'minutes': minutes, 'amount': amount, 'amount_label': session._format_money(amount),
                'warning': session._next_conflict_warning()}

    def action_register_extension(self, minutes, note):
        """Prórroga: minutos de cortesía sin cobro, siempre con motivo registrado."""
        self._require(GROUP_MONEY)
        session = self._locked()
        if session.state not in ('running', 'paused'):
            raise UserError(_("Solo se puede registrar una prórroga en un juego activo."))
        minutes = int(minutes)
        note = (note or '').strip()
        if minutes <= 0:
            raise UserError(_("Indique los minutos de la prórroga."))
        if not note:
            raise UserError(_("Indique el motivo de la prórroga."))
        limit = session.company_id.grass_grace_minutes
        if session.free_minutes + minutes > limit and not self.env.user.has_group(GROUP_SUPERVISOR):
            raise AccessError(_(
                "La prórroga acumulada supera la tolerancia de %s minutos: requiere un supervisor.", limit))
        if session.free_minutes + minutes > limit:
            self.env['grass.audit.log'].log('override', session, _(
                "Prórroga de %(minutes)s min autorizada por encima de la tolerancia (%(limit)s min)",
                minutes=minutes, limit=limit), details={'Motivo': note})
        session.write({'free_minutes': session.free_minutes + minutes, 'time_up_notified': False})
        session._log('extension', minutes=minutes, note=note)
        return {'minutes': minutes, 'warning': session._next_conflict_warning()}

    def action_finish(self):
        self._require(GROUP_OPERATE)
        session = self._locked()
        if session.state not in ('running', 'paused'):
            raise UserError(_("El juego ya fue finalizado."))
        now = fields.Datetime.now()
        vals = {'state': 'finished', 'finished_at': now, 'paused_at': False}
        if session.state == 'paused' and session.paused_at:
            vals['paused_seconds'] = session.paused_seconds + max((now - session.paused_at).total_seconds(), 0.0)
        session.write(vals)
        metrics = session._time_metrics(now)
        over_minutes, over_amount = session._overrun_billing(metrics)
        session.write({'played_seconds': metrics['played'], 'overrun_minutes': over_minutes,
                       'amount_overrun': over_amount})
        reservation = session.reservation_id
        reservation.write({'state': 'finished', 'amount_extra': session.amount_added + over_amount})
        session._log('finish', minutes=over_minutes, amount=over_amount, timestamp=now,
                     note=_("Jugado: %s min", int(round(metrics['played'] / 60.0))))
        return {
            'reservation_id': reservation.id,
            'played_minutes': int(round(metrics['played'] / 60.0)),
            'overrun_minutes': over_minutes,
            'amount_extra': session.amount_extra,
            'amount_total': reservation.amount_total,
            'amount_total_label': session._format_money(reservation.amount_total),
            'balance': reservation.amount_balance,
            'balance_label': session._format_money(reservation.amount_balance),
        }

    def _next_conflict_warning(self):
        self.ensure_one()
        now = fields.Datetime.now()
        remaining = self._time_metrics(now)['remaining']
        projected_end = now + timedelta(seconds=max(remaining, 0))
        nxt = self.env['grass.reservation'].sudo().search([
            ('court_id', '=', self.court_id.id), ('id', '!=', self.reservation_id.id),
            ('state', 'in', ('reserved', 'confirmed')),
            ('start_datetime', '<', projected_end), ('end_datetime', '>', now),
        ], order='start_datetime', limit=1)
        if not nxt:
            return False
        local = self.env['grass.reservation']._to_local(nxt.start_datetime, self.company_id)
        return _("Atención: este tiempo se cruza con la reserva %(name)s de %(partner)s, programada a las %(time)s.",
                 name=nxt.name, partner=nxt.partner_id.name, time=local.strftime('%H:%M'))

    @api.model
    def quote_extra(self, session_id, minutes):
        """Vista previa del importe de agregar ``minutes`` (no modifica nada)."""
        self._require(GROUP_MONEY)
        record = self.browse(session_id)
        record.check_access('read')
        minutes = int(minutes)
        if not 0 < minutes <= MAX_ADD_MINUTES:
            return {'minutes': 0, 'amount': 0.0, 'amount_label': ''}
        rounded, amount = record.sudo()._extra_charge(minutes)
        return {'minutes': rounded, 'amount': amount, 'amount_label': record.sudo()._format_money(amount)}

    # ------------------------------------------------------------------
    # Automatización
    # ------------------------------------------------------------------
    @api.model
    def _cron_check_time_up(self):
        """Registra, una sola vez, el instante exacto en que se cumplió el tiempo contratado."""
        now = fields.Datetime.now()
        sessions = self.search([('state', 'in', ('running', 'paused')), ('time_up_notified', '=', False)])
        for session in sessions:
            remaining = session._time_metrics(now)['remaining']
            if remaining <= 0:
                session._log('time_up', timestamp=now + timedelta(seconds=remaining),
                             note=_("Tiempo contratado cumplido"))
                session.time_up_notified = True

    # ------------------------------------------------------------------
    # Datos del panel de canchas
    # ------------------------------------------------------------------
    @api.model
    def get_panel_data(self):
        self._require(GROUP_OPERATE)
        company = self.env.company
        Reservation = self.env['grass.reservation']
        now = fields.Datetime.now()
        user = self.env.user
        is_supervisor = user.has_group(GROUP_SUPERVISOR)
        today_local = Reservation._to_local(now, company).date()

        def label(dt):
            local = Reservation._to_local(dt, company)
            return local.strftime('%H:%M') if local.date() == today_local else local.strftime('%d/%m %H:%M')

        courts = self.env['grass.court'].search([('company_id', '=', company.id)])
        states = {court.id: court.state for court in courts}
        sessions = self.sudo().search([('court_id', 'in', courts.ids), ('state', 'in', ('running', 'paused'))])
        session_by_court = {s.court_id.id: s for s in sessions}
        upcoming = Reservation.sudo().search([
            ('court_id', 'in', courts.ids), ('state', 'in', ('reserved', 'confirmed')),
            ('end_datetime', '>', now), ('start_datetime', '<', now + timedelta(hours=24)),
        ], order='start_datetime')
        next_by_court = {}
        for res in upcoming:
            next_by_court.setdefault(res.court_id.id, res)

        rows = []
        for court in courts:
            item = {'id': court.id, 'name': court.name, 'capacity': court.capacity,
                    'state': states[court.id], 'session_id': False, 'next': False}
            session = session_by_court.get(court.id)
            if session:
                metrics = session._time_metrics(now)
                res = session.reservation_id
                _over_min, over_amount = session._overrun_billing(metrics)
                amount = res.amount_total + over_amount
                item.update({
                    'session_id': session.id, 'session_state': session.state,
                    'reservation_id': res.id, 'reservation_name': res.name,
                    'partner': res.partner_id.name, 'phone': res.customer_phone or '',
                    'game_mode': res.game_mode,
                    'scheduled_start': label(res.start_datetime), 'scheduled_end': label(res.end_datetime),
                    'started_label': label(session.started_at),
                    'elapsed_seconds': metrics['played'], 'remaining_seconds': metrics['remaining'],
                    'clock_running': session.state == 'running' or not company.grass_deduct_pauses,
                    'contracted_minutes': session.contracted_minutes,
                    'extra_minutes': session.extra_minutes, 'free_minutes': session.free_minutes,
                    'amount_running': amount, 'amount_label': session._format_money(amount),
                })
            else:
                nxt = next_by_court.get(court.id)
                if nxt:
                    can_start = is_supervisor or (
                        nxt.start_datetime - timedelta(minutes=START_EARLY_MINUTES) <= now <= nxt.end_datetime)
                    item['next'] = {
                        'reservation_id': nxt.id, 'name': nxt.name, 'partner': nxt.partner_id.name,
                        'phone': nxt.customer_phone or '', 'start_label': label(nxt.start_datetime),
                        'end_label': label(nxt.end_datetime), 'can_start': can_start,
                        'balance_label': nxt.currency_id.format(nxt.amount_balance),
                    }
            rows.append(item)

        return {
            'courts': rows,
            'alert_minutes': company.grass_alert_minutes,
            'cash': self.env['grass.cash.session'].get_cash_status(),
            'default_start': fields.Datetime.to_string(now.replace(second=0, microsecond=0)),
            'perms': {
                'operate': True,
                'money': user.has_group(GROUP_MONEY),
                'reserve': user.has_group(GROUP_MONEY),
                'supervisor': is_supervisor,
            },
        }
