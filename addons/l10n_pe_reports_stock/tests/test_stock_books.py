import base64
from datetime import datetime

from odoo.tests.common import tagged

from odoo.addons.l10n_pe_sunat_beta.tests.common import SunatTestCommon

from ..models.ple_report import LABELS_12_1, LABELS_13_1, PleReport, _in_location


@tagged("post_install", "-at_install")
class TestStockBooks(SunatTestCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.warehouse = cls.env["stock.warehouse"].search([("company_id", "=", cls.company.id)], limit=1)
        cls.product = cls.env["product.product"].create({
            "name": "Tornillo", "default_code": "TOR1", "type": "consu", "is_storable": True,
            "standard_price": 5.0})
        cls.supplier = cls.env.ref("stock.stock_location_suppliers")
        cls.customer = cls.env.ref("stock.stock_location_customers")

    def _transfer(self, picking_type, src, dest, qty, when):
        picking = self.env["stock.picking"].create({
            "picking_type_id": picking_type.id, "location_id": src.id, "location_dest_id": dest.id,
            "move_ids": [(0, 0, {
                "product_id": self.product.id, "product_uom_qty": qty, "product_uom": self.product.uom_id.id,
                "location_id": src.id, "location_dest_id": dest.id})]})
        picking.action_confirm()
        picking.move_ids.write({"quantity": qty, "picked": True})
        picking.button_validate()
        picking.move_ids.write({"date": when})
        return picking

    def _receive(self, qty, when):
        return self._transfer(self.warehouse.in_type_id, self.supplier, self.warehouse.lot_stock_id, qty, when)

    def _deliver(self, qty, when):
        return self._transfer(self.warehouse.out_type_id, self.warehouse.lot_stock_id, self.customer, qty, when)

    def _movements(self):
        self._receive(5, datetime(2026, 9, 20, 10))   # saldo inicial del periodo (mes anterior)
        self._receive(10, datetime(2026, 10, 5, 10))
        self._deliver(4, datetime(2026, 10, 9, 15))

    def _generate(self, book, month="10"):
        report = self.env["l10n_pe.ple.report"].create({"book": book, "year": 2026, "month": month})
        report.action_generate()
        text = base64.b64decode(report.txt_file).decode("cp1252")
        labels = LABELS_12_1 if book == "120100" else LABELS_13_1
        rows = []
        for line in (ln for ln in text.split("\r\n") if ln):
            self.assertTrue(line.endswith("|"))
            values = line[:-1].split("|")
            self.assertEqual(len(values), len(labels))
            rows.append(dict(zip(labels, values)))
        return report, rows

    def test_physical_inventory_book(self):
        self._movements()
        report, rows = self._generate("120100")
        self.assertEqual(report.record_count, 3)
        opening, entry, exit_ = rows
        self.assertEqual((opening["Tipo operación"], opening["Entradas"], opening["Salidas"]), ("16", "5.00", "0.00"))
        self.assertEqual((entry["Tipo operación"], entry["Entradas"], entry["Salidas"], entry["Fecha"]),
                         ("02", "10.00", "0.00", "05/10/2026"))
        self.assertEqual((exit_["Tipo operación"], exit_["Entradas"], exit_["Salidas"]), ("01", "0.00", "-4.00"))
        self.assertEqual((entry["Código existencia"], entry["Descripción"], entry["Establecimiento anexo"],
                          entry["Periodo"]), ("TOR1", "Tornillo", "0000", "20261000"))

    def test_valued_inventory_book_running_balance(self):
        self._movements()
        _report, rows = self._generate("130100")
        self.assertEqual(len(rows), 3)
        self.assertEqual([r["Saldo cantidad"] for r in rows], ["5.0000", "15.0000", "11.0000"])
        self.assertEqual(rows[1]["Cant. ingreso"], "10.0000")
        self.assertEqual(rows[2]["Cant. retiro"], "-4.0000")  # las salidas se informan en negativo
        self.assertEqual({r["Método valuación"] for r in rows} - {"2", "3"}, set())

    def test_period_without_movements_has_no_rows_but_is_generated(self):
        self._movements()
        report, rows = self._generate("120100", month="12")
        self.assertEqual((report.state, report.record_count, rows), ("done", 0, []))
        self.assertTrue(report.txt_filename.endswith("1011.txt") or "0" in report.txt_filename[-6:])

    def test_internal_transfers_are_ignored(self):
        self._receive(10, datetime(2026, 10, 5, 10))
        shelf = self.env["stock.location"].create({"name": "Estante", "location_id": self.warehouse.lot_stock_id.id})
        self._transfer(self.warehouse.int_type_id, self.warehouse.lot_stock_id, shelf, 3, datetime(2026, 10, 6, 10))
        _report, rows = self._generate("120100")
        self.assertEqual(len(rows), 2)  # saldo inicial + la entrada; el traslado interno no cuenta

    def test_operation_types(self):
        loc = self.env["stock.location"]
        supplier, customer = loc.new({"usage": "supplier"}), loc.new({"usage": "customer"})
        internal = loc.new({"usage": "internal"})
        op = PleReport._operation_type
        self.assertEqual((op(supplier, internal, True), op(customer, internal, True), op(internal, internal, True)),
                         ("02", "05", "99"))
        self.assertEqual((op(internal, customer, False), op(internal, supplier, False), op(internal, internal, False)),
                         ("01", "06", "99"))

    def test_transfer_document(self):
        self.assertEqual(PleReport._transfer_doc(self.env["stock.move"]), ("00", "0", "0"))
        picking = self._receive(1, datetime(2026, 10, 5, 10))
        doc_type, series, number = PleReport._transfer_doc(picking.move_ids)
        self.assertEqual((doc_type, series), ("00", "0"))
        self.assertTrue(number.isalnum())
        if "sunat_gre_ids" in picking._fields:
            self.env["sunat.gre"].create({
                "partner_id": self.ruc.id, "series": "T001", "number": "00000005", "state": "accepted",
                "picking_id": picking.id, "line_ids": [(0, 0, {"description": "x"})]})
            self.assertEqual(PleReport._transfer_doc(picking.move_ids), ("09", "T001", "00000005"))

    def test_location_helper(self):
        stock = self.warehouse.lot_stock_id
        self.assertTrue(_in_location(stock, self.warehouse.view_location_id))
        self.assertFalse(_in_location(self.supplier, self.warehouse.view_location_id))
        self.assertFalse(_in_location(False, self.warehouse.view_location_id))
