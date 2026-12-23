"""Prueba «golden»: el XML de cada tipo de documento debe coincidir byte a byte con la referencia guardada.

Protege los refactors de los generadores (ubl_builder, summary_builder, gre_builder): cualquier cambio
involuntario en el XML que se envía a SUNAT hace fallar la prueba.
Para regenerar las referencias tras un cambio INTENCIONAL:  GOLDEN_UPDATE=1 odoo ... --test-tags /l10n_pe_sunat_edi
"""
import os

from odoo.tests.common import tagged

from odoo.addons.l10n_pe_sunat_beta.services import ubl_builder
from odoo.addons.l10n_pe_sunat_beta.tests.common import DAY, SunatTestCommon
from odoo.addons.l10n_pe_sunat_edi.services import summary_builder
from odoo.addons.l10n_pe_sunat_gre.services import gre_builder

GOLDEN_DIR = os.path.join(os.path.dirname(__file__), "golden")


@tagged("post_install", "-at_install")
class TestXmlGolden(SunatTestCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.pen = cls.env.ref("base.PEN")
        cls.pen.active = True

    def _invoice(self, partner, name, doc_type, **kw):
        return super()._invoice(partner, name, doc_type, currency=self.pen, **kw)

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
            "transfer_date": DAY,  # por defecto es «hoy»: sin fijarla, el XML cambiaría cada día
            "gross_weight": 10.0, "packages": 1, "origin_ubigeo": "150101", "origin_address": "Av. Origen 123",
            "dest_ubigeo": "040101", "dest_address": "Calle Destino 456", "driver_doc": "12345678",
            "driver_first_name": "Juan", "driver_last_name": "Perez", "driver_license": "Q12345678",
            "vehicle_plate": "ABC123", "line_ids": [(0, 0, {"description": "Caja de prueba", "quantity": 5})]})
        self._check("gre.xml", gre_builder.build_despatch(gre))
