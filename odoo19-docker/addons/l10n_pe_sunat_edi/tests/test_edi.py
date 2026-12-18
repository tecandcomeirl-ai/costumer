from datetime import date

from psycopg2 import IntegrityError

from odoo.tests.common import TransactionCase, tagged
from odoo.tools import mute_logger


@tagged("post_install", "-at_install")
class TestEdi(TransactionCase):
    def test_summary_naming_and_sequence(self):
        company = self.env.company
        vals = {"kind": "RC", "company_id": company.id, "reference_date": date(2026, 10, 5),
                "issue_date": date(2026, 10, 5)}
        first = self.env["sunat.summary"].create(vals)
        second = self.env["sunat.summary"].create(vals)
        self.assertEqual(first.name, "RC-20261005-1")
        self.assertEqual(second.name, "RC-20261005-2")

    def test_company_defaults(self):
        company = self.env.company
        self.assertEqual(company.sunat_auto_send, "off")
        self.assertEqual(company.sunat_boleta_mode, "individual")
        self.assertEqual(company.sunat_max_attempts, 5)


@tagged("post_install", "-at_install")
class TestSummarySequence(TransactionCase):
    """El identificador RC-AAAAMMDD-n / RA-AAAAMMDD-n debe ser único por compañía, tipo y día."""

    def _create(self, kind="RC", day=date(2026, 10, 5), **extra):
        vals = {"kind": kind, "company_id": self.env.company.id, "issue_date": day, "reference_date": day}
        vals.update(extra)
        return self.env["sunat.summary"].create(vals)

    def test_sequence_increments_per_kind_and_day(self):
        first, second = self._create(), self._create()
        other_kind, other_day = self._create("RA"), self._create(day=date(2026, 10, 6))
        self.assertEqual((first.seq, second.seq, other_kind.seq, other_day.seq), (1, 2, 1, 1))
        self.assertEqual((first.name, second.name), ("RC-20261005-1", "RC-20261005-2"))

    def test_sequence_never_repeats_after_deleting_a_summary(self):
        first, second = self._create(), self._create()
        first.unlink()
        third = self._create()
        self.assertNotEqual(third.name, second.name)
        self.assertEqual(third.seq, 3)

    def test_batch_create_assigns_distinct_sequences(self):
        day = date(2026, 10, 5)
        vals = {"kind": "RC", "company_id": self.env.company.id, "issue_date": day, "reference_date": day}
        records = self.env["sunat.summary"].create([dict(vals), dict(vals), dict(vals)])
        self.assertEqual(records.mapped("seq"), [1, 2, 3])

    def test_duplicate_sequence_is_rejected_by_database(self):
        first = self._create()
        with self.assertRaises(IntegrityError), mute_logger("odoo.sql_db"):
            self._create(seq=first.seq)
