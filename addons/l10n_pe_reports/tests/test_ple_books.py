import base64
import io
import zipfile
from datetime import date
from types import SimpleNamespace
from unittest import mock

from odoo.exceptions import UserError
from odoo.tests.common import tagged

from odoo.addons.l10n_pe_sunat_beta.tests.common import SunatTestCommon

from ..models.ple_report import LABELS_5_1, LABELS_5_3, LABELS_8_1, LABELS_14_1, PleReport
from ..services import ple_common as pc

# Totales del comprobante base de la fixture: 2 x 100.00 + 1 x 50.50 con IGV 18 %.
BASE, IGV, TOTAL = "250.50", "45.09", "295.59"


@tagged("post_install", "-at_install")
class TestPleBooks(SunatTestCommon):
    def _generate(self, book, year=2026, month="10", **company_vals):
        if company_vals:
            self.company.write(company_vals)
        report = self.env["l10n_pe.ple.report"].create({"book": book, "year": year, "month": month})
        report.action_generate()
        return report

    @staticmethod
    def _rows(report, labels):
        """Filas del TXT como diccionarios {etiqueta: valor}; verifica el formato PLE de cada línea."""
        text = base64.b64decode(report.txt_file).decode("cp1252")
        lines = [line for line in text.split("\r\n") if line]
        rows = []
        for line in lines:
            assert line.endswith("|"), "la línea PLE debe terminar en palote: %s" % line
            values = line[:-1].split("|")
            assert len(values) == len(labels), "%d campos, se esperaban %d" % (len(values), len(labels))
            rows.append(dict(zip(labels, values)))
        return rows

    # ------------------------------------------------------------------ 14.1 ventas
    def _sales_fixture(self):
        invoice = self._invoice(self.ruc, "F001-00000001", "01")
        ticket = self._invoice(self.dni, "B001-00000001", "03")
        anonymous = self._invoice(self.anonymous, "B001-00000002", "03")
        credit = self._move("out_refund", self.ruc, "FC01-00000001", "07", reversed_entry_id=invoice.id)
        return invoice, ticket, anonymous, credit

    def test_sales_book_rows_and_amounts(self):
        self._sales_fixture()
        report = self._generate("140100")
        self.assertEqual((report.state, report.record_count), ("done", 4))
        rows = {(r["Tipo CP"], r["Serie"], r["Número"]): r for r in self._rows(report, LABELS_14_1)}
        invoice = rows[("01", "F001", "1")]
        self.assertEqual((invoice["Base gravada"], invoice["IGV/IPM"], invoice["Total"]), (BASE, IGV, TOTAL))
        self.assertEqual((invoice["Tipo doc. cliente"], invoice["N.º doc. cliente"]), ("6", "20131312955"))
        self.assertEqual((invoice["Periodo"], invoice["Fecha emisión"], invoice["Estado"]),
                         ("20261000", "05/10/2026", "1"))
        self.assertEqual(rows[("03", "B001", "1")]["Tipo doc. cliente"], "1")

    def test_sales_book_credit_note_is_negative_and_references_original(self):
        self._sales_fixture()
        credit = next(r for r in self._rows(self._generate("140100"), LABELS_14_1) if r["Tipo CP"] == "07")
        self.assertEqual((credit["Base gravada"], credit["IGV/IPM"], credit["Total"]),
                         ("-" + BASE, "-" + IGV, "-" + TOTAL))
        self.assertEqual((credit["Tipo CP modificado"], credit["Serie CP modificado"],
                          credit["N.º CP modificado"], credit["Fecha CP modificado"]), ("01", "F001", "1", "05/10/2026"))

    def test_sales_book_anonymous_customer_has_no_document_data(self):
        self._sales_fixture()
        row = next(r for r in self._rows(self._generate("140100"), LABELS_14_1)
                   if r["Serie"] == "B001" and r["Número"] == "2")
        self.assertEqual((row["Tipo doc. cliente"], row["N.º doc. cliente"], row["Cliente"]), ("", "", ""))

    def test_sales_book_voided_document_is_reported_with_zeros(self):
        if "sunat_voided" not in self.env["account.move"]._fields:
            self.skipTest("l10n_pe_sunat_edi no instalado")
        invoice = self._invoice(self.ruc, "F001-00000001", "01")
        invoice.sunat_voided = True
        row = self._rows(self._generate("140100"), LABELS_14_1)[0]
        self.assertEqual((row["Base gravada"], row["IGV/IPM"], row["Total"], row["Estado"]),
                         ("0.00", "0.00", "0.00", "2"))

    def test_sales_book_skips_moves_without_series_number_and_notes_it(self):
        # El que conserva la numeración genérica de Odoo (sin serie SUNAT) se crea primero: Odoo numera el
        # siguiente comprobante a partir del nombre del anterior.
        self._invoice(self.ruc, None, "01")
        self._invoice(self.ruc, "F001-00000001", "01")
        report = self._generate("140100")
        self.assertEqual(report.record_count, 1)
        self.assertIn("Omitido", report.notes)

    def test_sales_book_only_includes_the_requested_period(self):
        self._invoice(self.ruc, "F001-00000001", "01", day=date(2026, 9, 30))
        self._invoice(self.ruc, "F001-00000002", "01", day=date(2026, 10, 31))
        self._invoice(self.ruc, "F001-00000003", "01", day=date(2026, 11, 1))
        self.assertEqual(self._generate("140100").record_count, 1)
        self.assertEqual(self._generate("140100", month="9").record_count, 1)

    def test_sales_book_exempt_and_unaffected_lines(self):
        exempt = self.env["account.tax"].create({
            "name": "Exonerado (prueba)", "amount": 0.0, "amount_type": "percent", "type_tax_use": "sale",
            "company_id": self.company.id, "sunat_tax_code": "9997", "sunat_afectacion": "20"})
        self._invoice(self.ruc, "F001-00000001", "01", tax=exempt, items=((1, 100.0),))
        row = self._rows(self._generate("140100"), LABELS_14_1)[0]
        self.assertEqual((row["Exonerada"], row["Base gravada"], row["IGV/IPM"], row["Total"]),
                         ("100.00", "0.00", "0.00", "100.00"))

    # ------------------------------------------------------------------ 8.1 compras
    def _bill(self, ref, move_type="in_invoice", **kw):
        return self._move(move_type, self.ruc, None, ref=ref, **kw)

    def test_purchases_book_rows_and_amounts(self):
        self._bill("F001-00000123")
        report = self._generate("080100")
        row = self._rows(report, LABELS_8_1)[0]
        self.assertEqual((report.record_count, row["Tipo CP"], row["Serie"], row["Número"]),
                         (1, "01", "F001", "123"))
        self.assertEqual((row["Base gravada (op. gravadas)"], row["IGV 1"], row["Total"], row["Estado"]),
                         (BASE, IGV, TOTAL, "1"))
        self.assertEqual((row["Tipo doc. proveedor"], row["N.º doc. proveedor"]), ("6", "20131312955"))

    def test_purchases_book_without_igv_goes_to_not_taxed_and_state_zero(self):
        self._bill("F001-00000124", tax=self.env["account.tax"], items=((1, 100.0),))
        row = self._rows(self._generate("080100"), LABELS_8_1)[0]
        self.assertEqual((row["No gravadas"], row["Base gravada (op. gravadas)"], row["IGV 1"], row["Estado"]),
                         ("100.00", "0.00", "0.00", "0"))

    def test_purchases_book_refund_is_negative(self):
        original = self._bill("F001-00000123")
        self._bill("FC01-00000009", "in_refund", reversed_entry_id=original.id)
        rows = {r["Tipo CP"]: r for r in self._rows(self._generate("080100"), LABELS_8_1)}
        self.assertEqual((rows["07"]["Total"], rows["07"]["IGV 1"]), ("-" + TOTAL, "-" + IGV))
        self.assertEqual((rows["07"]["Tipo CP modificado"], rows["07"]["Serie CP modificado"],
                          rows["07"]["N.º CP modificado"]), ("01", "F001", "123"))

    def test_purchases_book_skips_bills_without_supplier_reference(self):
        self._bill("F001-00000123")
        self._bill(False)
        report = self._generate("080100")
        self.assertEqual(report.record_count, 1)
        self.assertIn("Omitido", report.notes)

    # ------------------------------------------------------------------ 5.1 diario
    def test_journal_book_balances_and_includes_every_line(self):
        self._sales_fixture()
        self._bill("F001-00000123")
        report = self._generate("050100")
        rows = self._rows(report, LABELS_5_1)
        lines = self.env["account.move.line"].search([
            ("company_id", "=", self.company.id), ("parent_state", "=", "posted"),
            ("date", ">=", "2026-10-01"), ("date", "<=", "2026-10-31"),
            ("display_type", "not in", ("line_section", "line_note"))])
        self.assertEqual(len(rows), len(lines))
        self.assertEqual(round(sum(float(r["Debe"]) for r in rows), 2),
                         round(sum(float(r["Haber"]) for r in rows), 2))

    def test_journal_book_structured_field_and_sire(self):
        self._invoice(self.ruc, "F001-00000001", "01")
        self._bill("F001-00000123")
        # ple_sire es True por defecto: las empresas del SIRE no informan el dato estructurado.
        self.assertTrue(self.company.ple_sire)
        sire = self._rows(self._generate("050100"), LABELS_5_1)
        self.assertEqual({r["Dato estructurado"] for r in sire}, {""})
        self.assertIn("SIRE", self._generate("140100").notes)
        structured = {r["Dato estructurado"].split("&")[0]
                      for r in self._rows(self._generate("050100", ple_sire=False), LABELS_5_1)}
        self.assertEqual(structured - {""}, {"140100", "080100"})
        self.assertNotIn("SIRE", self._generate("140100").notes or "")

    # ------------------------------------------------------------------ 5.3 plan contable
    def test_chart_book_lists_each_used_account_once(self):
        self._invoice(self.ruc, "F001-00000001", "01")
        report = self._generate("050300")
        rows = self._rows(report, LABELS_5_3)
        codes = [r["Cuenta"] for r in rows]
        self.assertEqual(len(codes), len(set(codes)))
        self.assertEqual(codes, sorted(codes))
        self.assertEqual(report.record_count, len(codes))
        self.assertTrue(all(r["Código plan"] == "01" for r in rows))

    # ------------------------------------------------------------------ archivo y errores
    def test_file_names_and_xlsx(self):
        report = self._generate("140100")
        self.assertEqual(report.txt_filename, pc.file_name("20000000001", 2026, 10, "140100", False))
        self._invoice(self.ruc, "F001-00000001", "01")
        report = self._generate("140100")
        self.assertEqual(report.txt_filename, pc.file_name("20000000001", 2026, 10, "140100", True))
        self.assertTrue(report.xlsx_filename.endswith(".xlsx"))
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(report.xlsx_file))) as xlsx:
            self.assertIn("Periodo", xlsx.read("xl/sharedStrings.xml").decode())

    def test_text_encoding_is_cp1252_with_accents(self):
        self.ruc.name = "CAFÉ ÑANDÚ SAC"
        self._invoice(self.ruc, "F001-00000001", "01")
        raw = base64.b64decode(self._generate("140100").txt_file)
        self.assertIn("CAFÉ ÑANDÚ SAC".encode("cp1252"), raw)
        self.assertTrue(raw.endswith(b"|\r\n"))

    def test_company_without_valid_ruc_is_rejected(self):
        self.company.vat = "123"
        report = self.env["l10n_pe.ple.report"].create({"book": "140100", "year": 2026, "month": "10"})
        with self.assertRaisesRegex(UserError, "RUC"):
            report.action_generate()

    def test_unsupported_book_is_rejected(self):
        report = self.env["l10n_pe.ple.report"].create({"book": "140100", "year": 2026, "month": "10"})
        with mock.patch.object(PleReport, "_build_book_140100", None), self.assertRaises(UserError):
            report.action_generate()

    def test_period_helpers(self):
        report = self.env["l10n_pe.ple.report"].new({"year": 2028, "month": "2"})
        self.assertEqual(report._period_dates(), (date(2028, 2, 1), date(2028, 2, 29)))
        self.assertEqual(self.env["l10n_pe.ple.report"].new({"year": 2026, "month": "2"})._period_dates()[1],
                         date(2026, 2, 28))
        self.assertEqual(report._period_code(), "20280200")

    def test_currency_factor(self):
        factor = PleReport._currency_factor
        self.assertAlmostEqual(factor(SimpleNamespace(amount_total=100.0, amount_total_signed=-370.0)), 3.7)
        self.assertEqual(factor(SimpleNamespace(amount_total=0.0, amount_total_signed=0.0)), 1.0)

    def test_split_doc_number(self):
        split = PleReport._split_doc_number
        move = SimpleNamespace(_fields={}, ref="f001-00000045", name="BILL/1")
        self.assertEqual(split(move), ("F001", "45"))
        self.assertEqual(split(SimpleNamespace(_fields={}, ref=False, name="SIN-NUMERO-X")), ("", ""))


