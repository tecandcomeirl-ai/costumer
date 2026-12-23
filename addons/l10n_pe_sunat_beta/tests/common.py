"""Fixture común para las pruebas de los módulos SUNAT: compañía, impuestos IGV, clientes y comprobantes."""
import datetime
from datetime import date, timedelta

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID

from odoo.tests.common import TransactionCase

from ..services import soap_client

DAY = date(2026, 10, 5)


def make_test_pfx(password="clave1234"):
    """(pfx, certificado PEM) autofirmado de prueba, válido por 30 días."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "PRUEBA SAC")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=30)).sign(key, hashes.SHA256()))
    pfx = pkcs12.serialize_key_and_certificates(
        b"t", key, cert, None, serialization.BestAvailableEncryption(password.encode()))
    return pfx, cert.public_bytes(serialization.Encoding.PEM)


def make_cdr_zip(code="0", desc="La Factura numero F001-1, ha sido aceptada"):
    """ZIP con un CDR (ApplicationResponse) de SUNAT con el código y la descripción indicados."""
    xml = (
        '<ApplicationResponse xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2" '
        'xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">'
        "<cac:DocumentResponse><cac:Response><cbc:ResponseCode>%s</cbc:ResponseCode>"
        "<cbc:Description>%s</cbc:Description></cac:Response></cac:DocumentResponse></ApplicationResponse>"
        % (code, desc))
    return soap_client.make_zip("R-F001-1.xml", xml.encode())


class SunatTestCommon(TransactionCase):
    """Compañía con RUC, IGV 18 % de venta y de compra, clientes con RUC/DNI y ayudantes para crear comprobantes.

    Los diarios de prueba usan la numeración genérica de Odoo; ``_move`` sobrescribe el nombre con la
    serie-correlativo SUNAT (p. ej. ``F001-00000001``) porque de ahí se deducen serie y número.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.company = env.company
        cls.company.write({"vat": "20000000001", "name": "EMPRESA DE PRUEBA SAC"})
        tax_vals = {"amount": 18.0, "amount_type": "percent", "company_id": cls.company.id,
                    "sunat_tax_code": "1000", "sunat_afectacion": "10"}
        cls.tax = env["account.tax"].create(dict(tax_vals, name="IGV 18% (prueba)", type_tax_use="sale"))
        cls.purchase_tax = env["account.tax"].create(dict(tax_vals, name="IGV 18% compras (prueba)",
                                                          type_tax_use="purchase"))
        peru = env.ref("base.pe")
        id_type = env["l10n_latam.identification.type"]
        cls.ruc = env["res.partner"].create({
            "name": "CLIENTE RUC SAC", "vat": "20131312955", "country_id": peru.id, "street": "AV. X 1",
            "l10n_latam_identification_type_id": id_type.search([("l10n_pe_vat_code", "=", "6")], limit=1).id})
        cls.dni = env["res.partner"].create({
            "name": "JUAN PEREZ", "vat": "12345678", "country_id": peru.id, "street": "JR. Y 2",
            "l10n_latam_identification_type_id": id_type.search([("l10n_pe_vat_code", "=", "1")], limit=1).id})
        cls.anonymous = env["res.partner"].create({"name": "CLIENTE VARIOS", "country_id": peru.id})

    def _move(self, move_type, partner, name=None, doc_type=None, day=DAY, items=((2, 100.0), (1, 50.5)),
              tax=None, currency=None, due_days=30, discount=0.0, **extra):
        """Crea y publica un comprobante. ``items``: (cantidad, precio[, impuesto]). ``name``: serie-correlativo SUNAT.
        ``discount``: % de descuento en todas las líneas.

        El vencimiento se fija explícitamente (``day + due_days``): si no, Odoo usa la fecha de hoy y el XML
        generado cambiaría cada día.
        """
        is_sale = move_type.startswith("out_")
        if tax is None:
            tax = self.tax if is_sale else self.purchase_tax
        vals = {
            "move_type": move_type, "partner_id": partner.id, "invoice_date": day,
            "invoice_date_due": day + timedelta(days=due_days),
            "invoice_line_ids": [(0, 0, {"name": "Ítem %s" % i, "quantity": item[0], "price_unit": item[1],
                                         "discount": discount,
                                         "tax_ids": [(6, 0, (item[2] if len(item) > 2 else tax).ids)]
                                         if (item[2] if len(item) > 2 else tax) else []})
                                 for i, item in enumerate(items, 1)]}
        if currency:
            vals["currency_id"] = currency.id
        vals.update(extra)
        move = self.env["account.move"].create(vals)
        move.action_post()
        if doc_type:
            move.sunat_doc_type = doc_type
        if name:
            self.env.cr.execute("UPDATE account_move SET name=%s WHERE id=%s", (name, move.id))
            move.invalidate_recordset()
        return move

    def _invoice(self, partner, name, doc_type, **kw):
        return self._move("out_invoice", partner, name, doc_type, **kw)
