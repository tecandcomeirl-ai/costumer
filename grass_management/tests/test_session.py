from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError
from .common import isolate_from_demo
from odoo.tests.common import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestGrassSession(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        isolate_from_demo(cls.env)
        cls.company = cls.env.company
        cls.company.write({
            'grass_timezone': 'America/Lima', 'grass_opening_time': 8.0, 'grass_closing_time': 23.0,
            'grass_min_rental_minutes': 30, 'grass_billing_increment': 5, 'grass_grace_minutes': 5,
            'grass_alert_minutes': 10, 'grass_deduct_pauses': True, 'grass_tax_rate': 0.0,
        })
        Court = cls.env['grass.court']
        cls.court = Court.create({'name': 'S1', 'price_hour': 60, 'price_half_hour': 35, 'price_extra_minute': 1})
        cls.court2 = Court.create({'name': 'S2', 'price_hour': 50})
        cls.partner = cls.env['res.partner'].create({'name': 'Jugador Test'})
        cls.operator = new_test_user(cls.env, 'grass_op4', groups='grass_management.group_grass_operator')
        cls.receptionist = new_test_user(cls.env, 'grass_rec4', groups='grass_management.group_grass_receptionist')
        cls.supervisor = new_test_user(cls.env, 'grass_sup4', groups='grass_management.group_grass_supervisor')
        cls.Session = cls.env['grass.session']

    # --- utilidades ----------------------------------------------------
    def _cs(self, court):
        """Estado de la cancha sin caché: es un campo calculado que depende de la hora y de otros modelos."""
        court.invalidate_recordset(['state'])
        return court.state

    def _reservation(self, court=None, minutes=60, offset=timedelta(0), confirm=True):
        res = self.env['grass.reservation'].create({
            'partner_id': self.partner.id, 'court_id': (court or self.court).id,
            'start_datetime': fields.Datetime.now() + offset, 'duration_minutes': minutes})
        res.action_reserve()
        if confirm:
            res.action_confirm()
        return res

    def _start(self, user=None, **kwargs):
        res = self._reservation(**kwargs)
        session_id = self.Session.with_user(user or self.operator).action_start_game(res.id)
        return res, self.Session.browse(session_id)

    def _shift_start(self, session, seconds):
        """Simula que el juego empezó hace ``seconds`` segundos."""
        session.sudo().write({'started_at': fields.Datetime.now() - timedelta(seconds=seconds)})

    # --- inicio ---------------------------------------------------------
    def test_start_game(self):
        res, session = self._start()
        self.assertEqual(session.state, 'running')
        self.assertEqual(res.state, 'in_game')
        self.assertEqual(session.contracted_minutes, 60)
        self.assertEqual(session.event_ids.mapped('event_type'), ['start'])
        self.assertEqual(self._cs(self.court), 'playing')

    def test_start_rules(self):
        self._start()
        # Reserva correlativa en la misma cancha (empieza cuando termina la primera). El supervisor está
        # exento de la regla de "demasiado temprano", así que lo que se prueba es la cancha ocupada.
        other = self._reservation(minutes=30, offset=timedelta(minutes=60))
        with self.assertRaisesRegex(UserError, 'juego en curso'):
            self.Session.with_user(self.supervisor).action_start_game(other.id)
        quote = self.env['grass.reservation'].create({
            'partner_id': self.partner.id, 'court_id': self.court2.id,
            'start_datetime': fields.Datetime.now(), 'duration_minutes': 60})
        with self.assertRaises(UserError):             # cotización: no se puede iniciar
            self.Session.with_user(self.operator).action_start_game(quote.id)
        early = self._reservation(court=self.court2, offset=timedelta(days=3))
        with self.assertRaises(UserError):             # demasiado temprano
            self.Session.with_user(self.operator).action_start_game(early.id)

    def test_schedule_locked_while_playing(self):
        res, _session = self._start()
        with self.assertRaises(UserError):
            res.write({'duration_minutes': 120})

    # --- cálculo de tiempos ----------------------------------------------
    def test_metrics_and_time_up_state(self):
        _res, session = self._start()
        self._shift_start(session, 20 * 60)
        metrics = session._time_metrics()
        self.assertAlmostEqual(metrics['played'], 1200, delta=5)
        self.assertAlmostEqual(metrics['remaining'], 2400, delta=5)
        self.assertEqual(self._cs(self.court), 'playing')
        self._shift_start(session, 70 * 60)
        self.assertLess(session._time_metrics()['remaining'], 0)
        self.assertEqual(self._cs(self.court), 'time_up')

    def test_pause_resume_discounts_time(self):
        _res, session = self._start()
        self._shift_start(session, 600)
        session.with_user(self.operator).action_pause()
        self.assertEqual(session.state, 'paused')
        self.assertEqual(self._cs(self.court), 'playing')
        with self.assertRaises(UserError):
            session.with_user(self.operator).action_pause()
        session.sudo().paused_at = fields.Datetime.now() - timedelta(seconds=300)
        session.with_user(self.operator).action_resume()
        self.assertEqual(session.state, 'running')
        self.assertAlmostEqual(session.paused_seconds, 300, delta=5)
        self.assertAlmostEqual(session._time_metrics()['played'], 300, delta=5)
        self.assertEqual(session.event_ids.mapped('event_type'), ['start', 'pause', 'resume'])

    def test_pause_not_discounted_when_disabled(self):
        self.company.grass_deduct_pauses = False
        _res, session = self._start()
        self._shift_start(session, 600)
        session.with_user(self.operator).action_pause()
        session.sudo().paused_at = fields.Datetime.now() - timedelta(seconds=300)
        session.with_user(self.operator).action_resume()
        self.assertAlmostEqual(session._time_metrics()['played'], 600, delta=5)

    # --- tiempo adicional y prórroga -----------------------------------------
    def test_add_time(self):
        res, session = self._start()
        with self.assertRaises(AccessError):             # el operador no cobra tiempo extra
            session.with_user(self.operator).action_add_time(30)
        result = session.with_user(self.receptionist).action_add_time(30)
        self.assertEqual(result['minutes'], 30)
        self.assertEqual(result['amount'], 35)           # media hora de la tarifa
        self.assertEqual(res.amount_extra, 35)
        self.assertEqual(res.amount_total, 95)
        result = session.with_user(self.receptionist).action_add_time(7)
        self.assertEqual(result['minutes'], 10)          # redondeo al incremento de 5 min
        self.assertEqual(result['amount'], 10)
        self.assertEqual(res.amount_total, 105)
        self.assertAlmostEqual(session._time_metrics()['remaining'], (60 + 40) * 60, delta=5)
        with self.assertRaises(UserError):
            session.with_user(self.receptionist).action_add_time(0)

    def test_add_time_warns_about_next_reservation(self):
        _res, session = self._start(minutes=60)
        self._reservation(minutes=60, offset=timedelta(minutes=70))   # misma cancha, después
        result = session.with_user(self.receptionist).action_add_time(30)
        self.assertTrue(result['warning'])

    def test_extension_rules(self):
        _res, session = self._start()
        rec = session.with_user(self.receptionist)
        with self.assertRaises(UserError):
            rec.action_register_extension(5, '')
        rec.action_register_extension(5, 'Partido empatado')
        self.assertEqual(session.free_minutes, 5)
        with self.assertRaises(AccessError):             # supera la tolerancia de 5 min
            rec.action_register_extension(1, 'Otro minuto')
        session.with_user(self.supervisor).action_register_extension(10, 'Autorizado')
        self.assertEqual(session.free_minutes, 15)
        self.assertAlmostEqual(session._time_metrics()['remaining'], 75 * 60, delta=5)
        self.assertEqual(session.reservation_id.amount_extra, 0)   # la prórroga no se cobra

    # --- finalización ----------------------------------------------------
    def test_finish_bills_overrun_after_tolerance(self):
        res, session = self._start()
        self._shift_start(session, 4470)                 # 74,5 min: excede 14,5 min; 5 de tolerancia
        summary = session.with_user(self.operator).action_finish()
        self.assertEqual(session.state, 'finished')
        self.assertEqual(res.state, 'finished')
        self.assertEqual(summary['overrun_minutes'], 10)
        self.assertEqual(session.amount_overrun, 10)
        self.assertEqual(res.amount_extra, 10)
        self.assertEqual(res.amount_total, 70)
        self.assertEqual(res.amount_balance, 70)
        self.assertEqual(session.event_ids[-1].event_type, 'finish')
        with self.assertRaises(UserError):
            session.with_user(self.operator).action_finish()

    def test_finish_within_tolerance_is_free(self):
        res, session = self._start()
        self._shift_start(session, 3600 + 120)
        session.with_user(self.operator).action_finish()
        self.assertEqual(session.overrun_minutes, 0)
        self.assertEqual(res.amount_total, 60)

    def test_finish_while_paused(self):
        _res, session = self._start()
        self._shift_start(session, 1800)
        session.with_user(self.operator).action_pause()
        session.sudo().paused_at = fields.Datetime.now() - timedelta(seconds=600)
        session.with_user(self.operator).action_finish()
        self.assertAlmostEqual(session.paused_seconds, 600, delta=5)
        self.assertAlmostEqual(session.played_seconds, 1200, delta=5)
        self.assertFalse(session.paused_at)

    def test_court_is_free_after_finish(self):
        _res, session = self._start()
        session.with_user(self.operator).action_finish()
        self.assertEqual(self._cs(self.court), 'available')
        _res2, session2 = self._start(offset=timedelta(minutes=1))   # ya se puede iniciar otro juego
        self.assertEqual(session2.state, 'running')

    # --- trazabilidad y automatización ----------------------------------------
    def test_cron_logs_time_up_once_at_exact_time(self):
        _res, session = self._start()
        self._shift_start(session, 70 * 60)
        self.Session._cron_check_time_up()
        self.Session._cron_check_time_up()
        events = session.event_ids.filtered(lambda e: e.event_type == 'time_up')
        self.assertEqual(len(events), 1)
        expected = session.started_at + timedelta(minutes=60)
        self.assertAlmostEqual((events.timestamp - expected).total_seconds(), 0, delta=5)

    def test_events_are_immutable(self):
        _res, session = self._start()
        event = session.event_ids[0]
        with self.assertRaises(UserError):
            event.write({'note': 'manipulado'})
        with self.assertRaises(UserError):
            event.unlink()

    def test_sessions_cannot_be_edited_directly(self):
        _res, session = self._start()
        with self.assertRaises(AccessError):
            session.with_user(self.operator).write({'state': 'finished'})
        with self.assertRaises(AccessError):
            self.env['grass.session.event'].with_user(self.operator).create(
                {'session_id': session.id, 'event_type': 'pause'})

    # --- panel ------------------------------------------------------------
    def test_panel_data(self):
        _res, session = self._start()
        self._reservation(court=self.court2, offset=timedelta(minutes=10))
        data = self.Session.with_user(self.operator).get_panel_data()
        playing = next(c for c in data['courts'] if c['id'] == self.court.id)
        self.assertEqual(playing['session_id'], session.id)
        self.assertEqual(playing['state'], 'playing')
        self.assertTrue(playing['clock_running'])
        self.assertAlmostEqual(playing['remaining_seconds'], 3600, delta=5)
        waiting = next(c for c in data['courts'] if c['id'] == self.court2.id)
        self.assertEqual(waiting['state'], 'reserved')
        self.assertTrue(waiting['next']['can_start'])
        self.assertFalse(data['perms']['money'])
        data_rec = self.Session.with_user(self.receptionist).get_panel_data()
        self.assertTrue(data_rec['perms']['money'])
        self.assertEqual(data['alert_minutes'], 10)
