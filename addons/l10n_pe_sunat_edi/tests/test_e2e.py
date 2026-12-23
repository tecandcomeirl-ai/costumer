"""Pruebas de punta a punta contra un servidor SUNAT simulado (HTTP real en localhost).

Recorren el flujo completo sin simular funciones internas: XML real, firma digital real, ZIP, SOAP/REST por red,
CDR, estados y registros. El servidor (``fake_sunat``) valida usuario/clave, firma, nombre de archivo, totales,
duplicados y bajas. Ver las limitaciones en ``l10n_pe_sunat_beta/tests/fake_sunat.py``.
"""
import base64
import time
from unittest import mock

from odoo.exceptions import UserError
from odoo.tests.common import tagged

from odoo.addons.l10n_pe_sunat_beta.models import res_company as beta_company
from odoo.addons.l10n_pe_sunat_beta.services import signer
from odoo.addons.l10n_pe_sunat_beta.tests.fake_sunat import FakeSunat
from odoo.addons.l10n_pe_sunat_consulta.services import consulta_client

from .test_edi_flow import EdiCommon

PROD_USER, PROD_PASSWORD = "USUARIO1", "Real#2026"


class E2ECommon(EdiCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.sunat = FakeSunat(cls.cert_pem, credentials={
            ("20000000001MODDATOS", "moddatos"), ("20000000001" + PROD_USER, PROD_PASSWORD)})
        cls.addClassCleanup(cls.sunat.stop)

    def setUp(self):
        super().setUp()
        self.sunat.reset()
        self.sunat.polls_before_ready = 0
        self.addCleanup(lambda: self.assertEqual(self.sunat.errors, [], "errores internos del simulador SUNAT"))
        url = self.sunat.url
        for patcher in (
                mock.patch.dict(beta_company.SUNAT_URLS, {"beta": url + "/billService", "prod": url + "/billService"}),
                mock.patch.object(consulta_client, "TOKEN_URL", url + "/v1/clientesextranet/%s/oauth2/token/"),
                mock.patch.object(consulta_client, "VALIDAR_URL",
                                  url + "/v1/contribuyente/contribuyentes/%s/validarcomprobante"),
                mock.patch.object(consulta_client, "CONSULT_CDR_URL", url + "/billConsultService")):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.company.write({
            "sunat_api_client_id": "cid", "sunat_api_client_secret": "sec",
            "sunat_gre_client_id": "gid", "sunat_gre_client_secret": "gsec",
            "sunat_gre_env": "test", "sunat_gre_test_url": url})

    def _sent(self, number=1, doc_type="01", partner=None, **kw):
        serie = {"01": "F001", "03": "B001", "07": "FC01"}[doc_type]
        move = self._invoice(partner or (self.dni if doc_type == "03" else self.ruc),
                             "%s-%08d" % (serie, number), doc_type, **kw)
        move.action_send_sunat()
        return move

    def _doc(self, move):
        return move.sunat_document_ids.sorted("id")[-1]


@tagged("post_install", "-at_install")
class TestE2EDocuments(E2ECommon):
    def test_invoice_is_signed_validated_and_accepted(self):
        invoice = self._sent()
        doc = self._doc(invoice)
        self.assertEqual((doc.state, doc.response_code), ("accepted", "0"))
        self.assertEqual(self.sunat.operations("sendBill")[0][1], "20000000001-01-F001-00000001.zip")
        self.assertIn(("01", "F001", 1), self.sunat.accepted)  # el servidor validó firma, ID y totales
        self.assertTrue(doc.cdr_file and doc.xml_file and doc.zip_file)
        self.assertTrue(invoice.sunat_hash)
        self.assertEqual(invoice.sunat_hash, doc.digest_value)
        self.assertFalse(invoice._edi_is_sendable())
        with self.assertRaisesRegex(UserError, "ya fue aceptado"):
            invoice.action_send_sunat()
        self.assertEqual(len(self.sunat.operations("sendBill")), 1)

    def test_credit_note_and_boleta_individual(self):
        invoice = self._sent()
        credit = self._move("out_refund", self.ruc, "FC01-00000001", "07", reversed_entry_id=invoice.id)
        credit.action_send_sunat()
        boleta = self._sent(1, "03")
        self.assertEqual({self._doc(m).state for m in (credit, boleta)}, {"accepted"})
        self.assertEqual(set(self.sunat.accepted), {("01", "F001", 1), ("07", "FC01", 1), ("03", "B001", 1)})

    def test_mixed_taxes_and_discount_keep_totals_consistent(self):
        """El simulador comprueba suma de líneas, base + IGV = total y IGV = 18 % de la base."""
        exempt = self.env["account.tax"].create({
            "name": "Exonerado", "amount": 0.0, "amount_type": "percent", "type_tax_use": "sale",
            "company_id": self.company.id, "sunat_tax_code": "9997", "sunat_afectacion": "20"})
        mixed = self._invoice(self.ruc, "F001-00000001", "01", items=((1, 100.0), (2, 33.33, exempt), (3, 9.99)))
        discounted = self._invoice(self.ruc, "F001-00000002", "01", items=((3, 19.99), (1, 7.77)), discount=10.0)
        for invoice in (mixed, discounted):
            invoice.action_send_sunat()
            doc = self._doc(invoice)
            self.assertEqual((doc.state, doc.response_code), ("accepted", "0"), invoice.name)
            self.assertTrue(doc.response_message.startswith("El comprobante"), invoice.name)

    def test_tampered_document_is_rejected_with_cdr(self):
        real = signer.sign_xml

        def tamper(xml, pfx, password):
            return real(xml, pfx, password).replace(b"295.59", b"295.58", 1)

        invoice = self._invoice(self.ruc, "F001-00000001", "01")
        with mock.patch.object(signer, "sign_xml", side_effect=tamper):
            invoice.action_send_sunat()
        doc = self._doc(invoice)
        self.assertEqual((doc.state, doc.response_code), ("rejected", "SIM08"))
        self.assertIn("Firma digital inválida", doc.response_message)
        self.assertTrue(doc.cdr_file)
        self.assertFalse(self.sunat.accepted)

    def test_wrong_sol_password_then_retry_succeeds(self):
        invoice = self._invoice(self.ruc, "F001-00000001", "01")
        self.company.sunat_sol_password = "incorrecta"
        invoice.action_send_sunat()
        doc = self._doc(invoice)
        self.assertEqual((doc.state, doc.response_code), ("error", "0102"))
        self.assertEqual(invoice.sunat_attempts, 1)
        self.assertTrue(invoice._edi_is_sendable())  # aún puede reintentarse
        self.company.sunat_sol_password = "moddatos"
        invoice.action_send_sunat()
        self.assertEqual(self._doc(invoice).state, "accepted")
        self.assertFalse(invoice._edi_is_sendable())

    def test_unreachable_server_is_an_error_and_recovers_later(self):
        invoice = self._invoice(self.ruc, "F001-00000001", "01")
        with mock.patch.dict(beta_company.SUNAT_URLS, {"beta": "http://127.0.0.1:9/billService"}):
            invoice.action_send_sunat()
        doc = self._doc(invoice)
        self.assertEqual((doc.state, doc.response_code), ("error", "RED"))
        self.assertIn("No se pudo conectar", doc.response_message)
        invoice.action_send_sunat()
        self.assertEqual(self._doc(invoice).state, "accepted")

    def test_resending_an_already_registered_file_is_reported(self):
        invoice = self._sent()
        invoice.sunat_document_ids.unlink()  # se perdió el registro local: SUNAT ya lo tiene
        invoice.action_send_sunat()
        doc = self._doc(invoice)
        self.assertEqual((doc.state, doc.response_code), ("error", "1033"))

    def test_retry_limit_stops_automatic_sending(self):
        self.company.write({"sunat_sol_password": "incorrecta", "sunat_max_attempts": 2})
        invoice = self._invoice(self.ruc, "F001-00000001", "01")
        for _attempt in range(2):
            invoice.action_send_sunat()
        invoice.invalidate_recordset()
        self.assertEqual(invoice.sunat_attempts, 2)
        self.assertFalse(invoice._edi_is_sendable())

    def test_bulk_send_of_many_invoices(self):
        invoices = self.env["account.move"].browse()
        for number in range(1, 21):
            invoices |= self._invoice(self.ruc, "F001-%08d" % number, "01")
        started = time.monotonic()
        invoices.action_send_sunat_bulk()
        elapsed = time.monotonic() - started
        self.assertEqual({self._doc(m).state for m in invoices}, {"accepted"})
        self.assertEqual(len(self.sunat.accepted), 20)
        self.assertEqual(len({self._doc(m).digest_value for m in invoices}), 20)  # cada firma es distinta
        self.assertLess(elapsed, 60, "20 comprobantes tardaron %.1f s" % elapsed)


@tagged("post_install", "-at_install")
class TestE2ESummaryAndVoid(E2ECommon):
    def test_daily_summary_with_pending_ticket(self):
        self.company.sunat_boleta_mode = "summary"
        self.sunat.polls_before_ready = 1
        boletas = self._boleta(1) | self._boleta(2)
        boletas.action_send_sunat()
        summary = self.Summary.search([("company_id", "=", self.company.id)], order="id desc", limit=1)
        self.assertEqual((summary.kind, summary.state), ("RC", "sent"))  # SUNAT aún procesa (estado 98)
        self.assertFalse(self.env["sunat.document"].search([("move_id", "in", boletas.ids)]))
        self.Summary._cron_check_tickets()
        self.assertEqual(summary.state, "accepted")
        self.assertEqual({self._doc(b).state for b in boletas}, {"accepted"})
        self.assertEqual(len(self.sunat.operations("getStatus")), 2)

    def test_boleta_already_sent_individually_cannot_be_summarized_again(self):
        boleta = self._sent(1, "03")
        summaries = self.Summary._create_rc(self.company, boleta.invoice_date, boleta)
        summaries.action_send()
        self.assertEqual((summaries.state, summaries.response_code), ("rejected", "SIM03"))

    def test_void_invoice_then_consult_and_report(self):
        if "l10n_pe.ple.report" not in self.env:
            self.skipTest("l10n_pe_reports no instalado: se omite la parte del libro PLE")
        invoice = self._sent()
        wizard = self.env["sunat.void.wizard"].create({"move_id": invoice.id, "reason": "ERROR DE DIGITACION"})
        action = wizard.action_confirm()
        summary = self.Summary.browse(action["res_id"])
        self.assertEqual((summary.kind, summary.state), ("RA", "accepted"))
        self.assertTrue(invoice.sunat_voided)
        self.assertTrue(self.sunat.accepted[("01", "F001", 1)]["voided"])
        # La consulta de validez ahora informa «ANULADO»…
        invoice.action_consult_sunat()
        self.assertEqual(invoice.sunat_cp_state, "2")
        # …y el libro de ventas PLE lo reporta con importes en cero y estado 2.
        report = self.env["l10n_pe.ple.report"].create({"book": "140100", "year": 2026, "month": "10"})
        report.action_generate()
        row = base64.b64decode(report.txt_file).decode("cp1252").split("\r\n")[0].split("|")
        self.assertEqual((row[24], row[34]), ("0.00", "2"))

    def test_void_of_unknown_document_is_rejected_and_not_marked(self):
        invoice = self._invoice(self.ruc, "F001-00000001", "01")
        self.env["sunat.document"].create({"move_id": invoice.id, "name": "x", "state": "accepted"})
        summary = self.Summary._void_move(invoice, "ERROR")
        self.assertEqual((summary.state, summary.response_code), ("rejected", "SIM04"))
        self.assertFalse(invoice.sunat_voided)


@tagged("post_install", "-at_install")
class TestE2EConsultAndGre(E2ECommon):
    def test_validity_query_known_and_unknown_documents(self):
        known = self._sent()
        unknown = self._invoice(self.ruc, "F001-00000099", "01")
        known.action_consult_sunat()
        unknown.action_consult_sunat()
        self.assertEqual((known.sunat_cp_state, unknown.sunat_cp_state), ("1", "0"))
        self.assertEqual([op[1] for op in self.sunat.operations("token")], ["cid", "cid"])  # un token por consulta

    def test_cdr_recovery_in_production(self):
        invoice = self._sent()
        self.company.write({"sunat_env": "prod", "sunat_sol_user": PROD_USER, "sunat_sol_password": PROD_PASSWORD})
        doc = self._doc(invoice)
        doc.action_consult_cdr()
        self.assertEqual(doc.state, "accepted")
        self.assertEqual(self.sunat.operations("getStatusCdr")[0][1], "1")

    def test_wrong_api_secret_is_a_clear_error(self):
        invoice = self._sent()
        self.company.sunat_api_client_secret = "mala"
        with self.assertRaisesRegex(UserError, "401"):
            invoice.action_consult_sunat()

    def _gre(self, **kw):
        vals = {
            "partner_id": self.ruc.id, "partner_vat": "20131312955", "partner_doc_type": "6", "series": "T001",
            "gross_weight": 10.0, "packages": 1, "origin_ubigeo": "150101", "origin_address": "Av. Origen 123",
            "dest_ubigeo": "040101", "dest_address": "Calle Destino 456", "driver_doc": "12345678",
            "driver_first_name": "Juan", "driver_last_name": "Perez", "driver_license": "Q12345678",
            "vehicle_plate": "ABC123", "line_ids": [(0, 0, {"description": "Caja de prueba", "quantity": 5})]}
        vals.update(kw)
        return self.env["sunat.gre"].create(vals)

    def test_gre_end_to_end_with_pending_ticket(self):
        self.sunat.polls_before_ready = 1
        gre = self._gre()
        gre.action_send()
        self.assertEqual((gre.state, bool(gre.ticket)), ("sent", True))
        gre.action_check_ticket()
        self.assertEqual((gre.state, gre.response_code), ("accepted", "0"))
        self.assertEqual([op[0] for op in self.sunat.operations() if op[0].startswith("gre")],
                         ["gre_send", "gre_status", "gre_status"])
        self.assertTrue(gre.cdr_file)

    def test_gre_bad_credentials_and_duplicate(self):
        gre = self._gre()
        self.company.sunat_gre_client_secret = "mala"
        gre.action_send()
        self.assertEqual((gre.state, gre.response_code), ("error", "401"))
        self.company.sunat_gre_client_secret = "gsec"
        gre.action_reset_draft()
        gre.action_send()
        self.assertEqual(gre.state, "accepted")


@tagged("post_install", "-at_install")
class TestE2EReports(E2ECommon):
    def test_printable_representation(self):
        """HTML de la representación impresa. El PDF real (wkhtmltopdf) no es viable en modo de pruebas de Odoo:
        se verificó aparte con ``odoo shell`` (ver docs/INFORME_FASE4.md)."""
        self.company.partner_id.street = "AV. EMISOR 123"
        invoice = self._sent()
        html, _kind = self.env["ir.actions.report"]._render_qweb_html("l10n_pe_sunat_edi.action_report_cpe", invoice.ids)
        for expected in (b"F001-00000001", b"FACTURA ELECTR", b"SON:", b"barcode", invoice.sunat_hash.encode(),
                         b"CLIENTE RUC SAC", b"20131312955", b"EMPRESA DE PRUEBA SAC", b"AV. EMISOR 123"):
            self.assertIn(expected, html)
