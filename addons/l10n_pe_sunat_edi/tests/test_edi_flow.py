import base64
from datetime import timedelta
from unittest import mock
from urllib.parse import quote_plus

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests.common import tagged
from odoo.tools import mute_logger

from odoo.addons.l10n_pe_sunat_beta.models.account_move import AccountMove as BetaAccountMove
from odoo.addons.l10n_pe_sunat_beta.services import signer, soap_client
from odoo.addons.l10n_pe_sunat_beta.tests.common import DAY, SunatTestCommon, make_cdr_zip, make_test_pfx

ACCEPTED = make_cdr_zip("0", "La Boleta ha sido aceptada")
REJECTED = make_cdr_zip("2335", "Comprobante rechazado")
SUMMARY_MODULE = "odoo.addons.l10n_pe_sunat_edi.models.sunat_summary"


class EdiCommon(SunatTestCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        pfx, cls.cert_pem = make_test_pfx()
        cls.pfx = pfx
        cls.company.write({
            "sunat_cert": base64.b64encode(pfx), "sunat_cert_password": "clave1234",
            "sunat_sol_user": "MODDATOS", "sunat_sol_password": "moddatos", "sunat_env": "beta"})
        cls.Summary = cls.env["sunat.summary"]

    def _boleta(self, number=1, **kw):
        return self._invoice(self.dni, "B001-%08d" % number, "03", **kw)

    def _soap(self, ticket="T-1", status=("0", ACCEPTED)):
        """Simula las dos llamadas SOAP del flujo de resumen: sendSummary y getStatus."""
        send = mock.patch.object(soap_client, "send_summary", return_value=ticket)
        get = mock.patch.object(soap_client, "get_status", return_value=status)
        return _Both(send, get)


class _Both:
    def __init__(self, send, get):
        self._send, self._get = send, get

    def __enter__(self):
        return self._send.__enter__(), self._get.__enter__()

    def __exit__(self, *exc):
        self._get.__exit__(*exc)
        return self._send.__exit__(*exc)


@tagged("post_install", "-at_install")
class TestSummaryFlow(EdiCommon):
    # ------------------------------------------------------------------ resumen diario (RC)
    def test_rc_accepted_creates_accepted_documents(self):
        boletas = self._boleta(1) | self._boleta(2)
        with self._soap() as (send, _get):
            summaries = self.Summary._send_for_moves(boletas)
        self.assertEqual(len(summaries), 1)
        self.assertEqual((summaries.kind, summaries.state, summaries.ticket, summaries.response_code),
                         ("RC", "accepted", "T-1", "0"))
        self.assertEqual(send.call_args.args[3], "20000000001-%s.zip" % summaries.name)
        xml = base64.b64decode(summaries.xml_file)
        self.assertIn(b"SummaryDocuments", xml)
        self.assertIn(b"SignSUNAT", xml)
        docs = self.env["sunat.document"].search([("summary_id", "=", summaries.id)])
        self.assertEqual(set(docs.mapped("state")), {"accepted"})
        self.assertEqual(docs.move_id, boletas)
        # Ya no quedan pendientes: no se vuelven a incluir en otro resumen.
        self.assertFalse(self.Summary._pending_boletas(self.company, moves=boletas))

    def test_rc_in_process_stays_sent_until_ticket_is_checked(self):
        boleta = self._boleta()
        with self._soap(status=("98", None)):
            summary = self.Summary._send_for_moves(boleta)
        self.assertEqual(summary.state, "sent")
        self.assertFalse(self.env["sunat.document"].search([("summary_id", "=", summary.id)]))
        with mock.patch.object(soap_client, "get_status", return_value=("0", ACCEPTED)):
            summary.action_check_ticket()
        self.assertEqual(summary.state, "accepted")
        self.assertEqual(self.env["sunat.document"].search([("summary_id", "=", summary.id)]).move_id, boleta)

    def test_rc_rejected_by_cdr_code(self):
        boleta = self._boleta()
        with self._soap(status=("0", REJECTED)):
            summary = self.Summary._send_for_moves(boleta)
        self.assertEqual((summary.state, summary.response_code), ("rejected", "2335"))
        self.assertFalse(self.env["sunat.document"].search([("summary_id", "=", summary.id)]))
        summary.action_reset_draft()
        self.assertEqual(summary.state, "draft")

    def test_rc_status_99_without_cdr_is_rejected(self):
        with self._soap(status=("99", None)):
            summary = self.Summary._send_for_moves(self._boleta())
        self.assertEqual((summary.state, summary.response_code), ("rejected", "99"))

    def test_send_errors_are_recorded_not_raised(self):
        boleta = self._boleta()
        with mock.patch.object(soap_client, "send_summary",
                               side_effect=soap_client.SunatError("0109", "Servicio no disponible")):
            summary = self.Summary._send_for_moves(boleta)
        self.assertEqual((summary.state, summary.response_code, summary.response_message),
                         ("error", "0109", "Servicio no disponible"))
        with mock.patch.object(soap_client, "send_summary", side_effect=RuntimeError("boom")), \
                mute_logger(SUMMARY_MODULE):
            summary.action_reset_draft()
            summary.action_send()
        self.assertEqual((summary.state, summary.response_message), ("error", "boom"))

    def test_production_with_test_credentials_is_blocked_before_sending(self):
        self.company.sunat_env = "prod"
        # El código registra este error a propósito (queda en el resumen y en el log): se silencia para no ensuciar la salida.
        with mock.patch.object(soap_client, "send_summary") as send, mute_logger(SUMMARY_MODULE):
            summary = self.Summary._send_for_moves(self._boleta())
        send.assert_not_called()
        self.assertEqual(summary.state, "error")
        self.assertIn("PRODUCCI", summary.response_message)

    # ------------------------------------------------------------------ baja (RA / RC condición 3)
    def _accepted(self, move):
        self.env["sunat.document"].create({"move_id": move.id, "name": "doc", "state": "accepted", "sunat_env": "beta"})
        return move

    def test_void_invoice_with_wizard_sends_ra_and_marks_move(self):
        invoice = self._accepted(self._invoice(self.ruc, "F001-00000001", "01"))
        wizard = self.env["sunat.void.wizard"].create({"move_id": invoice.id, "reason": "ERROR DE DIGITACION"})
        with self._soap(status=("0", make_cdr_zip("0", "La Comunicacion de baja ha sido aceptada"))):
            action = wizard.action_confirm()
        summary = self.Summary.browse(action["res_id"])
        self.assertEqual((summary.kind, summary.state), ("RA", "accepted"))
        self.assertEqual(summary.line_ids.reason, "ERROR DE DIGITACION")
        self.assertTrue(invoice.sunat_voided)
        with self.assertRaisesRegex(UserError, "ya fue dado de baja"):
            self.Summary._void_move(invoice, "OTRO")

    def test_void_boleta_uses_rc_with_condition_3(self):
        boleta = self._accepted(self._boleta())
        with self._soap():
            summary = self.Summary._void_move(boleta, "ERROR")
        self.assertEqual((summary.kind, summary.line_ids.condition, boleta.sunat_voided), ("RC", "3", True))

    def test_void_requires_accepted_document(self):
        with self.assertRaisesRegex(UserError, "aceptado"):
            self.Summary._void_move(self._invoice(self.ruc, "F001-00000001", "01"), "ERROR")

    def test_void_action_opens_wizard_for_the_move(self):
        invoice = self._invoice(self.ruc, "F001-00000001", "01")
        action = invoice.action_void_sunat()
        self.assertEqual((action["res_model"], action["context"]["default_move_id"]), ("sunat.void.wizard", invoice.id))

    # ------------------------------------------------------------------ validaciones
    def _summary(self, kind, moves, date=DAY, **kw):
        return self.Summary.create(dict({
            "kind": kind, "company_id": self.company.id, "reference_date": date,
            "line_ids": [(0, 0, {"move_id": m.id}) for m in moves]}, **kw))

    def test_validation_rules(self):
        boleta, invoice = self._boleta(), self._invoice(self.ruc, "F001-00000001", "01")
        with self.assertRaisesRegex(UserError, "no tiene comprobantes"):
            self._summary("RC", [])._validate()
        with self.assertRaisesRegex(UserError, "solo admite boletas"):
            self._summary("RC", [invoice])._validate()
        with self.assertRaisesRegex(UserError, "baja solo admite"):
            self._summary("RA", [boleta])._validate()
        with self.assertRaisesRegex(UserError, "fecha de emisión"):
            self._summary("RC", [boleta], date=DAY + timedelta(days=1))._validate()
        with mock.patch(SUMMARY_MODULE + ".MAX_LINES", 0), self.assertRaisesRegex(UserError, "Máximo"):
            self._summary("RC", [boleta])._validate()
        self.company.sudo().sunat_cert = False
        with self.assertRaisesRegex(UserError, "certificado"):
            self._summary("RC", [boleta])._validate()

    # ------------------------------------------------------------------ lotes, pendientes y crons
    def test_create_rc_splits_into_chunks(self):
        boletas = self.env["account.move"].browse()
        for i in range(1, 6):
            boletas |= self._boleta(i)
        with mock.patch(SUMMARY_MODULE + ".MAX_LINES", 2):
            summaries = self.Summary._create_rc(self.company, DAY, boletas)
        self.assertEqual([len(s.line_ids) for s in summaries], [2, 2, 1])
        self.assertEqual(len(set(summaries.mapped("name"))), 3)

    def test_pending_boletas_excludes_accepted_and_already_in_summary(self):
        accepted, in_summary, pending = self._boleta(1), self._boleta(2), self._boleta(3)
        self._accepted(accepted)
        self._summary("RC", [in_summary], state="draft")
        result = self.Summary._pending_boletas(self.company, date=DAY)
        self.assertEqual(result, pending)

    def test_cron_check_tickets_updates_sent_summaries(self):
        boleta = self._boleta()
        with self._soap(status=("98", None)):
            summary = self.Summary._send_for_moves(boleta)
        self.assertEqual(summary.state, "sent")
        with mock.patch.object(soap_client, "get_status", return_value=("0", ACCEPTED)):
            self.Summary._cron_check_tickets()
        self.assertEqual(summary.state, "accepted")
        # Un error al consultar un ticket no detiene el cron.
        summary.write({"state": "sent"})
        with mock.patch.object(soap_client, "get_status", side_effect=soap_client.SunatError("RED", "x")), \
                mute_logger(SUMMARY_MODULE):
            self.Summary._cron_check_tickets()
        self.assertEqual(summary.state, "sent")

    def test_cron_daily_summary_sends_recent_boletas(self):
        self.company.write({"sunat_boleta_mode": "summary", "sunat_auto_send": "cron"})
        yesterday = fields.Date.context_today(self.Summary) - timedelta(days=1)
        boleta = self._boleta(day=yesterday)
        with self._soap():
            self.Summary._cron_daily_summary()
        doc = self.env["sunat.document"].search([("move_id", "=", boleta.id)])
        self.assertEqual(doc.state, "accepted")
        with self._soap() as (send, _get):  # segunda corrida: nada pendiente
            self.Summary._cron_daily_summary()
        send.assert_not_called()


@tagged("post_install", "-at_install")
class TestEdiAccountMove(EdiCommon):
    AM = "odoo.addons.l10n_pe_sunat_edi.models.account_move.AccountMove"

    def _doc(self, move, state):
        return self.env["sunat.document"].create({"move_id": move.id, "name": "d", "state": state})

    def test_is_sendable_matrix(self):
        invoice = self._invoice(self.ruc, "F001-00000001", "01")
        self.assertTrue(invoice._edi_is_sendable())
        voided = self._invoice(self.ruc, "F001-00000002", "01")
        voided.sunat_voided = True
        self.assertFalse(voided._edi_is_sendable())
        self.assertFalse(self._invoice(self.ruc, "NV-00000001", "NV")._edi_is_sendable())
        for number, state in enumerate(("accepted", "rejected"), 10):
            move = self._invoice(self.ruc, "F001-%08d" % number, "01")
            self._doc(move, state)
            self.assertFalse(move._edi_is_sendable(), state)
        draft = self._invoice(self.ruc, "F001-00000003", "01")
        draft.button_draft()
        self.assertFalse(draft._edi_is_sendable())

    def test_is_sendable_boleta_modes_and_retry_limit(self):
        boleta = self._boleta()
        self.assertTrue(boleta._edi_is_sendable())
        self.company.sunat_boleta_mode = "summary"
        self.assertFalse(boleta._edi_is_sendable())  # lo cubre el resumen diario
        invoice = self._invoice(self.ruc, "F001-00000001", "01")
        self.company.sunat_max_attempts = 2
        self._doc(invoice, "error")
        self.assertTrue(invoice._edi_is_sendable())
        self._doc(invoice, "error")
        invoice.invalidate_recordset()
        self.assertEqual(invoice.sunat_attempts, 2)
        self.assertFalse(invoice._edi_is_sendable())

    def test_print_fields(self):
        # Sin renombrar: conserva la numeración genérica de Odoo (se crea primero, porque Odoo numera el
        # siguiente comprobante a partir del nombre del anterior).
        generic = self._invoice(self.ruc, None, "01")
        invoice = self._invoice(self.ruc, "F001-00000001", "01")
        self.assertEqual((invoice.sunat_number, invoice.sunat_doc_title), ("F001-00000001", "FACTURA ELECTRÓNICA"))
        self.assertTrue(invoice.sunat_legend.startswith("SON: "))
        qr = "|".join(["20000000001", "01", "F001", "00000001", "45.09", "295.59", "2026-10-05", "6",
                       "20131312955", ""])
        self.assertEqual(invoice.sunat_qr_url,
                         "/report/barcode/?barcode_type=QR&value=%s&width=140&height=140" % quote_plus(qr))
        ticket = self._invoice(self.anonymous, "B001-00000001", "03")
        self.assertIn(quote_plus("|0|-|"), ticket.sunat_qr_url)  # cliente sin documento: tipo 0 y «-»
        self.assertEqual((generic.sunat_number, generic.sunat_qr_url), (generic.name, ""))

    def test_hash_comes_from_the_signed_xml_digest(self):
        invoice = self._invoice(self.ruc, "F001-00000001", "01")
        xml = (b'<Invoice xmlns:ext="urn:oasis:names:specification:ubl:schema:xsd:CommonExtensionComponents-2">'
               b"<ext:UBLExtensions><ext:UBLExtension><ext:ExtensionContent/></ext:UBLExtension></ext:UBLExtensions>"
               b"</Invoice>")
        signed = signer.sign_xml(xml, self.pfx, "clave1234")
        doc = self.env["sunat.document"].create({
            "move_id": invoice.id, "name": "d", "state": "accepted", "xml_file": base64.b64encode(signed)})
        self.assertTrue(doc.digest_value)
        self.assertEqual(invoice.sunat_hash, doc.digest_value)
        broken = self.env["sunat.document"].create({
            "move_id": invoice.id, "name": "e", "xml_file": base64.b64encode(b"no es xml")})
        self.assertFalse(broken.digest_value)

    def test_auto_send_on_post_only_when_configured(self):
        with mock.patch(self.AM + "._edi_try_send", autospec=True) as send:
            self._move("out_invoice", self.ruc, None, sunat_doc_type="01")
            send.assert_not_called()  # envío manual por defecto
            self.company.sunat_auto_send = "post"
            move = self._move("out_invoice", self.ruc, None, sunat_doc_type="01")
        send.assert_called_once()
        self.assertEqual(send.call_args.args[0], move)

    def test_try_send_never_breaks_the_accounting_flow(self):
        invoice = self._invoice(self.ruc, "F001-00000001", "01")
        with mock.patch(self.AM + ".action_send_sunat", side_effect=UserError("Falta certificado")):
            invoice._edi_try_send()
        self.assertIn("Envío SUNAT no realizado: Falta certificado", invoice.message_ids[0].body)
        with mock.patch(self.AM + ".action_send_sunat", side_effect=RuntimeError("caída")), \
                mute_logger("odoo.addons.l10n_pe_sunat_edi.models.account_move"):
            invoice._edi_try_send()  # no lanza

    def test_bulk_send_skips_non_sendable_moves(self):
        ok = self._invoice(self.ruc, "F001-00000001", "01")
        skipped = self._invoice(self.ruc, "NV-00000001", "NV")
        with mock.patch(self.AM + ".action_send_sunat", autospec=True) as send:
            (ok | skipped).action_send_sunat_bulk()
        self.assertEqual(send.call_args.args[0], ok)

    def test_boletas_in_summary_mode_are_routed_to_the_summary(self):
        self.company.sunat_boleta_mode = "summary"
        boleta, invoice = self._boleta(), self._invoice(self.ruc, "F001-00000001", "01")
        with mock.patch.object(type(self.Summary), "_send_for_moves", autospec=True) as summary_send, \
                mock.patch.object(BetaAccountMove, "action_send_sunat", autospec=True, return_value=True) as beta_send:
            (boleta | invoice).action_send_sunat()
        self.assertEqual(summary_send.call_args.args[1], boleta)
        self.assertEqual(beta_send.call_args.args[0], invoice)

    def test_cron_sends_only_sendable_recent_moves(self):
        self.company.sunat_auto_send = "cron"
        today = fields.Date.context_today(self.Summary)
        fresh = self._invoice(self.ruc, "F001-00000001", "01", day=today)
        voided = self._invoice(self.ruc, "F001-00000002", "01", day=today)
        voided.sunat_voided = True
        self._invoice(self.ruc, "F001-00000003", "01", day=today - timedelta(days=30))  # fuera de la ventana de 7 días
        with mock.patch(self.AM + "._edi_try_send", autospec=True) as send:
            self.env["account.move"]._cron_edi_send_pending()
        self.assertEqual(send.call_args.args[0], fresh)


@tagged("post_install", "-at_install")
class TestEdiMail(EdiCommon):
    def _doc(self, **kw):
        move = self._invoice(self.ruc, "F001-00000001", "01")
        return self.env["sunat.document"].create(dict({
            "move_id": move.id, "name": "20000000001-01-F001-00000001", "state": "accepted",
            "xml_file": base64.b64encode(b"<xml/>"), "cdr_file": base64.b64encode(ACCEPTED)}, **kw))

    def test_no_mail_without_customer_email(self):
        doc = self._doc()
        self.assertFalse(doc._edi_send_mail())
        self.assertFalse(doc.mail_sent)

    def test_mail_with_pdf_xml_and_cdr_attached(self):
        self.ruc.email = "cliente@example.com"
        doc = self._doc()
        render = mock.patch.object(type(self.env["ir.actions.report"]), "_render_qweb_pdf",
                                   return_value=(b"%PDF-1.4", "pdf"))
        send = mock.patch.object(type(self.env["mail.mail"]), "send")
        with render, send as mail_send:
            self.assertTrue(doc._edi_send_mail())
        mail_send.assert_called_once()
        self.assertTrue(doc.mail_sent)
        mail = self.env["mail.mail"].search([("email_to", "=", "cliente@example.com")], limit=1)
        self.assertEqual(sorted(a.name.rsplit(".", 1)[-1] for a in mail.attachment_ids), ["pdf", "xml", "zip"])
        self.assertIn("F001-00000001", mail.subject)

    def test_mail_failure_does_not_propagate(self):
        self.ruc.email = "cliente@example.com"
        doc = self._doc()
        with mock.patch.object(type(self.env["ir.actions.report"]), "_render_qweb_pdf", side_effect=ValueError("sin wkhtml")), \
                mute_logger("odoo.addons.l10n_pe_sunat_edi.models.sunat_document"):
            self.assertFalse(doc._edi_send_mail())
        self.assertFalse(doc.mail_sent)
