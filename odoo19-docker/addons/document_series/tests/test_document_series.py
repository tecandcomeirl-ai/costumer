from psycopg2 import IntegrityError

from odoo.exceptions import AccessError
from odoo.tests.common import TransactionCase, tagged
from odoo.tools import mute_logger


@tagged("post_install", "-at_install")
class TestDocumentSeries(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.Series = cls.env["document.series"]
        cls.journal = cls.env["account.journal"].search(
            [("type", "=", "sale"), ("company_id", "=", cls.company.id)], limit=1)

    def _series(self, name="F001", **kw):
        vals = {"name": name, "document_type": "invoice", "model_name": "account.move"}
        vals.update(kw)
        return self.Series.create(vals)

    # -- secuencia y correlativos ------------------------------------------------
    def test_creates_sequence_with_prefix_and_padding(self):
        series = self._series()
        self.assertTrue(series.sequence_id)
        self.assertEqual((series.sequence_id.prefix, series.sequence_id.padding), ("F001-", 8))
        self.assertEqual(series.sequence_id.implementation, "no_gap")

    def test_consecutive_numbers_without_gaps(self):
        series = self._series()
        self.assertEqual([series.get_next_number() for _i in range(3)],
                         ["F001-00000001", "F001-00000002", "F001-00000003"])

    def test_two_series_are_independent(self):
        invoices, tickets = self._series("F001"), self._series("B001", document_type="receipt")
        invoices.get_next_number()
        invoices.get_next_number()
        self.assertEqual(tickets.get_next_number(), "B001-00000001")

    def test_next_number_can_be_set(self):
        series = self._series()
        self.assertEqual(series.next_number, 1)
        series.next_number = 100
        self.assertEqual(series.get_next_number(), "F001-00000100")
        # La secuencia avanza por SQL: se invalida la caché (en pantalla cada lectura es una petición nueva).
        series.invalidate_recordset()
        series.sequence_id.invalidate_recordset()
        self.assertEqual(series.next_number, 101)

    def test_custom_padding(self):
        self.assertEqual(self._series("T001", padding=6).get_next_number(), "T001-000001")

    def test_rename_and_padding_update_the_sequence(self):
        series = self._series()
        series.write({"name": "F002", "padding": 5})
        self.assertEqual((series.sequence_id.prefix, series.sequence_id.padding), ("F002-", 5))
        self.assertEqual(series.get_next_number(), "F002-00001")

    def test_unlink_removes_the_sequence(self):
        series = self._series()
        sequence = series.sequence_id
        series.unlink()
        self.assertFalse(sequence.exists())

    # -- unicidad ----------------------------------------------------------------
    def test_duplicate_series_is_rejected(self):
        self._series("F001")
        with self.assertRaises(IntegrityError), mute_logger("odoo.sql_db"):
            self._series("F001")

    def test_same_name_allowed_for_other_model(self):
        self._series("T001")
        other = self._series("T001", document_type="delivery", model_name="stock.picking")
        self.assertTrue(other.id)

    # -- facturación -------------------------------------------------------------
    def _move(self, series, journal=None):
        return self.env["account.move"].create({
            "move_type": "out_invoice", "partner_id": self.env["res.partner"].create({"name": "Cliente"}).id,
            "journal_id": (journal or self.journal).id, "series_id": series.id,
            "invoice_line_ids": [(0, 0, {"name": "Item", "quantity": 1, "price_unit": 10.0})]})

    def test_posting_assigns_series_number(self):
        series = self._series()
        first, second = self._move(series), self._move(series)
        first.action_post()
        second.action_post()
        self.assertEqual((first.name, second.name), ("F001-00000001", "F001-00000002"))

    def test_posting_keeps_existing_name(self):
        """Un comprobante con nombre ya asignado no consume un correlativo nuevo."""
        series = self._series()
        move = self._move(series)
        move.action_post()
        move.button_draft()
        move.action_post()
        self.assertEqual(move.name, "F001-00000001")
        self.assertEqual(series.next_number, 2)

    def test_onchange_prefers_journal_series_over_generic(self):
        generic = self._series("F001")
        specific = self._series("F002", journal_id=self.journal.id)
        move = self.env["account.move"].new({
            "move_type": "out_invoice", "journal_id": self.journal.id, "company_id": self.company.id})
        move._onchange_journal_series()
        self.assertEqual(move.series_id, specific)
        other_journal = self.env["account.journal"].create({
            "name": "Otro diario", "code": "OTR", "type": "sale", "company_id": self.company.id})
        move.journal_id = other_journal
        move._onchange_journal_series()
        self.assertEqual(move.series_id, generic)

    # -- permisos ----------------------------------------------------------------
    def test_access_rights(self):
        series = self._series()
        user = self.env["res.users"].create({
            "name": "Usuario", "login": "usuario_series", "company_id": self.company.id,
            "company_ids": [(6, 0, self.company.ids)],
            "group_ids": [(6, 0, [self.env.ref("base.group_user").id])]})
        self.assertEqual(series.with_user(user).name, "F001")  # lectura permitida
        with self.assertRaises(AccessError):
            series.with_user(user).write({"name": "X999"})
        with self.assertRaises(AccessError):
            self.Series.with_user(user).create({"name": "X001", "document_type": "invoice"})
