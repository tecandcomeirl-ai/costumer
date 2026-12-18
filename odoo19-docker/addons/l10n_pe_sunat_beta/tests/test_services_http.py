import base64
import datetime
import io
import zipfile
from unittest import mock

import requests
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID
from lxml import etree
from signxml import XMLVerifier

from odoo.tests.common import TransactionCase, tagged

from ..services import signer, soap_client

POST = "odoo.addons.l10n_pe_sunat_beta.services.soap_client.requests.post"
NS_EXT = "urn:oasis:names:specification:ubl:schema:xsd:CommonExtensionComponents-2"
NS_DS = "http://www.w3.org/2000/09/xmldsig#"
INVOICE = (
    '<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2" '
    'xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2" '
    'xmlns:ext="%s"><ext:UBLExtensions><ext:UBLExtension><ext:ExtensionContent/></ext:UBLExtension>'
    "</ext:UBLExtensions><cbc:ID>F001-00000001</cbc:ID></Invoice>" % NS_EXT).encode()
SOAP = ('<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"><soap:Body>%s</soap:Body>'
        "</soap:Envelope>")


def _make_pfx(password="clave1234"):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "PRUEBA SAC")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=30)).sign(key, hashes.SHA256()))
    pfx = pkcs12.serialize_key_and_certificates(
        b"t", key, cert, None, serialization.BestAvailableEncryption(password.encode()))
    return pfx, cert.public_bytes(serialization.Encoding.PEM)


def _resp(body, status=200):
    return mock.Mock(status_code=status, content=body if isinstance(body, bytes) else body.encode())


def _cdr_zip(code="0", desc="La Factura numero F001-1, ha sido aceptada"):
    xml = (
        '<ApplicationResponse xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2" '
        'xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">'
        "<cac:DocumentResponse><cac:Response><cbc:ResponseCode>%s</cbc:ResponseCode>"
        "<cbc:Description>%s</cbc:Description></cac:Response></cac:DocumentResponse></ApplicationResponse>"
        % (code, desc))
    return soap_client.make_zip("R-F001-1.xml", xml.encode())


@tagged("post_install", "-at_install")
class TestSigner(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.pfx, cls.cert_pem = _make_pfx()

    def test_signature_is_valid_and_placed_in_extension(self):
        signed = signer.sign_xml(INVOICE, self.pfx, "clave1234")
        root = etree.fromstring(signed)
        sig = root.find(".//{%s}ExtensionContent/{%s}Signature" % (NS_EXT, NS_DS))
        self.assertIsNotNone(sig)
        self.assertEqual(sig.get("Id"), "SignSUNAT")
        # SUNAT exige firmar el documento completo: <Reference URI="">.
        self.assertEqual(sig.find(".//{%s}Reference" % NS_DS).get("URI"), "")
        self.assertEqual(sig.find(".//{%s}SignatureMethod" % NS_DS).get("Algorithm"),
                         "http://www.w3.org/2001/04/xmldsig-more#rsa-sha256")
        XMLVerifier().verify(root, x509_cert=self.cert_pem, expect_references=1)

    def test_tampered_document_fails_verification(self):
        root = etree.fromstring(signer.sign_xml(INVOICE, self.pfx, "clave1234"))
        root.find(".//{*}ID").text = "F001-99999999"
        with self.assertRaises(Exception):  # noqa: B017  (signxml lanza InvalidDigest/InvalidSignature)
            XMLVerifier().verify(root, x509_cert=self.cert_pem, expect_references=1)

    def test_wrong_password_fails(self):
        with self.assertRaises(ValueError):
            signer.sign_xml(INVOICE, self.pfx, "incorrecta")

    def test_missing_extension_content_is_explicit(self):
        with self.assertRaisesRegex(ValueError, "ExtensionContent"):
            signer.sign_xml(b"<Invoice><ID>1</ID></Invoice>", self.pfx, "clave1234")


@tagged("post_install", "-at_install")
class TestSoapClient(TransactionCase):
    def test_make_zip_roundtrip(self):
        data = soap_client.make_zip("a.xml", b"<a/>")
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            self.assertEqual(z.namelist(), ["a.xml"])
            self.assertEqual(z.read("a.xml"), b"<a/>")

    def test_credentials_are_escaped_in_envelope(self):
        ok = _resp(SOAP % "<x/>")
        with mock.patch(POST, return_value=ok) as post:
            soap_client.post("https://s", "U<&>", "p&w", "<ser:x/>")
        sent = post.call_args.kwargs["data"].decode()
        self.assertIn("U&lt;&amp;&gt;", sent)
        self.assertNotIn("U<&>", sent)

    def test_send_bill_returns_cdr(self):
        cdr = _cdr_zip()
        body = SOAP % "<r><applicationResponse>%s</applicationResponse></r>" % base64.b64encode(cdr).decode()
        with mock.patch(POST, return_value=_resp(body)):
            result = soap_client.send_bill("https://s", "u", "p", "a.zip", b"zip")
        self.assertEqual(soap_client.parse_cdr(result), ("0", "La Factura numero F001-1, ha sido aceptada"))

    def test_send_bill_without_cdr(self):
        with mock.patch(POST, return_value=_resp(SOAP % "<r/>")), self.assertRaises(soap_client.SunatError) as ctx:
            soap_client.send_bill("https://s", "u", "p", "a.zip", b"zip")
        self.assertEqual(ctx.exception.code, "SIN_CDR")

    def test_soap_fault_becomes_sunat_error(self):
        fault = SOAP % "<soap:Fault><faultcode>soap-env:Client.0111</faultcode><faultstring>Sin perfil</faultstring></soap:Fault>"
        with mock.patch(POST, return_value=_resp(fault, 500)), self.assertRaises(soap_client.SunatError) as ctx:
            soap_client.send_bill("https://s", "u", "p", "a.zip", b"zip")
        self.assertEqual((ctx.exception.code, ctx.exception.message), ("0111", "Sin perfil"))

    def test_network_error_becomes_sunat_error(self):
        with mock.patch(POST, side_effect=requests.ConnectTimeout("timeout")), \
                self.assertRaises(soap_client.SunatError) as ctx:
            soap_client.send_summary("https://s", "u", "p", "a.zip", b"zip")
        self.assertEqual(ctx.exception.code, "RED")

    def test_non_xml_response_becomes_sunat_error(self):
        with mock.patch(POST, return_value=_resp("<html>502 Bad Gateway", 502)), \
                self.assertRaises(soap_client.SunatError) as ctx:
            soap_client.get_status("https://s", "u", "p", "123")
        self.assertEqual(ctx.exception.code, "RESPUESTA_INVALIDA")
        self.assertIn("502", ctx.exception.message)

    def test_send_summary_ticket(self):
        with mock.patch(POST, return_value=_resp(SOAP % "<r><ticket>20260001</ticket></r>")):
            self.assertEqual(soap_client.send_summary("https://s", "u", "p", "a.zip", b"z"), "20260001")
        with mock.patch(POST, return_value=_resp(SOAP % "<r/>")), self.assertRaises(soap_client.SunatError):
            soap_client.send_summary("https://s", "u", "p", "a.zip", b"z")

    def test_get_status_with_and_without_content(self):
        cdr = _cdr_zip()
        body = SOAP % "<r><status><statusCode>0</statusCode><content>%s</content></status></r>" % (
            base64.b64encode(cdr).decode())
        with mock.patch(POST, return_value=_resp(body)):
            code, content = soap_client.get_status("https://s", "u", "p", "1")
        self.assertEqual((code, content), ("0", cdr))
        with mock.patch(POST, return_value=_resp(SOAP % "<r><status><statusCode>98</statusCode></status></r>")):
            self.assertEqual(soap_client.get_status("https://s", "u", "p", "1"), ("98", None))

    def test_parse_cdr_rejection_and_invalid_zip(self):
        self.assertEqual(soap_client.parse_cdr(_cdr_zip("2335", "Rechazado"))[0], "2335")
        with self.assertRaises(soap_client.SunatError):
            soap_client.parse_cdr(soap_client.make_zip("nota.txt", b"sin xml"))
