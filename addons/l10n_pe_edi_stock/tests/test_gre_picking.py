from unittest import mock

from odoo.exceptions import UserError
from odoo.tests.common import tagged
from odoo.tools import mute_logger

from odoo.addons.l10n_pe_sunat_gre.services import gre_client
from odoo.addons.l10n_pe_sunat_gre.tests.common import GreCommon

PARTNER_UBIGEO = "odoo.addons.l10n_pe_sunat_gre.models.stock_picking.partner_ubigeo"


class PickingFixture(GreCommon):
    """Almacén, producto, conductor y vehículo de prueba, y ayudantes para crear y validar operaciones."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.warehouse = cls.env["stock.warehouse"].search([("company_id", "=", cls.company.id)], limit=1)
        cls.company.sunat_ubigeo = "150101"
        cls.company.partner_id.street = "Av. Principal 100"
        cls.product = cls.env["product.product"].create({
            "name": "Caja de herramientas", "default_code": "CH1", "type": "consu", "weight": 2.0})
        cls.driver = cls.env["l10n_pe.driver"].create({
            "first_name": "Ana", "last_name": "Rojas", "doc_number": "87654321", "license": "Q999"})
        cls.vehicle = cls.env["l10n_pe.vehicle"].create({"plate": "xyz-987"})

    def _picking(self, partner=None, qty=3.0, **extra):
        picking_type = self.warehouse.out_type_id
        dest = self.env.ref("stock.stock_location_customers")
        vals = {
            "picking_type_id": picking_type.id, "partner_id": (partner or self.ruc).id,
            "location_id": picking_type.default_location_src_id.id, "location_dest_id": dest.id,
            "move_ids": [(0, 0, {
                "product_id": self.product.id, "product_uom_qty": qty, "product_uom": self.product.uom_id.id,
                "location_id": picking_type.default_location_src_id.id, "location_dest_id": dest.id})]}
        vals.update(extra)
        return self.env["stock.picking"].create(vals)

    def _require_auto_send(self):
        """El envío automático lo configura l10n_pe_sunat_edi (opcional para este módulo)."""
        if "sunat_auto_send" not in self.company._fields:
            self.skipTest("l10n_pe_sunat_edi no instalado: sin envío automático configurable")

    def _validate(self, picking):
        picking.action_confirm()
        picking.move_ids.write({"quantity": 3.0, "picked": True})
        picking.button_validate()



@tagged("post_install", "-at_install")
class TestGrePicking(PickingFixture):
    """GRE desde operaciones de inventario con los datos de transporte de l10n_pe_edi_stock."""

    def test_transport_data_is_copied_to_the_gre(self):
        self.warehouse.sunat_ubigeo = "040101"
        picking = self._picking(
            sunat_driver_id=self.driver.id, sunat_vehicle_id=self.vehicle.id, sunat_gre_reason="04",
            sunat_packages=4, sunat_gross_weight=12.5)
        vals = picking._prepare_sunat_gre_vals()
        self.assertEqual((vals["driver_id"], vals["vehicle_id"], vals["reason"], vals["packages"],
                          vals["gross_weight"], vals["origin_ubigeo"], vals["transport_mode"]),
                         (self.driver.id, self.vehicle.id, "04", 4, 12.5, "040101", "02"))

    def test_gross_weight_is_computed_from_the_moves(self):
        self.assertEqual(self._picking(qty=3.0).sunat_gross_weight, 6.0)

    def test_gre_created_from_picking_completes_driver_and_vehicle(self):
        picking = self._picking(sunat_driver_id=self.driver.id, sunat_vehicle_id=self.vehicle.id)
        gre = self.Gre.create(picking._prepare_sunat_gre_vals())
        gre._onchange_driver_id()
        gre._onchange_vehicle_id()
        self.assertEqual((gre.driver_doc, gre.driver_license, gre.vehicle_plate), ("87654321", "Q999", "XYZ987"))

    def test_related_document_number(self):
        invoice = self._invoice(self.ruc, "F001-00000012", "01")
        gre = self.Gre.create({
            "partner_id": self.ruc.id, "series": "T001", "move_id": invoice.id,
            "line_ids": [(0, 0, {"description": "x"})]})
        self.assertEqual((gre.related_doc_type, gre.related_doc_number), ("01", "F001-12"))
        self.assertEqual(gre.name, "Borrador GRE")
        gre.number = "00000007"
        self.assertEqual(gre.name, "T001-00000007")


    def test_driver_vehicle_and_carrier_onchange(self):
        carrier = self.env["res.partner"].create({"name": "TRANSPORTES SAC", "vat": "20123456789"})
        gre = self.Gre.new({"driver_id": self.driver.id, "vehicle_id": self.vehicle.id, "carrier_id": carrier.id})
        gre._onchange_driver_id()
        gre._onchange_vehicle_id()
        gre._onchange_carrier_id()
        self.assertEqual((gre.driver_doc, gre.driver_first_name, gre.driver_license, gre.vehicle_plate),
                         ("87654321", "Ana", "Q999", "XYZ987"))
        self.assertEqual((gre.carrier_vat, gre.carrier_name), ("20123456789", "TRANSPORTES SAC"))

    def test_related_invoice_without_sales_module_data(self):
        self.assertFalse(self._picking()._sunat_related_invoice())

    # ------------------------------------------------------------------ GRE automática al validar
    def test_validating_creates_gre_only_when_configured(self):
        picking = self._picking()
        self._validate(picking)
        self.assertEqual((picking.state, len(picking.sunat_gre_ids)), ("done", 0))
        self.warehouse.out_type_id.sunat_auto_gre = True
        auto = self._picking()
        self._validate(auto)
        self.assertEqual((len(auto.sunat_gre_ids), auto.sunat_gre_ids.state), (1, "draft"))  # sin envío automático

    def test_auto_gre_is_sent_when_company_sends_automatically(self):
        self.warehouse.out_type_id.sunat_auto_gre = True
        self._require_auto_send()
        self.company.sunat_auto_send = "post"
        picking = self._picking(sunat_driver_id=self.driver.id, sunat_vehicle_id=self.vehicle.id)
        with mock.patch(PARTNER_UBIGEO, return_value="150101"), \
                mock.patch.object(gre_client, "send_gre", return_value="T-1"), \
                mock.patch.object(gre_client, "get_status", return_value=("98", None, None)):
            self._validate(picking)
        self.assertEqual(picking.sunat_gre_ids.state, "sent")
        self.assertEqual(picking.sunat_gre_ids.ticket, "T-1")

    def test_incomplete_auto_gre_stays_draft_and_warns_in_the_chatter(self):
        """Sin conductor/vehículo/ubigeo la guía no se envía, pero la validación del inventario sigue."""
        self.warehouse.out_type_id.sunat_auto_gre = True
        self._require_auto_send()
        self.company.sunat_auto_send = "post"
        picking = self._picking()
        with mute_logger("odoo.addons.l10n_pe_edi_stock.models.stock"):
            self._validate(picking)
        self.assertEqual(picking.state, "done")
        self.assertEqual(picking.sunat_gre_ids.state, "draft")
        self.assertIn("No se pudo generar la GRE automática", picking.message_ids[0].body)

    def test_auto_gre_failure_never_blocks_the_validation(self):
        self.warehouse.out_type_id.sunat_auto_gre = True
        picking = self._picking()
        with mock.patch.object(type(self.Gre), "create", side_effect=UserError("sin datos")), \
                mute_logger("odoo.addons.l10n_pe_edi_stock.models.stock"):
            self._validate(picking)
        self.assertEqual(picking.state, "done")
        self.assertIn("No se pudo generar la GRE automática", picking.message_ids[0].body)


@tagged("post_install", "-at_install")
class TestUomCodes(GreCommon):
    def test_new_uoms_get_sunat_codes_from_their_name(self):
        uom = self.env["uom.uom"].create({"name": "caja", "relative_factor": 1.0})
        self.assertEqual((uom.sunat_uom_code, uom.sunat_ple_uom_code), ("BX", "12"))
        explicit = self.env["uom.uom"].create({
            "name": "Raro", "relative_factor": 1.0, "sunat_uom_code": "ZZZ", "sunat_ple_uom_code": "99"})
        self.assertEqual((explicit.sunat_uom_code, explicit.sunat_ple_uom_code), ("ZZZ", "99"))


@tagged("post_install", "-at_install")
class TestPickingUomCode(PickingFixture):
    """La guía toma el código SUNAT de la unidad de medida (editable), con la tabla por nombre como respaldo."""

    def _uom_code(self, **uom_vals):
        uom = self.env["uom.uom"].create(dict({"relative_factor": 1.0}, **uom_vals))
        self.product.uom_id = uom
        picking = self._picking()
        return picking._prepare_sunat_gre_vals()["line_ids"][0][2]["uom_code"]

    def test_code_stored_in_the_uom_wins(self):
        self.assertEqual(self._uom_code(name="Bulto especial", sunat_uom_code="ZZ"), "ZZ")

    def test_falls_back_to_the_name_table(self):
        self.assertEqual(self._uom_code(name="Docena X", sunat_uom_code=False, sunat_ple_uom_code="99"), "NIU")
        picking_uom = self.env["uom.uom"].create({"name": "kg", "relative_factor": 1.0})
        picking_uom.sunat_uom_code = False
        self.assertEqual(self.env["stock.picking"]._sunat_uom_code(picking_uom), "KGM")
