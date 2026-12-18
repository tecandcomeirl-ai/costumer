"""Utilidades UBL compartidas por los generadores de XML SUNAT.

Las usan ``ubl_builder`` (facturas, boletas, notas), ``summary_builder`` (resumen diario y bajas)
y ``gre_builder`` (guía de remisión). Sin dependencias de Odoo: se pueden probar de forma aislada.
"""
from lxml import etree

NS_BASE = {
    "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
    "cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
    "ext": "urn:oasis:names:specification:ubl:schema:xsd:CommonExtensionComponents-2",
    "ds": "http://www.w3.org/2000/09/xmldsig#",
}
# Componentes agregados propios de SUNAT (resumen diario y comunicación de baja).
NS_SAC = "urn:sunat:names:specification:ubl:peru:schema:xsd:SunatAggregateComponents-1"
_NS_ALL = {**NS_BASE, "sac": NS_SAC}


def qname(prefix, tag):
    """Nombre calificado ``{namespace}tag`` para un prefijo UBL (cac, cbc, ext, ds) o ``sac``."""
    return "{%s}%s" % (_NS_ALL[prefix], tag)


def sub(parent, prefix, tag, text=None, **attrs):
    """Crea un subelemento con prefijo UBL; ``text`` se convierte a ``str`` si no es ``None``."""
    el = etree.SubElement(parent, qname(prefix, tag), **attrs)
    if text is not None:
        el.text = str(text)
    return el


def fmt_amount(value):
    """Monto con 2 decimales (``None`` cuenta como 0)."""
    return "%.2f" % (value or 0.0)


def add_signature_reference(root, company):
    """Agrega ``cac:Signature`` (referencia a la firma digital que SUNAT exige en todo comprobante)."""
    sig = sub(root, "cac", "Signature")
    sub(sig, "cbc", "ID", "SignSUNAT")
    signatory = sub(sig, "cac", "SignatoryParty")
    sub(sub(signatory, "cac", "PartyIdentification"), "cbc", "ID", company.vat)
    sub(sub(signatory, "cac", "PartyName"), "cbc", "Name", company.name)
    att = sub(sig, "cac", "DigitalSignatureAttachment")
    sub(sub(att, "cac", "ExternalReference"), "cbc", "URI", "#SignSUNAT")
    return sig
