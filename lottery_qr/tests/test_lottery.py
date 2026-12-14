from datetime import timedelta

from odoo import fields
from odoo.addons.point_of_sale.tests.common import TestPoSCommon
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import HttpCase, TransactionCase, new_test_user, tagged

from ..controllers import main as controller

# Valores calculados por el algoritmo de JavaScript (static/src/js/lottery_code.js) con Node:
# el recibo del POS y el servidor deben producir exactamente el mismo código.
UUID_1 = '1b4e28ba-2fa1-11d2-883f-0016d3cca427'
GOLDEN_CODES = {
    (UUID_1, 0): 'PW6LF4F8ST', (UUID_1, 1): '62MJVVX5X2', (UUID_1, 2): 'M54HBPF249', (UUID_1, 5): '3GHCL3XSLW',
    ('ffffffff-ffff-4fff-bfff-ffffffffffff', 0): '999999999W',
    ('ffffffff-ffff-4fff-bfff-ffffffffffff', 1): 'RDQ8P3R7E5',
    ('00000000-0000-4000-8000-000000000000', 0): 'AAAAAAAAAE',
    ('00000000-0000-4000-8000-000000000000', 1): 'RDQ8P3R7FM',
    ('a3bb189e-8bf9-3888-9912-ace4e6543002', 0): 'T5YGE8TR6V',
}
ALPHABET = set('ABCDEFGHJKLMNPQRSTUVWXYZ23456789')


class LotteryCommon:

    @classmethod
    def _make_campaign(cls, env, products=None, prizes=(('Premio 1', 1, 0),), state='running', ended=True, **vals):
        """`ended=True`: campaña ya terminada (permite sortear); `False`: vigente hoy (permite emitir tickets)."""
        today = fields.Date.context_today(env['lottery.campaign'])
        dates = ({'date_start': today - timedelta(days=30), 'date_end': today - timedelta(days=1)} if ended
                 else {'date_start': today - timedelta(days=5), 'date_end': today + timedelta(days=5)})
        return env['lottery.campaign'].sudo().create({
            'name': 'Campaña Prueba', 'claim_deadline_days': 30, 'state': state, **dates,
            'product_ids': [(6, 0, products.ids)] if products else [],
            'prize_ids': [(0, 0, {'name': name, 'quantity': qty, 'substitutes': subs}) for name, qty, subs in prizes],
            **vals})


@tagged('post_install', '-at_install')
class TestLotteryTickets(LotteryCommon, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = new_test_user(cls.env, 'lot_user', groups='lottery_qr.group_lottery_user')
        cls.manager = new_test_user(cls.env, 'lot_manager', groups='lottery_qr.group_lottery_manager')
        cls.pos_user = new_test_user(cls.env, 'lot_pos', groups='point_of_sale.group_pos_user')
        cls.campaign = cls._make_campaign(cls.env, prizes=(('TV', 1, 0), ('Cupón', 2, 0)))
        cls.Ticket = cls.env['lottery.ticket']

    def _tickets(self, count=1, **vals):
        return self.Ticket.create([dict(campaign_id=self.campaign.id, **vals) for _i in range(count)])

    # --- códigos ---------------------------------------------------------------------
    def test_code_is_random_unique_and_readable(self):
        tickets = self._tickets(50)
        codes = tickets.mapped('code')
        self.assertEqual(len(set(codes)), 50)
        for code in codes:
            self.assertEqual(len(code), 10)
            self.assertTrue(set(code) <= ALPHABET, code)
        self.assertRegex(tickets[0].display_code, r'^[A-Z2-9]{5}-[A-Z2-9]{5}$')
        self.assertTrue(tickets[0].name.startswith('LOT-'))

    def test_code_from_uuid_matches_javascript(self):
        for (order_uuid, index), expected in GOLDEN_CODES.items():
            self.assertEqual(self.Ticket._code_from_uuid(order_uuid, index), expected, (order_uuid, index))

    def test_codes_of_one_order_are_distinct(self):
        codes = {self.Ticket._code_from_uuid(UUID_1, index) for index in range(10)}
        self.assertEqual(len(codes), 10)

    def test_code_is_unique_in_database(self):
        ticket = self._tickets()
        with self.assertRaises(Exception), self.cr.savepoint():
            self.Ticket.create({'campaign_id': self.campaign.id, 'code': ticket.code})

    def test_public_lookup(self):
        ticket = self._tickets()
        for raw in (ticket.code, ticket.code.lower(), ticket.display_code, ' %s ' % ticket.display_code.lower()):
            self.assertEqual(self.Ticket._find_public(raw), ticket, raw)
        self.assertFalse(self.Ticket._find_public('ZZZZZ-ZZZZZ'))
        self.assertFalse(self.Ticket._find_public(''))
        self.assertFalse(self.Ticket._find_public(False))
        self.assertFalse(self.Ticket._find_public(ticket.name))
        ticket.legacy_name_lookup = True
        self.assertEqual(self.Ticket._find_public(ticket.name.lower()), ticket)

    def test_qr_is_generated_on_demand(self):
        ticket = self._tickets()
        self.assertTrue(ticket.qr_image)
        self.assertFalse(self.env['ir.attachment'].search_count(
            [('res_model', '=', 'lottery.ticket'), ('res_id', '=', ticket.id)]))
        self.env['ir.config_parameter'].sudo().set_param('web.base.url', 'https://sorteos.example.com')
        ticket.invalidate_recordset(['qr_image'])
        changed = ticket.qr_image
        self.env['ir.config_parameter'].sudo().set_param('web.base.url', 'https://otro.example.com')
        ticket.invalidate_recordset(['qr_image'])
        self.assertNotEqual(changed, ticket.qr_image)

    # --- los tickets no se pueden alterar a mano ------------------------------------------
    def test_nobody_edits_tickets_directly(self):
        ticket = self._tickets()
        prize = self.campaign.prize_ids[0]
        for who in (self.user, self.manager):
            with self.assertRaises(AccessError, msg=who.login):
                ticket.with_user(who).write({'state': 'winner', 'prize_id': prize.id})
            with self.assertRaises(AccessError, msg=who.login):
                ticket.with_user(who).unlink()
            with self.assertRaises(AccessError, msg=who.login):
                self.Ticket.with_user(who).create({'campaign_id': self.campaign.id})
        self.assertEqual(ticket.state, 'pending')

    def test_pos_user_reads_campaigns_but_not_tickets(self):
        self.assertTrue(self.env['lottery.campaign'].with_user(self.pos_user).has_access('read'))
        self.assertFalse(self.Ticket.with_user(self.pos_user).has_access('read'))

    # --- reclamo, plazo y vencimiento ----------------------------------------------------------
    def test_claim_records_who_and_when(self):
        winner = self._tickets()
        winner.sudo().write({'state': 'winner'})
        pending = self._tickets()
        with self.assertRaises(UserError):
            pending.with_user(self.user).action_claim()
        with self.assertRaises(AccessError):
            winner.with_user(self.pos_user).action_claim()
        winner.with_user(self.user).action_claim()
        self.assertEqual(winner.state, 'claimed')
        self.assertEqual(winner.claimed_by, self.user)
        self.assertTrue(winner.claimed_date)
        with self.assertRaises(UserError):
            winner.with_user(self.user).action_claim()

    def test_claim_after_deadline_is_refused(self):
        today = fields.Date.context_today(self.Ticket)
        late = self._tickets()
        late.sudo().write({'state': 'winner', 'claim_deadline': today - timedelta(days=1)})
        with self.assertRaisesRegex(UserError, 'plazo'):
            late.with_user(self.user).action_claim()
        self.assertEqual(late.state, 'winner')
        on_time = self._tickets()
        on_time.sudo().write({'state': 'winner', 'claim_deadline': today})       # el último día aún vale
        on_time.with_user(self.user).action_claim()
        self.assertEqual(on_time.state, 'claimed')

    def test_cron_expires_unclaimed_prizes(self):
        today = fields.Date.context_today(self.Ticket)
        late, fine, no_deadline = self._tickets(3)
        late.sudo().write({'state': 'winner', 'claim_deadline': today - timedelta(days=1)})
        fine.sudo().write({'state': 'winner', 'claim_deadline': today + timedelta(days=1)})
        no_deadline.sudo().write({'state': 'winner'})
        self.Ticket._cron_expire_tickets()
        self.assertEqual((late.state, fine.state, no_deadline.state), ('expired', 'winner', 'winner'))

    # --- anulación ----------------------------------------------------------------------------
    def test_cancel(self):
        ticket = self._tickets()
        with self.assertRaises(AccessError):
            ticket.with_user(self.user).action_cancel('compra devuelta')
        with self.assertRaises(UserError):
            ticket.with_user(self.manager).action_cancel('  ')
        ticket.with_user(self.manager).action_cancel('compra devuelta')
        self.assertEqual((ticket.state, ticket.cancel_reason), ('cancelled', 'compra devuelta'))
        with self.assertRaises(UserError):
            ticket.with_user(self.manager).action_cancel('otra vez')
        claimed = self._tickets()
        claimed.sudo().write({'state': 'claimed'})
        with self.assertRaises(UserError):
            claimed.with_user(self.manager).action_cancel('tarde')

    def test_cancel_wizard(self):
        ticket = self._tickets()
        wizard = self.env['lottery.ticket.cancel.wizard'].with_user(self.manager).with_context(
            active_ids=ticket.ids).create({'reason': 'devolución'})
        wizard.action_confirm()
        self.assertEqual(ticket.state, 'cancelled')


@tagged('post_install', '-at_install')
class TestLotteryCampaignRules(LotteryCommon, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manager = new_test_user(cls.env, 'lot_manager2', groups='lottery_qr.group_lottery_manager')
        cls.user = new_test_user(cls.env, 'lot_user2', groups='lottery_qr.group_lottery_user')
        cls.product = cls.env['product.product'].create({'name': 'Prod Regla', 'list_price': 10})

    def test_date_constraints(self):
        today = fields.Date.context_today(self.env['lottery.campaign'])
        with self.assertRaisesRegex(ValidationError, 'fin'):
            self._make_campaign(self.env, state='draft', date_start=today, date_end=today - timedelta(days=1))
        campaign = self._make_campaign(self.env, state='draft', ended=False)
        with self.assertRaisesRegex(ValidationError, 'sorteo'):
            campaign.draw_date = campaign.date_end - timedelta(days=1)
        campaign.draw_date = campaign.date_end                     # el mismo día de fin es válido

    def test_rule_constraints(self):
        campaign = self._make_campaign(self.env, state='draft')
        with self.assertRaises(ValidationError):
            campaign.write({'ticket_mode': 'per_amount', 'amount_per_ticket': 0})
        with self.assertRaises(ValidationError):
            campaign.max_tickets_per_order = 0
        with self.assertRaises(ValidationError):
            campaign.min_amount = -1
        with self.assertRaises(Exception), self.cr.savepoint():
            self.env['lottery.prize'].create({'name': 'Cero', 'campaign_id': campaign.id, 'quantity': 0})

    def test_ticket_quantity(self):
        per_order = self._make_campaign(self.env, state='draft', min_amount=20)
        self.assertEqual([per_order._ticket_quantity(x) for x in (0, 19.99, 20, 500)], [0, 0, 1, 1])
        per_amount = self._make_campaign(self.env, state='draft', ticket_mode='per_amount', amount_per_ticket=50,
                                         max_tickets_per_order=3, min_amount=20)
        self.assertEqual([per_amount._ticket_quantity(x) for x in (0, 19.99, 20, 49.99, 50, 149.99, 150, 500)],
                         [0, 0, 0, 0, 1, 2, 3, 3])
        self.assertEqual(per_amount._ticket_quantity(0.1 + 0.2), 0)

    def test_rules_are_locked_once_started(self):
        campaign = self._make_campaign(self.env, products=self.product, state='draft', ended=False)
        campaign.with_user(self.manager).write({'min_amount': 5})              # en borrador, libre
        campaign.with_user(self.manager).action_start()
        for vals in ({'min_amount': 0}, {'ticket_mode': 'per_amount'}, {'date_start': fields.Date.today()},
                     {'product_ids': [(5, 0, 0)]}, {'require_partner': True}, {'max_tickets_per_partner': 2}):
            with self.assertRaisesRegex(UserError, 'ya se inició', msg=str(vals)):
                campaign.with_user(self.manager).write(vals)
        campaign.with_user(self.manager).write({'date_end': campaign.date_end + timedelta(days=3),
                                                'claim_deadline_days': 10, 'name': 'Renombrada'})

    def test_start_requires_prizes_and_products(self):
        empty = self.env['lottery.campaign'].create({
            'name': 'Vacía', 'date_start': '2026-01-01', 'date_end': '2026-01-31', 'state': 'draft'})
        with self.assertRaisesRegex(UserError, 'premio'):
            empty.with_user(self.manager).action_start()
        with_prize = self._make_campaign(self.env, state='draft')
        with self.assertRaisesRegex(UserError, 'producto'):
            with_prize.with_user(self.manager).action_start()
        with self.assertRaises(AccessError):
            with_prize.with_user(self.user).action_start()

    def test_lifecycle_cron(self):
        auto = self._make_campaign(self.env, products=self.product, state='draft', ended=False, auto_start=True)
        manual = self._make_campaign(self.env, products=self.product, state='draft', ended=False)
        future = self._make_campaign(self.env, products=self.product, state='draft', ended=False, auto_start=True)
        future.sudo().date_start = fields.Date.context_today(future) + timedelta(days=2)
        self.env['lottery.campaign']._cron_lifecycle()
        self.assertEqual((auto.state, manual.state, future.state), ('running', 'draft', 'draft'))

    def test_cron_closes_finished_campaigns_only(self):
        campaign = self._make_campaign(self.env, products=self.product, prizes=(('Premio', 1, 0),))
        campaign.sudo().ticket_ids.create([{'campaign_id': campaign.id}, {'campaign_id': campaign.id}])
        campaign.with_user(self.manager).action_draw_winners()
        self.env['lottery.campaign']._cron_lifecycle()
        self.assertEqual(campaign.state, 'drawn')                               # hay un premio por reclamar
        winner = campaign.ticket_ids.filtered(lambda t: t.state == 'winner')
        winner.with_user(self.user).action_claim()
        self.env['lottery.campaign']._cron_lifecycle()
        self.assertEqual(campaign.state, 'closed')

    def test_company_isolation(self):
        other = self.env['res.company'].create({'name': 'Otra sede'})
        foreign = self._make_campaign(self.env, state='draft', company_id=other.id)
        mine = self._make_campaign(self.env, state='draft')
        ids = self.env['lottery.campaign'].with_user(self.manager).search([]).ids
        self.assertIn(mine.id, ids)
        self.assertNotIn(foreign.id, ids)


@tagged('post_install', '-at_install')
class TestLotteryDraw(LotteryCommon, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manager = new_test_user(cls.env, 'lot_manager3', groups='lottery_qr.group_lottery_manager')
        cls.user = new_test_user(cls.env, 'lot_user3', groups='lottery_qr.group_lottery_user')
        cls.product = cls.env['product.product'].create({'name': 'Prod Sorteo', 'list_price': 10})

    def _campaign(self, tickets=10, prizes=(('TV', 1, 1), ('Cupón', 2, 0)), **vals):
        campaign = self._make_campaign(self.env, products=self.product, prizes=prizes, **vals)
        self.env['lottery.ticket'].create([{'campaign_id': campaign.id} for _i in range(tickets)])
        return campaign

    def test_draw_results_acta_and_exclusions(self):
        campaign = self._campaign(10)
        cancelled = campaign.ticket_ids[0]
        cancelled.with_user(self.manager).action_cancel('devolución')
        campaign.with_user(self.manager).action_draw_winners(note='Ante notario')
        self.assertEqual(campaign.state, 'drawn')
        tickets = campaign.ticket_ids
        winners = tickets.filtered(lambda t: t.state == 'winner')
        substitutes = tickets.filtered(lambda t: t.state == 'substitute')
        self.assertEqual(len(winners), 3)
        self.assertEqual(len(substitutes), 1)
        self.assertEqual(substitutes.prize_id.name, 'TV')
        self.assertEqual(substitutes.substitute_order, 1)
        self.assertEqual(cancelled.state, 'cancelled')
        self.assertEqual(len(tickets.filtered(lambda t: t.state == 'not_winner')), 5)
        self.assertFalse(tickets.filtered(lambda t: t.state == 'pending'))
        # plazo de reclamo contado desde el sorteo
        today = fields.Date.context_today(campaign)
        self.assertEqual(set(winners.mapped('claim_deadline')), {today + timedelta(days=30)})
        # acta
        draw = campaign.draw_ids
        self.assertEqual((draw.kind, draw.participants, draw.user_id, draw.note), ('main', 9, self.manager, 'Ante notario'))
        self.assertEqual(len(draw.line_ids), 4)
        self.assertEqual(len(draw.tickets_hash), 64)
        self.assertEqual(set(draw.line_ids.mapped('ticket_id')), set(winners | substitutes))
        with self.assertRaises(UserError):
            campaign.with_user(self.manager).action_draw_winners()

    def test_participants_hash_is_verifiable(self):
        import hashlib
        campaign = self._campaign(6)
        codes = sorted(campaign.ticket_ids.mapped('code'))
        campaign.with_user(self.manager).action_draw_winners()
        self.assertEqual(campaign.draw_ids.tickets_hash, hashlib.sha256('\n'.join(codes).encode()).hexdigest())

    def test_draw_before_campaign_end_is_refused(self):
        campaign = self._campaign(5, ended=False)
        with self.assertRaisesRegex(UserError, 'aún no termina'):
            campaign.with_user(self.manager).action_draw_winners()
        self.assertEqual(campaign.state, 'running')

    def test_only_manager_draws(self):
        campaign = self._campaign(5)
        with self.assertRaises(AccessError):
            campaign.with_user(self.user).action_draw_winners()
        with self.assertRaises(AccessError):
            campaign.with_user(self.user).action_open_draw_wizard()

    def test_draw_wizard_warns_when_tickets_are_short(self):
        campaign = self._campaign(2)                                  # 3 premios + 1 suplente, solo 2 tickets
        wizard = self.env['lottery.draw.wizard'].with_user(self.manager).create({'campaign_id': campaign.id})
        self.assertEqual((wizard.participants, wizard.prizes_total, wizard.substitutes_total), (2, 3, 1))
        self.assertIn('menos tickets', wizard.warning)
        enough = self._campaign(20)
        ok = self.env['lottery.draw.wizard'].with_user(self.manager).create({'campaign_id': enough.id})
        self.assertFalse(ok.warning)
        wizard.note = 'Con menos tickets que premios'
        wizard.action_confirm()
        self.assertEqual(campaign.state, 'drawn')
        self.assertEqual(campaign.draw_ids.note, 'Con menos tickets que premios')

    def test_acta_is_immutable(self):
        campaign = self._campaign(5)
        campaign.with_user(self.manager).action_draw_winners()
        draw = campaign.draw_ids
        for who in (self.manager, self.env.user):
            with self.assertRaises(Exception):
                draw.with_user(who).write({'note': 'alterada'})
            with self.assertRaises(Exception):
                draw.with_user(who).unlink()
        with self.assertRaises(UserError):
            draw.line_ids[0].write({'ticket_code': 'X'})
        with self.assertRaises(AccessError):
            self.env['lottery.draw'].with_user(self.manager).create({'campaign_id': campaign.id, 'name': 'x'})
        self.assertTrue(draw.with_user(self.user).read(['name']))              # el usuario sí puede leerla

    def test_acta_report_renders(self):
        campaign = self._campaign(6)
        campaign.with_user(self.manager).action_draw_winners(note='Observación visible')
        draw = campaign.draw_ids
        html = self.env['ir.actions.report']._render_qweb_html('lottery_qr.action_report_lottery_draw', draw.ids)[0].decode()
        self.assertIn('Observación visible', html)
        self.assertIn(draw.tickets_hash, html)
        for line in draw.line_ids:
            self.assertIn(line.ticket_code, html)
        self.assertEqual(draw.with_user(self.manager).action_print_report()['type'], 'ir.actions.report')

    # --- reasignación -----------------------------------------------------------------------
    def _drawn(self, **kwargs):
        campaign = self._campaign(10, prizes=(('TV', 1, 2),), **kwargs)
        campaign.with_user(self.manager).action_draw_winners()
        return campaign

    def test_reassign_goes_to_substitutes_in_order(self):
        campaign = self._drawn()
        prize = campaign.prize_ids
        first = campaign.ticket_ids.filtered(lambda t: t.state == 'winner')
        sub1, sub2 = campaign.ticket_ids.filtered(lambda t: t.state == 'substitute').sorted('substitute_order')
        self.assertEqual(prize.vacant_qty, 0)
        with self.assertRaisesRegex(UserError, 'vacantes'):
            campaign.with_user(self.manager).action_reassign_prize(prize, 'sin vacantes')
        first.with_user(self.manager).action_cancel('devolución')
        self.assertEqual(prize.vacant_qty, 1)
        with self.assertRaisesRegex(UserError, 'motivo'):
            campaign.with_user(self.manager).action_reassign_prize(prize, ' ')
        with self.assertRaises(AccessError):
            campaign.with_user(self.user).action_reassign_prize(prize, 'x')
        campaign.with_user(self.manager).action_reassign_prize(prize, 'ganador devolvió la compra')
        self.assertEqual((sub1.state, sub1.prize_id), ('winner', prize))
        self.assertTrue(sub1.claim_deadline)
        self.assertEqual(sub2.state, 'substitute')
        reassign = campaign.draw_ids.filtered(lambda d: d.kind == 'reassign')
        self.assertEqual(reassign.line_ids.ticket_id, sub1)
        self.assertIn('ganador devolvió la compra', reassign.note)
        # el segundo suplente toma el siguiente premio vacante (el plazo del primero vence)
        sub1.sudo().write({'state': 'expired'})
        campaign.with_user(self.manager).action_reassign_prize(prize, 'plazo vencido')
        self.assertEqual(sub2.state, 'winner')

    def test_reassign_falls_back_to_random_participant_then_fails(self):
        campaign = self._campaign(4, prizes=(('TV', 1, 0),))
        campaign.with_user(self.manager).action_draw_winners()
        prize = campaign.prize_ids
        winner = campaign.ticket_ids.filtered(lambda t: t.state == 'winner')
        winner.with_user(self.manager).action_cancel('devolución')
        new = campaign.with_user(self.manager).action_reassign_prize(prize, 'sin suplentes')
        self.assertEqual((new.state, new.prize_id), ('winner', prize))
        self.assertIn('al azar', campaign.draw_ids[0].note)
        # se acaban los candidatos
        for ticket in campaign.ticket_ids.filtered(lambda t: t.state == 'not_winner'):
            ticket.with_user(self.manager).action_cancel('anulado')
        new.with_user(self.manager).action_cancel('devolución')
        with self.assertRaisesRegex(UserError, 'No quedan'):
            campaign.with_user(self.manager).action_reassign_prize(prize, 'último intento')

    def test_reassign_wizard_and_close(self):
        campaign = self._drawn()
        campaign.ticket_ids.filtered(lambda t: t.state == 'winner').with_user(self.manager).action_cancel('x')
        wizard = self.env['lottery.reassign.wizard'].with_user(self.manager).create(
            {'campaign_id': campaign.id, 'prize_id': campaign.prize_ids.id, 'reason': 'por wizard'})
        self.assertEqual(wizard.vacant_prize_ids, campaign.prize_ids)
        wizard.action_confirm()
        self.assertEqual(len(campaign.draw_ids), 2)
        with self.assertRaises(AccessError):
            campaign.with_user(self.user).action_close()
        campaign.with_user(self.manager).action_close()
        self.assertEqual(campaign.state, 'closed')
        with self.assertRaises(UserError):
            campaign.with_user(self.manager).action_close()


@tagged('post_install', '-at_install')
class TestLotteryNotifications(LotteryCommon, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manager = new_test_user(cls.env, 'lot_manager5', groups='lottery_qr.group_lottery_manager')
        cls.user = new_test_user(cls.env, 'lot_user5', groups='lottery_qr.group_lottery_user')
        cls.pos_user = new_test_user(cls.env, 'lot_pos5', groups='point_of_sale.group_pos_user')
        cls.env.company.country_id = cls.env.ref('base.pe')
        cls.with_mail = cls.env['res.partner'].create({'name': 'Ana Gómez', 'email': 'ana@example.com', 'phone': '987 654 321'})
        cls.no_mail = cls.env['res.partner'].create({'name': 'Beto Ruiz', 'phone': '+34 600 11 22 33'})
        cls.product = cls.env['product.product'].create({'name': 'Prod Aviso', 'list_price': 10})

    def _drawn(self, partners, prizes=(('Televisor', 3, 0),), **vals):
        campaign = self._make_campaign(self.env, products=self.product, prizes=prizes, **vals)
        self.env['lottery.ticket'].create([{'campaign_id': campaign.id, 'partner_id': p.id} for p in partners])
        campaign.with_user(self.manager).action_draw_winners()
        return campaign

    def _mails(self, tickets):
        return self.env['mail.mail'].sudo().search([('model', '=', 'lottery.ticket'), ('res_id', 'in', tickets.ids)])

    def test_draw_emails_winners_with_address(self):
        campaign = self._drawn([self.with_mail, self.with_mail, self.no_mail])
        winners = campaign.ticket_ids.filtered(lambda t: t.state == 'winner')
        self.assertEqual(len(winners), 3)
        with_email = winners.filtered(lambda t: t.partner_id == self.with_mail)
        mails = self._mails(winners)
        self.assertEqual(len(mails), 2)
        self.assertEqual(set(mails.mapped('res_id')), set(with_email.ids))
        self.assertTrue(all(m.recipient_ids.mapped('email') == ['ana@example.com'] for m in mails))
        self.assertIn('Ganaste', mails[0].subject)
        self.assertIn(campaign.name, mails[0].subject)
        body = mails.filtered(lambda m: m.res_id == with_email[0].id).body_html
        for expected in (with_email[0].display_code, 'Televisor', str(with_email[0].claim_deadline),
                         '/lottery/validate?code=%s' % with_email[0].code):
            self.assertIn(expected, body)
        self.assertTrue(all(t.notified_date for t in with_email))
        self.assertFalse(winners.filtered(lambda t: t.partner_id == self.no_mail).notified_date)

    def test_notifications_can_be_disabled(self):
        campaign = self._drawn([self.with_mail] * 3, notify_winners=False)
        self.assertFalse(self._mails(campaign.ticket_ids))

    def test_failed_mail_never_blocks_the_draw(self):
        from unittest.mock import patch
        with patch('odoo.addons.mail.models.mail_template.MailTemplate.send_mail', side_effect=Exception('SMTP caído')):
            campaign = self._drawn([self.with_mail] * 3)
        self.assertEqual(campaign.state, 'drawn')
        self.assertEqual(len(campaign.ticket_ids.filtered(lambda t: t.state == 'winner')), 3)
        self.assertFalse(campaign.ticket_ids.filtered('notified_date'))

    def test_manual_notification(self):
        campaign = self._drawn([self.with_mail, self.no_mail], prizes=(('Premio', 2, 0),), notify_winners=False)
        by_partner = {t.partner_id: t for t in campaign.ticket_ids}
        ok, without_mail = by_partner[self.with_mail], by_partner[self.no_mail]
        with self.assertRaisesRegex(UserError, 'correo'):
            without_mail.with_user(self.user).action_notify_winner()
        with self.assertRaises(AccessError):
            ok.with_user(self.pos_user).action_notify_winner()
        result = ok.with_user(self.user).action_notify_winner()
        self.assertEqual(result['tag'], 'display_notification')
        self.assertEqual(len(self._mails(ok)), 1)
        self.assertTrue(ok.notified_date)
        loser = self.env['lottery.ticket'].create({'campaign_id': campaign.id, 'partner_id': self.with_mail.id,
                                                   'state': 'not_winner'})
        with self.assertRaisesRegex(UserError, 'ganadores'):
            loser.with_user(self.user).action_notify_winner()

    def test_reassign_notifies_the_new_winner(self):
        campaign = self._drawn([self.with_mail] * 4, prizes=(('Premio', 1, 1),))
        winner = campaign.ticket_ids.filtered(lambda t: t.state == 'winner')
        winner.with_user(self.manager).action_cancel('devolución')
        new = campaign.with_user(self.manager).action_reassign_prize(campaign.prize_ids, 'ganador anulado')
        self.assertEqual(len(self._mails(new)), 1)
        self.assertTrue(new.notified_date)

    def test_template_renders(self):
        campaign = self._drawn([self.with_mail] * 3, notify_winners=False)
        ticket = campaign.ticket_ids.filtered(lambda t: t.state == 'winner')[0]
        template = self.env.ref('lottery_qr.mail_template_winner')
        rendered = template._render_field('body_html', [ticket.id])[ticket.id]
        self.assertIn('Ana Gómez', rendered)
        self.assertIn(ticket.display_code, rendered)

    def test_whatsapp_link(self):
        campaign = self._drawn([self.with_mail, self.no_mail], prizes=(('Premio', 2, 0),), notify_winners=False)
        by_partner = {t.partner_id: t for t in campaign.ticket_ids}
        local, foreign = by_partner[self.with_mail], by_partner[self.no_mail]
        self.assertTrue(local.whatsapp_url.startswith('https://wa.me/51987654321?text='))    # prefijo del país de la compañía
        self.assertTrue(foreign.whatsapp_url.startswith('https://wa.me/34600112233?text='))  # número internacional tal cual
        self.assertIn(local.code[:5], local.whatsapp_url.replace('%2D', '-'))
        self.assertEqual(local.with_user(self.user).action_whatsapp()['type'], 'ir.actions.act_url')
        with self.assertRaises(AccessError):
            local.with_user(self.pos_user).action_whatsapp()
        self.with_mail.phone = False
        local.invalidate_recordset(['whatsapp_url'])
        self.assertFalse(local.whatsapp_url)
        with self.assertRaisesRegex(UserError, 'teléfono'):
            local.with_user(self.user).action_whatsapp()

    def test_campaign_chatter_records_the_milestones(self):
        campaign = self._drawn([self.with_mail] * 4, prizes=(('Premio', 1, 0),))
        winner = campaign.ticket_ids.filtered(lambda t: t.state == 'winner')
        winner.with_user(self.manager).action_cancel('x')
        campaign.with_user(self.manager).action_reassign_prize(campaign.prize_ids, 'motivo')
        bodies = ' '.join(campaign.message_ids.mapped('body'))
        self.assertIn('Sorteo ejecutado', bodies)
        self.assertIn('reasignado', bodies)


@tagged('post_install', '-at_install')
class TestLotteryAnalytics(LotteryCommon, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manager = new_test_user(cls.env, 'lot_manager6', groups='lottery_qr.group_lottery_manager')
        cls.user = new_test_user(cls.env, 'lot_user6', groups='lottery_qr.group_lottery_user')

    def test_claim_statistics(self):
        campaign = self._make_campaign(self.env, prizes=(('Premio', 3, 0),))
        self.env['lottery.ticket'].create([{'campaign_id': campaign.id} for _i in range(5)])
        self.assertEqual((campaign.awarded_count, campaign.claim_rate), (0, 0.0))
        campaign.with_user(self.manager).action_draw_winners()
        winners = campaign.ticket_ids.filtered(lambda t: t.state == 'winner')
        winners[0].with_user(self.user).action_claim()
        winners[1].sudo().write({'state': 'expired'})
        self.assertEqual((campaign.awarded_count, campaign.claimed_count, campaign.expired_count), (3, 1, 1))
        self.assertAlmostEqual(campaign.claim_rate, 33.3, places=1)

    def test_analysis_views_and_buttons_load(self):
        Ticket = self.env['lottery.ticket'].with_user(self.manager)
        for view_type in ('pivot', 'graph', 'list', 'form', 'search'):
            self.assertTrue(Ticket.get_view(view_type=view_type)['arch'], view_type)
        campaign = self._make_campaign(self.env, state='draft')
        for view_type in ('form', 'list', 'search'):
            self.assertTrue(campaign.with_user(self.manager).get_view(view_type=view_type)['arch'], view_type)
        action = self.env.ref('lottery_qr.action_lottery_ticket_analysis')
        self.assertEqual(action.view_mode, 'pivot,graph,list,form')
        # el administrador abre un ticket sin errores de lectura (campos nuevos incluidos)
        ticket = self.env['lottery.ticket'].create({'campaign_id': campaign.id})
        self.assertTrue(ticket.with_user(self.manager).read(['display_code', 'whatsapp_url', 'public_url', 'notified_date']))


@tagged('post_install', '-at_install')
class TestLotteryPublicPage(LotteryCommon, HttpCase):

    def setUp(self):
        super().setUp()
        controller._hits.clear()
        self.campaign = self._make_campaign(self.env)
        self.ticket = self.env['lottery.ticket'].create({'campaign_id': self.campaign.id})

    def test_valid_and_invalid_codes(self):
        page = self.url_open('/lottery/validate?code=%s' % self.ticket.display_code)
        self.assertEqual(page.status_code, 200)
        self.assertIn('Campaña Prueba', page.text)
        self.assertIn(self.ticket.display_code, page.text)
        missing = self.url_open('/lottery/validate?code=ZZZZZ-ZZZZZ')
        self.assertIn('No encontramos un ticket', missing.text)
        by_number = self.url_open('/lottery/validate?code=%s' % self.ticket.name)
        self.assertIn('No encontramos un ticket', by_number.text)

    def test_substitute_and_cancelled_messages(self):
        self.ticket.sudo().state = 'substitute'
        self.assertIn('suplente', self.url_open('/lottery/validate?code=%s' % self.ticket.code).text)
        self.ticket.sudo().state = 'cancelled'
        self.assertIn('anulado', self.url_open('/lottery/validate?code=%s' % self.ticket.code).text)

    def test_validate_page_branding_and_rules_link(self):
        page = self.url_open('/lottery/validate?code=%s' % self.ticket.code)
        self.assertIn('/lottery/rules/%s' % self.campaign.id, page.text)
        self.assertIn('Valida tu ticket', page.text)
        self.assertIn('/web/image/res.company/%s/logo' % self.campaign.company_id.id, page.text)

    def test_rules_page(self):
        self.campaign.sudo().state = 'draft'                  # las reglas solo se editan en borrador
        self.campaign.sudo().write({
            'rules_text': '<p>Válido solo en tiendas propias.</p>', 'min_amount': 15, 'max_tickets_per_partner': 4,
            'name': 'Gran Sorteo Verano'})
        self.campaign.sudo().state = 'running'
        self.campaign.prize_ids.sudo().write({'name': 'Televisor 55', 'description': 'Marca a elección'})
        page = self.url_open('/lottery/rules/%s' % self.campaign.id)
        self.assertEqual(page.status_code, 200)
        for text in ('Gran Sorteo Verano', 'Cómo participar', 'Televisor 55', 'Marca a elección',
                     'Válido solo en tiendas propias', 'Compra mínima', 'Máximo 4 tickets por cliente',
                     'Las compras devueltas pierden sus tickets', 'Validar mi ticket'):
            self.assertIn(text, page.text, text)

    def test_rules_page_hides_drafts_archived_and_unknown(self):
        draft = self._make_campaign(self.env, state='draft')
        archived = self._make_campaign(self.env)
        archived.sudo().active = False
        for campaign_id in (draft.id, archived.id, 99999999):
            self.assertEqual(self.url_open('/lottery/rules/%s' % campaign_id).status_code, 404, campaign_id)

    def test_rules_text_is_sanitized(self):
        self.campaign.sudo().rules_text = '<p>Texto</p><script>alert(1)</script>'
        page = self.url_open('/lottery/rules/%s' % self.campaign.id)
        self.assertIn('Texto', page.text)
        self.assertNotIn('alert(1)', page.text)

    def test_page_never_exposes_customer_data(self):
        self.ticket.sudo().partner_id = self.env['res.partner'].create({'name': 'Cliente Secreto SAC'})
        page = self.url_open('/lottery/validate?code=%s' % self.ticket.code)
        self.assertNotIn('Cliente Secreto', page.text)

    def test_rate_limit(self):
        statuses = [self.url_open('/lottery/validate?code=AAAAAAAAAA').status_code
                    for _i in range(controller.MAX_REQUESTS + 3)]
        self.assertEqual(statuses[:controller.MAX_REQUESTS], [200] * controller.MAX_REQUESTS)
        self.assertEqual(set(statuses[controller.MAX_REQUESTS:]), {429})

    def test_rate_limit_window_expires(self):
        for _i in range(controller.MAX_REQUESTS):
            self.assertFalse(controller._rate_limited('1.2.3.4', now=100.0))
        self.assertTrue(controller._rate_limited('1.2.3.4', now=101.0))
        self.assertFalse(controller._rate_limited('1.2.3.4', now=100.0 + controller.WINDOW + 1))


@tagged('post_install', '-at_install')
class TestLotteryPos(LotteryCommon, TestPoSCommon):
    """Ventas reales del POS: se sincronizan con `pos.order.sync_from_ui`, el camino que usa Odoo 19."""

    def setUp(self):
        super().setUp()
        self.config = self.basic_config
        self.product_in = self.create_product('Gaseosa Sorteo', self.categ_basic, 10.0, 5)
        self.product_out = self.create_product('Otro producto', self.categ_basic, 20.0, 10)
        self.campaign = self._make_campaign(self.env, products=self.product_in, ended=False)
        self.partner = self.env['res.partner'].create({'name': 'Cliente POS'})
        self.open_new_session()

    def _sync(self, lines, uuid=None, customer=False, **kwargs):
        def amount(line):
            product, qty = (line['product'], line['quantity']) if isinstance(line, dict) else line[:2]
            return product.lst_price * qty
        total = sum(amount(line) for line in lines)
        data = self.create_ui_order_data(
            lines, payments=[(self.cash_pm1, total)] if total else None, uuid=uuid, customer=customer, **kwargs)
        result = self.env['pos.order'].sync_from_ui([data])
        # la respuesta incluye también la orden original que una devolución modifica: se busca por UUID
        return self.env['pos.order'].search([('uuid', '=', data['uuid'])])

    def _tickets(self, order):
        return self.env['lottery.ticket'].sudo().search([('pos_order_id', '=', order.id)], order='ticket_index')

    def _rewrite(self, **vals):
        """Cambia reglas de la campaña de prueba (que ya está en curso) pasando por borrador."""
        self.campaign.state = 'draft'
        self.campaign.write(vals)
        self.campaign.state = 'running'

    def test_sync_issues_ticket_with_receipt_code(self):
        order = self._sync([(self.product_in, 1)], uuid=UUID_1)
        self.assertEqual(order.lottery_ticket_id.code, GOLDEN_CODES[(UUID_1, 0)])
        self.assertEqual(order.x_lottery_code, 'PW6LF-4F8ST')
        self.assertEqual(order.lottery_ticket_id.campaign_id, self.campaign)
        self.assertFalse(order.lottery_ticket_id.claim_deadline)               # el plazo se fija al sortear

    def test_resync_does_not_duplicate(self):
        order = self._sync([(self.product_in, 1)], uuid='a3bb189e-8bf9-3888-9912-ace4e6543002')
        ticket = order.lottery_ticket_id
        order._lottery_issue_ticket()
        order._lottery_issue_ticket()
        self.assertEqual(len(self._tickets(order)), 1)
        self.assertEqual(order.lottery_ticket_id, ticket)

    def test_non_participating_or_inactive_gets_no_ticket(self):
        self.assertFalse(self._sync([(self.product_out, 1)]).lottery_ticket_id)
        self.campaign.state = 'drawn'
        self.assertFalse(self._sync([(self.product_in, 1)]).lottery_ticket_id)

    def test_campaign_dates_control_emission(self):
        today = fields.Date.context_today(self.campaign)
        self._rewrite(date_start=today + timedelta(days=1), date_end=today + timedelta(days=9))
        self.assertFalse(self._sync([(self.product_in, 1)]).lottery_ticket_id, 'antes del inicio')
        self._rewrite(date_start=today - timedelta(days=9), date_end=today - timedelta(days=1))
        self.assertFalse(self._sync([(self.product_in, 1)]).lottery_ticket_id, 'después del fin')
        self._rewrite(date_start=today, date_end=today)
        self.assertTrue(self._sync([(self.product_in, 1)]).lottery_ticket_id, 'el último día aún cuenta')

    def test_minimum_amount(self):
        self.campaign.state = 'draft'
        self.campaign.min_amount = 25
        self.campaign.state = 'running'
        self.assertFalse(self._sync([(self.product_in, 2)]).lottery_ticket_id)         # 20 < 25
        self.assertTrue(self._sync([(self.product_in, 3)]).lottery_ticket_id)          # 30 >= 25
        # el mínimo cuenta solo productos participantes: el otro producto no suma
        self.assertFalse(self._sync([(self.product_in, 1), (self.product_out, 5)]).lottery_ticket_id)

    def test_one_ticket_per_amount_with_cap(self):
        self.campaign.state = 'draft'
        self.campaign.write({'ticket_mode': 'per_amount', 'amount_per_ticket': 20, 'max_tickets_per_order': 3})
        self.campaign.state = 'running'
        self.assertFalse(self._sync([(self.product_in, 1)]).lottery_ticket_id)          # 10 < 20
        order = self._sync([(self.product_in, 5)], uuid=UUID_1)                          # 50 -> 2 tickets
        self.assertEqual(self._tickets(order).mapped('code'), [GOLDEN_CODES[(UUID_1, 0)], GOLDEN_CODES[(UUID_1, 1)]])
        self.assertEqual(len(self._tickets(self._sync([(self.product_in, 20)]))), 3)     # 200 -> tope de 3

    def test_require_partner(self):
        self.campaign.state = 'draft'
        self.campaign.require_partner = True
        self.campaign.state = 'running'
        self.assertFalse(self._sync([(self.product_in, 1)]).lottery_ticket_id)
        self.assertTrue(self._sync([(self.product_in, 1)], customer=self.partner).lottery_ticket_id)

    def test_per_partner_cap_cancels_the_excess(self):
        self.campaign.state = 'draft'
        self.campaign.write({'max_tickets_per_partner': 3, 'ticket_mode': 'per_amount', 'amount_per_ticket': 10})
        self.campaign.state = 'running'
        first = self._sync([(self.product_in, 2)], customer=self.partner)               # 2 tickets
        second = self._sync([(self.product_in, 3)], customer=self.partner)              # 3 pedidos, solo 1 cabe
        self.assertEqual(self._tickets(first).mapped('state'), ['pending', 'pending'])
        self.assertEqual(self._tickets(second).mapped('state'), ['pending', 'cancelled', 'cancelled'])
        self.assertIn('máximo', self._tickets(second)[1].cancel_reason)
        valid = self.env['lottery.ticket'].sudo().search_count(
            [('partner_id', '=', self.partner.id), ('state', '!=', 'cancelled')])
        self.assertEqual(valid, 3)

    def test_company_of_campaign_must_match(self):
        other = self.env['res.company'].create({'name': 'Otra sede POS'})
        self._rewrite(company_id=other.id)
        self.assertFalse(self._sync([(self.product_in, 1)]).lottery_ticket_id)

    def test_cashier_without_lottery_rights_can_sell(self):
        cashier = new_test_user(self.env, 'lot_cashier', groups='point_of_sale.group_pos_user')
        order = self._sync([(self.product_in, 1)])
        self._tickets(order).unlink()
        order.invalidate_recordset()
        order.with_user(cashier)._lottery_issue_ticket()
        self.assertTrue(order.lottery_ticket_id)

    def test_refund_order_gets_no_ticket(self):
        order = self._sync([(self.product_in, 1)])
        refund = self._sync([{'product': self.product_in, 'quantity': -1,
                              'refunded_orderline_id': order.lines[0].id}])
        self.assertTrue(order.lottery_ticket_id)
        self.assertFalse(refund.lottery_ticket_id)

    def test_full_refund_cancels_the_ticket(self):
        order = self._sync([(self.product_in, 2)])
        ticket = order.lottery_ticket_id
        self._sync([{'product': self.product_in, 'quantity': -2, 'refunded_orderline_id': order.lines[0].id}])
        self.assertEqual(ticket.state, 'cancelled')
        self.assertIn(order.name, ticket.cancel_reason)

    def test_partial_refund_cancels_only_the_excess_tickets(self):
        self.campaign.state = 'draft'
        self.campaign.write({'ticket_mode': 'per_amount', 'amount_per_ticket': 10, 'max_tickets_per_order': 10})
        self.campaign.state = 'running'
        order = self._sync([(self.product_in, 4)])                                       # 40 -> 4 tickets
        self.assertEqual(self._tickets(order).mapped('state'), ['pending'] * 4)
        self._sync([{'product': self.product_in, 'quantity': -1, 'refunded_orderline_id': order.lines[0].id}])
        self.assertEqual(self._tickets(order).mapped('state'), ['pending', 'pending', 'pending', 'cancelled'])
        self._sync([{'product': self.product_in, 'quantity': -2, 'refunded_orderline_id': order.lines[0].id}])
        self.assertEqual(self._tickets(order).mapped('state'), ['pending', 'cancelled', 'cancelled', 'cancelled'])

    def test_refunded_winner_frees_the_prize(self):
        order = self._sync([(self.product_in, 1)])
        today = fields.Date.context_today(self.campaign)
        self._rewrite(date_end=today - timedelta(days=1), date_start=today - timedelta(days=9))
        manager = new_test_user(self.env, 'lot_manager4', groups='lottery_qr.group_lottery_manager')
        self.campaign.with_user(manager).action_draw_winners()
        self.assertEqual(order.lottery_ticket_id.state, 'winner')
        self._sync([{'product': self.product_in, 'quantity': -1, 'refunded_orderline_id': order.lines[0].id}])
        self.assertEqual(order.lottery_ticket_id.state, 'cancelled')
        self.assertEqual(self.campaign.prize_ids.vacant_qty, 1)

    def test_order_smart_button(self):
        order = self._sync([(self.product_in, 1)])
        self.assertEqual(order.lottery_ticket_count, 1)
        self.assertEqual(self._sync([(self.product_out, 1)]).lottery_ticket_count, 0)
        manager = new_test_user(self.env, 'lot_manager7', groups='lottery_qr.group_lottery_manager')
        action = order.with_user(manager).action_view_lottery_tickets()
        self.assertEqual(self.env['lottery.ticket'].sudo().search(action['domain']), order.lottery_ticket_id)
        cashier = new_test_user(self.env, 'lot_cashier8', groups='point_of_sale.group_pos_user')
        with self.assertRaises(AccessError):
            order.with_user(cashier).action_view_lottery_tickets()

    def test_sales_lift_compares_with_previous_period(self):
        today = fields.Date.context_today(self.campaign)
        during = self._sync([(self.product_in, 1)])                                      # 10 en la campaña
        before = self._sync([(self.product_in, 3)])                                      # 30 antes de la campaña
        other = self._sync([(self.product_out, 4)])                                      # otro producto: no cuenta
        midday = lambda days: fields.Datetime.to_datetime(today + timedelta(days=days)).replace(hour=12)  # noqa: E731
        before.write({'date_order': midday(-8)})            # la campaña dura 11 días: el periodo previo es [-16, -6]
        other.write({'date_order': midday(-8)})
        self.campaign.invalidate_recordset(['sales_during', 'sales_before', 'sales_lift'])
        self.assertAlmostEqual(self.campaign.sales_during, 10.0, places=2)
        self.assertAlmostEqual(self.campaign.sales_before, 30.0, places=2)
        self.assertAlmostEqual(self.campaign.sales_lift, -66.7, places=1)
        self.assertTrue(during)

