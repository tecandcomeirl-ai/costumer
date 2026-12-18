"""Prueba «golden»: el XML de cada tipo de documento debe coincidir byte a byte con la referencia guardada.

Protege los refactors de los generadores (ubl_builder, summary_builder, gre_builder): cualquier cambio
involuntario en el XML que se envía a SUNAT hace fallar la prueba.
Para regenerar las referencias tras un cambio INTENCIONAL:  GOLDEN_UPDATE=1 odoo ... --test-tags /l10n_pe_sunat_edi
"""
import os
from datetime import date

from odoo.tests.common import TransactionCase, tagged

from odoo.addons.l10n_pe_sunat_beta.services import ubl_builder
from odoo.addons.l10n_pe_sunat_edi.services import summary_builder
from odoo.addons.l10n_pe_sunat_gre.services import gre_builder

GOLDEN_DIR = os.path.join(os.path.dirname(__file__), "golden")
DAY = date(2026, 10, 5)


@tagged("post_install", "-at_install")
class TestXmlGolden(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        pen = env.ref("base.PEN")
        pen.active = True
        cls.company = env.company
        cls.company.write({"vat": "20000000001", "name": "EMPRESA DE PRUEBA SAC"})
        cls.tax = env["account.tax"].create({
            "name": "IGV 18% (golden)", "amount": 18.0, "amount_type": "percent", "type_tax_use": "sale",
            "company_id": cls.company.id, "sunat_tax_code": "1000", "sunat_afectacion": "10"})
        peru = env.ref("base.pe")
        id_type = env["l10n_latam.identification.type"]
        cls.ruc = env["res.partner"].create({
            "name": "CLIENTE RUC SAC", "vat": "20131312955", "country_id": peru.id, "street": "AV. X 1",
            "l10n_latam_identification_type_id": id_type.search([("l10n_pe_vat_code", "=", "6")], limit=1).id})
        cls.dni = env["res.partner"].create({
            "name": "JUAN PEREZ", "vat": "12345678", "country_id": peru.id, "street": "JR. Y 2",
            "l10n_latam_identification_type_id": id_type.search([("l10n_pe_vat_code", "=", "1")], limit=1).id})
        cls.pen = pen

    def _invoice(self, partner, name, doc_type):
        move = self.env["account.move"].create({
            "move_type": "out_invoice", "partner_id": partner.id, "invoice_date": DAY, "currency_id": self.pen.id,
            "invoice_line_ids": [
                (0, 0, {"name": "Producto A", "quantity": 2, "price_unit": 100.0, "tax_ids": [(6, 0, self.tax.ids)]}),
                (0, 0, {"name": "Servicio B", "quantity": 1, "price_unit": 50.5, "tax_ids": [(6, 0, self.tax.ids)]})]})
        move.action_post()
        move.sunat_doc_type = doc_type
        # Serie y correlativo SUNAT en el nombre (los diarios de prueba usan la numeración genérica de Odoo).
        self.env.cr.execute("UPDATE account_move SET name=%s WHERE id=%s", (name, move.id))
        move.invalidate_recordset()
        return move

    def _check(self, filename, xml):
        path = os.path.join(GOLDEN_DIR, filename)
        xml = xml if isinstance(xml, bytes) else xml.encode()
        if os.environ.get("GOLDEN_UPDATE"):
            with open(path, "wb") as fh:
                fh.write(xml)
        with open(path, "rb") as fh:
            self.assertEqual(xml, fh.read(), "El XML de %s cambió respecto a la referencia." % filename)

    def test_documents_match_reference(self):
        invoice = self._invoice(self.ruc, "F001-00000001", "01")
        ticket = self._invoice(self.dni, "B001-00000001", "03")
        credit = self._invoice(self.ruc, "FC01-00000001", "07")
        original = {"series": "F001", "number": "00000001", "doc_type": "01"}
        self._check("factura.xml", ubl_builder.build_document(invoice, "01", "F001", "00000001"))
        self._check("boleta.xml", ubl_builder.build_document(ticket, "03", "B001", "00000001"))
        self._check("nota_credito.xml", ubl_builder.build_document(credit, "07", "FC01", "00000001", original))

        summary_model = self.env["sunat.summary"]
        base = {"company_id": self.company.id, "reference_date": DAY, "issue_date": DAY}
        daily = summary_model.create(dict(base, kind="RC", line_ids=[(0, 0, {"move_id": ticket.id})]))
        self._check("resumen_rc.xml", summary_builder.build_summary(daily))
        voided = summary_model.create(dict(
            base, kind="RA", line_ids=[(0, 0, {"move_id": invoice.id, "reason": "ERROR DE DIGITACION"})]))
        self._check("baja_ra.xml", summary_builder.build_voided(voided))

    def test_despatch_matches_reference(self):
        gre = self.env["sunat.gre"].create({
            "partner_id": self.ruc.id, "partner_vat": "20123456789", "partner_doc_type": "6",
            "number": "1", "series": "T001", "date_issue": DAY, "time_issue": "10:00:00",
            "gross_weight": 10.0, "packages": 1, "origin_ubigeo": "150101", "origin_address": "Av. Origen 123",
            "dest_ubigeo": "040101", "dest_address": "Calle Destino 456", "driver_doc": "12345678",
            "driver_first_name": "Juan", "driver_last_name": "Perez", "driver_license": "Q12345678",
            "vehicle_plate": "ABC123", "line_ids": [(0, 0, {"description": "Caja de prueba", "quantity": 5})]})
        self._check("gre.xml", gre_builder.build_despatch(gre))
