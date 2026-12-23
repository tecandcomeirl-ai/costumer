from odoo.exceptions import UserError
from odoo.tests.common import tagged

from odoo.addons.l10n_pe_sunat_beta.tests.common import SunatTestCommon


@tagged("post_install", "-at_install")
class TestDetractionRules(SunatTestCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.code = cls.env["sunat.detraction.code"].create({
            "code": "T99", "name": "Servicio de prueba", "rate": 12.0, "min_amount": 700.0, "annex": "3"})
        cls.company.sunat_detraction_round = False  # por defecto SÍ redondea al sol; cada prueba lo activa si lo necesita
        cls.service = cls.env["product.product"].create({
            "name": "Servicio sujeto", "type": "service", "sunat_detraction_code_id": cls.code.id})

    def _invoice_with(self, price, doc_type="01", name="F001-00000001", partner=None, **kw):
        move = self.env["account.move"].create({
            "move_type": "out_invoice", "partner_id": (partner or self.ruc).id, "invoice_date": "2026-10-05",
            "invoice_line_ids": [(0, 0, {"product_id": self.service.id, "name": "Servicio", "quantity": 1,
                                         "price_unit": price, "tax_ids": [(6, 0, self.tax.ids)]})], **kw})
        move.action_post()
        move.sunat_doc_type = doc_type
        self.env.cr.execute("UPDATE account_move SET name=%s WHERE id=%s", (name, move.id))
        move.invalidate_recordset()
        return move

    def test_code_is_taken_from_the_product(self):
        self.assertEqual(self._invoice_with(1000.0).sunat_detraction_code_id, self.code)

    def test_amount_over_minimum(self):
        move = self._invoice_with(1000.0)  # total 1180.00 > 700
        self.assertEqual((move.sunat_detraction_rate, move.sunat_detraction_amount), (12.0, 141.6))

    def test_amount_at_or_below_minimum_has_no_detraction(self):
        below = self._invoice_with(500.0)  # total 590.00 < 700
        self.assertEqual((below.sunat_detraction_rate, below.sunat_detraction_amount), (0.0, 0.0))
        self.code.min_amount = 1180.0
        exact = self._invoice_with(1000.0, name="F001-00000002")  # la ley exige SUPERAR el mínimo
        self.assertEqual(exact.sunat_detraction_amount, 0.0)

    def test_rounding_to_whole_soles(self):
        self.company.sunat_detraction_round = True
        move = self._invoice_with(1000.0)  # 141.60 -> 142
        self.assertEqual(move.sunat_detraction_amount, 142.0)
        self.assertEqual(self._invoice_with(1010.0, name="F001-00000002").sunat_detraction_amount, 143.0)  # 143.016

    def test_foreign_currency_is_converted_to_company_currency(self):
        eur = self.env.ref("base.EUR")
        eur.active = True
        self.env["res.currency.rate"].create({
            "currency_id": eur.id, "name": "2026-01-01", "company_id": self.company.id,
            "rate": 0.5})  # 1 EUR = 2 monedas de la compañía
        move = self._invoice_with(500.0, currency_id=eur.id)  # 590 EUR -> 1180 en moneda de la compañía
        self.assertEqual(move.sunat_detraction_amount, 141.6)

    def test_only_invoices_with_detraction_account_can_be_sent(self):
        move = self._invoice_with(1000.0)
        with self.assertRaisesRegex(UserError, "cuenta de detracciones"):
            move._sunat_check_before_send()
        self.company.sunat_detraction_account = "00-000-123456"
        move._sunat_check_before_send()  # ya no falla por la cuenta
        boleta = self._invoice_with(1000.0, doc_type="03", name="B001-00000001", partner=self.dni)
        boleta.sunat_detraction_code_id = self.code  # las boletas no reciben código automático
        with self.assertRaisesRegex(UserError, "solo se informa en facturas"):
            boleta._sunat_check_before_send()

    def test_rounding_is_enabled_by_default(self):
        self.assertTrue(self.env["res.company"]._fields["sunat_detraction_round"].default(self.company))

    def test_display_name(self):
        self.assertEqual(self.code.display_name, "T99 - Servicio de prueba (12.0%)")
