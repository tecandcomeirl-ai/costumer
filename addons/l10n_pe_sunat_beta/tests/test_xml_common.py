from types import SimpleNamespace

from lxml import etree

from odoo.tests.common import TransactionCase, tagged

from ..services import xml_common as xc


@tagged("post_install", "-at_install")
class TestXmlCommon(TransactionCase):
    def test_qname_known_prefixes(self):
        self.assertTrue(xc.qname("cbc", "ID").endswith("CommonBasicComponents-2}ID"))
        self.assertTrue(xc.qname("cac", "Party").startswith("{urn:oasis:names:specification:ubl"))
        self.assertTrue(xc.qname("sac", "TotalAmount").startswith("{urn:sunat:"))

    def test_qname_unknown_prefix_fails(self):
        with self.assertRaises(KeyError):
            xc.qname("zzz", "ID")

    def test_sub_text_and_attributes(self):
        root = etree.Element("root")
        el = xc.sub(root, "cbc", "ID", 12, schemeID="6")
        self.assertEqual(el.text, "12")
        self.assertEqual(el.get("schemeID"), "6")
        self.assertIsNone(xc.sub(root, "cbc", "Note").text)
        self.assertEqual(xc.sub(root, "cbc", "Note", 0).text, "0")  # 0 es un valor válido, no «vacío»

    def test_fmt_amount(self):
        self.assertEqual(xc.fmt_amount(None), "0.00")
        self.assertEqual(xc.fmt_amount(False), "0.00")
        self.assertEqual(xc.fmt_amount(10.005 + 0.1), "10.11")
        self.assertEqual(xc.fmt_amount(5), "5.00")

    def test_signature_reference(self):
        root = etree.Element("root")
        xc.add_signature_reference(root, SimpleNamespace(vat="20000000001", name="ACME SAC"))
        text = etree.tostring(root, encoding="unicode")
        self.assertIn("SignSUNAT", text)
        self.assertIn("20000000001", text)
        self.assertIn("ACME SAC", text)
        self.assertEqual(len(root.findall(xc.qname("cac", "Signature"))), 1)
