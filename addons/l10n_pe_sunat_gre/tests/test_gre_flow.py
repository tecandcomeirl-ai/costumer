import base64
from unittest import mock

from odoo.exceptions import UserError, ValidationError
from odoo.tests.common import tagged
from odoo.tools import mute_logger

from ..services import gre_client
from .common import ACCEPTED, REJECTED, GreCommon

GRE_MODULE = "odoo.addons.l10n_pe_sunat_gre.models.sunat_gre"


@tagged("post_install", "-at_install")
class TestGreFlow(GreCommon):
    # ------------------------------------------------------------------ envío y estados
    def test_accepted_flow(self):
        gre = self._gre()
        send = self._send(gre)
        self.assertEqual((gre.state, gre.ticket, gre.response_code), ("accepted", "T-9", "0"))
        self.assertTrue(gre.number)
        base = "20000000001-09-T001-%s" % gre.number
        self.assertEqual(send.call_args.args[1:2], (base,))
        self.assertIn(b"SignSUNAT", base64.b64decode(gre.xml_file))
        self.assertTrue(gre.zip_file and gre.cdr_file)
        attachment = self.env["ir.attachment"].search([("res_model", "=", "sunat.gre"), ("res_id", "=", gre.id)])
        self.assertTrue(attachment.name.startswith("R-20000000001-09-"))

    def test_number_is_assigned_once_and_consecutive(self):
        first, second = self._gre(), self._gre()
        self._send(first)
        self._send(second)
        self.assertEqual(int(second.number), int(first.number) + 1)
        number = first.number
        first.action_reset_draft()  # una GRE aceptada no vuelve a borrador
        self.assertEqual(first.state, "accepted")
        self.assertEqual(first.number, number)

    def test_in_process_then_accepted_without_cdr(self):
        gre = self._gre()
        self._send(gre, status=("98", None, None))
        self.assertEqual(gre.state, "sent")
        with mock.patch.object(gre_client, "get_status", return_value=("0", None, None)):
            gre.action_check_ticket()
        self.assertEqual((gre.state, gre.response_code), ("accepted", "0"))

    def test_rejected_by_cdr_code_and_by_status_99(self):
        gre = self._gre()
        self._send(gre, status=("0", REJECTED, None))
        self.assertEqual((gre.state, gre.response_code), ("rejected", "2017"))
        gre.action_reset_draft()
        self.assertEqual(gre.state, "draft")
        self._send(gre, status=("99", ACCEPTED, "Error en el XML"))
        self.assertEqual((gre.state, gre.response_code, gre.response_message), ("rejected", "99", "Error en el XML"))
        self.assertTrue(gre.cdr_file)

    def test_service_errors_are_recorded_not_raised(self):
        gre = self._gre()
        with mock.patch.object(gre_client, "send_gre", side_effect=gre_client.GreError("1033", "Zip inválido")):
            gre.action_send()
        self.assertEqual((gre.state, gre.response_code, gre.response_message), ("error", "1033", "Zip inválido"))
        gre.action_reset_draft()
        with mock.patch.object(gre_client, "send_gre", side_effect=RuntimeError("boom")), mute_logger(GRE_MODULE):
            gre.action_send()
        self.assertEqual((gre.state, gre.response_message), ("error", "boom"))

    def test_production_with_test_credentials_is_blocked(self):
        self.company.write({"sunat_gre_env": "prod", "sunat_gre_client_id": "cid", "sunat_gre_client_secret": "sec"})
        gre = self._gre()
        # La guarda está en la obtención del token: se simula solo la red, no send_gre.
        with mock.patch("odoo.addons.l10n_pe_sunat_beta.services.oauth.requests.post") as post:
            gre.action_send()
        post.assert_not_called()
        self.assertEqual((gre.state, gre.response_code), ("error", "CFG"))
        self.assertIn("PRODUCCI", gre.response_message)

    def test_ticket_checks(self):
        gre = self._gre()
        self._send(gre, status=("98", None, None))
        with mock.patch.object(gre_client, "get_status", side_effect=gre_client.GreError("RED", "sin red")), \
                self.assertRaises(UserError):
            gre.action_check_ticket()
        with mock.patch.object(gre_client, "get_status", side_effect=gre_client.GreError("RED", "x")), \
                mute_logger(GRE_MODULE):
            self.Gre._cron_check_tickets()  # el cron no se detiene por un error
        self.assertEqual(gre.state, "sent")
        with mock.patch.object(gre_client, "get_status", return_value=("0", ACCEPTED, None)):
            self.Gre._cron_check_tickets()
        self.assertEqual(gre.state, "accepted")

    # ------------------------------------------------------------------ validaciones
    def test_validation_lists_every_problem(self):
        gre = self.Gre.create({"partner_id": self.anonymous.id, "series": "T001", "line_ids": []})
        with self.assertRaises(UserError) as ctx:
            gre.action_send()
        message = str(ctx.exception)
        for expected in ("Falta el documento del destinatario", "Ubigeo de partida", "Ubigeo de llegada",
                         "direcciones", "peso bruto", "al menos un bien", "Transporte privado"):
            self.assertIn(expected, message)

    def test_validation_company_and_public_transport(self):
        self.company.sudo().sunat_cert = False
        self.company.vat = "123"
        gre = self._gre(transport_mode="01")
        with self.assertRaises(UserError) as ctx:
            gre._validate_before_send()
        for expected in ("RUC de la compañía", "certificado", "RUC y razón social del transportista"):
            self.assertIn(expected, str(ctx.exception))

    def test_carrier_ruc_must_have_11_digits(self):
        with self.assertRaises(ValidationError):
            self._gre(transport_mode="01", carrier_vat="2012345678", carrier_name="TRANSPORTES SAC")
        self.assertTrue(self._gre(transport_mode="01", carrier_vat="20123456789", carrier_name="TRANSPORTES SAC"))

    # ------------------------------------------------------------------ cálculos y onchange
    def test_partner_and_line_onchange(self):
        gre = self.Gre.new({"partner_id": self.ruc.id})
        gre._onchange_partner_id()
        self.assertEqual((gre.partner_vat, gre.partner_doc_type), ("20131312955", "6"))
        line = self.env["sunat.gre.line"].new({"product_id": self.env["product.product"].create(
            {"name": "Caja X", "default_code": "CX1"}).id})
        line._onchange_product_id()
        self.assertEqual((line.description, line.product_code), ("Caja X", "CX1"))


@tagged("post_install", "-at_install")
class TestGrePicking(GreCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.warehouse = cls.env["stock.warehouse"].search([("company_id", "=", cls.company.id)], limit=1)
        cls.company.sunat_ubigeo = "150101"
        cls.product = cls.env["product.product"].create({
            "name": "Caja de herramientas", "default_code": "CH1", "type": "consu", "weight": 2.0})

    def _picking(self, partner=None, qty=3.0, code="outgoing"):
        picking_type = self.warehouse.out_type_id if code == "outgoing" else self.warehouse.int_type_id
        dest = self.env.ref("stock.stock_location_customers")
        return self.env["stock.picking"].create({
            "picking_type_id": picking_type.id, "partner_id": partner.id if partner else False,
            "location_id": picking_type.default_location_src_id.id, "location_dest_id": dest.id,
            "move_ids": [(0, 0, {
                "product_id": self.product.id, "product_uom_qty": qty,
                "product_uom": self.product.uom_id.id, "location_id": picking_type.default_location_src_id.id,
                "location_dest_id": dest.id})]})

    def test_gre_values_from_picking(self):
        picking = self._picking(self.ruc)
        vals = picking._prepare_sunat_gre_vals()
        self.assertEqual((vals["reason"], vals["gross_weight"], vals["partner_vat"], vals["partner_doc_type"]),
                         ("01", 6.0, "20131312955", "6"))
        self.assertEqual(vals["origin_ubigeo"], "150101")
        line = vals["line_ids"][0][2]
        self.assertEqual((line["quantity"], line["product_code"], line["description"]),
                         (3.0, "CH1", "[CH1] Caja de herramientas"))
        self.assertEqual(self._picking(self.ruc, code="internal")._prepare_sunat_gre_vals()["reason"], "04")

    def test_gre_requires_destination_partner(self):
        with self.assertRaisesRegex(UserError, "contacto de destino"):
            self._picking()._prepare_sunat_gre_vals()

    def test_create_and_view_actions(self):
        picking = self._picking(self.ruc)
        action = picking.action_create_sunat_gre()
        gre = self.Gre.browse(action["res_id"])
        self.assertEqual((gre.picking_id, gre.partner_id), (picking, self.ruc))
        picking.invalidate_recordset()
        self.assertEqual(picking.sunat_gre_count, 1)
        self.assertEqual(picking.action_view_sunat_gre()["domain"], [("picking_id", "=", picking.id)])
