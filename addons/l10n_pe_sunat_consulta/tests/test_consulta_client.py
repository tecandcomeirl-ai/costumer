import base64
from datetime import date
from unittest import mock

import requests

from odoo.tests.common import TransactionCase, tagged

from ..services import consulta_client

# Token y API usan el mismo ``requests.post``: una sola simulación con respuestas encadenadas (token, API).
OAUTH_POST = "odoo.addons.l10n_pe_sunat_beta.services.oauth.requests.post"
POST = OAUTH_POST
SOAP_POST = "odoo.addons.l10n_pe_sunat_beta.services.soap_client.requests.post"


def _resp(status=200, payload=None, text=""):
    resp = mock.Mock(status_code=status, text=text or str(payload))
    if payload is None:
        resp.json.side_effect = ValueError("no json")
    else:
        resp.json.return_value = payload
    return resp


@tagged("post_install", "-at_install")
class TestConsultaClient(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.write({"vat": "20000000001", "sunat_api_client_id": "cid", "sunat_api_client_secret": "sec"})
        cls.token_ok = _resp(200, {"access_token": "TKN"})

    def _validate(self, **overrides):
        args = dict(ruc_emisor="20000000001", doc_code="01", series="F001", number="00000012",
                    issue_date=date(2026, 10, 5), amount=118.0)
        args.update(overrides)
        return consulta_client.validar_comprobante(
            self.company, args["ruc_emisor"], args["doc_code"], args["series"], args["number"],
            args["issue_date"], args["amount"])

    def test_token_requires_configuration(self):
        self.company.sunat_api_client_id = False
        with self.assertRaises(consulta_client.ConsultaError):
            consulta_client.get_token(self.company)

    def test_token_network_error(self):
        with mock.patch(OAUTH_POST, side_effect=requests.ConnectionError("sin red")), \
                self.assertRaisesRegex(consulta_client.ConsultaError, "conectar"):
            consulta_client.get_token(self.company)

    def test_validate_builds_payload_and_parses_result(self):
        body = {"success": True, "data": {
            "estadoCp": 1, "estadoRuc": "00", "condDomiRuc": "00", "observaciones": ["Obs 1", "Obs 2"]}}
        with mock.patch(POST, side_effect=[self.token_ok, _resp(200, body)]) as post:
            result = self._validate()
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload, {"numRuc": "20000000001", "codComp": "01", "numeroSerie": "F001", "numero": "12",
                                   "fechaEmision": "05/10/2026", "monto": "118.00"})
        self.assertEqual(post.call_args.kwargs["headers"], {"Authorization": "Bearer TKN"})
        self.assertEqual((result["estado_cp"], result["estado_ruc"], result["cond_domi"]), ("1", "00", "00"))
        self.assertEqual(result["observaciones"], "Obs 1; Obs 2")

    def test_validate_error_paths(self):
        cases = [
            (_resp(403, None, text="Forbidden"), "403"),
            (_resp(200, {"success": False, "message": "RUC inválido"}), "RUC inválido"),
            (_resp(200, {"success": True}), "inesperada"),
            (_resp(200, None), "no es JSON"),
        ]
        for resp, expected in cases:
            with mock.patch(POST, side_effect=[self.token_ok, resp]), \
                    self.assertRaisesRegex(consulta_client.ConsultaError, expected):
                self._validate()

    def test_validate_network_error(self):
        with mock.patch(POST, side_effect=[self.token_ok, requests.Timeout("lento")]), \
                self.assertRaisesRegex(consulta_client.ConsultaError, "conectar"):
            self._validate()

    def test_get_status_cdr(self):
        cdr = b"cdr"
        soap = ('<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"><soap:Body><r><status>'
                "<statusCode>0004</statusCode><statusMessage>El comprobante existe</statusMessage>"
                "<content>%s</content></status></r></soap:Body></soap:Envelope>" % base64.b64encode(cdr).decode())
        with mock.patch(SOAP_POST, return_value=mock.Mock(status_code=200, content=soap.encode())) as post:
            result = consulta_client.get_status_cdr(self.company, "U", "P", "20000000001", "01", "F001", "00000012")
        self.assertEqual(result, ("0004", "El comprobante existe", cdr))
        self.assertIn(b"<numeroComprobante>12</numeroComprobante>", post.call_args.kwargs["data"])
