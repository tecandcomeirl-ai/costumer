import base64
import hashlib
from unittest import mock

import requests

from odoo.tests.common import TransactionCase, tagged

from ..services import gre_client

OAUTH_POST = "odoo.addons.l10n_pe_sunat_beta.services.oauth.requests.post"
REQUEST = "odoo.addons.l10n_pe_sunat_gre.services.gre_client.requests.request"


def _resp(status=200, payload=None, text=""):
    resp = mock.Mock(status_code=status, text=text)
    if payload is None:
        resp.json.side_effect = ValueError("no json")
    else:
        resp.json.return_value = payload
    return resp


@tagged("post_install", "-at_install")
class TestGreClient(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.write({
            "vat": "20000000001", "sunat_sol_user": "MODDATOS", "sunat_sol_password": "pwd",
            "sunat_gre_client_id": "cid", "sunat_gre_client_secret": "sec"})
        cls.token_ok = _resp(200, {"access_token": "TKN"})

    def test_token_requires_configuration(self):
        self.company.sunat_gre_client_secret = False
        with self.assertRaises(gre_client.GreError) as ctx:
            gre_client.get_token(self.company)
        self.assertEqual(ctx.exception.code, "CFG")

    def test_token_network_error(self):
        with mock.patch(OAUTH_POST, side_effect=requests.ConnectionError("sin red")), \
                self.assertRaises(gre_client.GreError) as ctx:
            gre_client.get_token(self.company)
        self.assertEqual(ctx.exception.code, "RED")

    def test_send_gre_builds_payload_and_returns_ticket(self):
        zip_bytes = b"contenido-zip"
        with mock.patch(OAUTH_POST, return_value=self.token_ok), \
                mock.patch(REQUEST, return_value=_resp(200, {"numTicket": "T-1"})) as req:
            ticket = gre_client.send_gre(self.company, "20000000001-09-T001-00000001", zip_bytes)
        self.assertEqual(ticket, "T-1")
        args, kwargs = req.call_args
        self.assertEqual(args[0], "POST")
        self.assertTrue(args[1].endswith("20000000001-09-T001-00000001"))
        self.assertEqual(kwargs["headers"], {"Authorization": "Bearer TKN"})
        archivo = kwargs["json"]["archivo"]
        self.assertEqual(archivo["nomArchivo"], "20000000001-09-T001-00000001.zip")
        self.assertEqual(base64.b64decode(archivo["arcGreZip"]), zip_bytes)
        self.assertEqual(archivo["hashZip"], hashlib.sha256(zip_bytes).hexdigest())

    def test_send_gre_without_ticket(self):
        with mock.patch(OAUTH_POST, return_value=self.token_ok), \
                mock.patch(REQUEST, return_value=_resp(200, {})), self.assertRaises(gre_client.GreError) as ctx:
            gre_client.send_gre(self.company, "x", b"z")
        self.assertEqual(ctx.exception.code, "SIN_TICKET")

    def test_send_gre_api_error_formats(self):
        cases = [
            (_resp(400, {"errors": [{"codError": "1033", "desError": "Zip inválido"}]}), "1033", "Zip inválido"),
            (_resp(401, {"cod": "401", "msg": "Unauthorized"}), "401", "Unauthorized"),
            (_resp(500, None, text="<html>Error"), 500, "<html>Error"),
        ]
        for resp, code, message in cases:
            with mock.patch(OAUTH_POST, return_value=self.token_ok), mock.patch(REQUEST, return_value=resp), \
                    self.assertRaises(gre_client.GreError) as ctx:
                gre_client.send_gre(self.company, "x", b"z")
            self.assertEqual((ctx.exception.code, ctx.exception.message), (code, message))

    def test_send_gre_network_error(self):
        with mock.patch(OAUTH_POST, return_value=self.token_ok), \
                mock.patch(REQUEST, side_effect=requests.Timeout("lento")), \
                self.assertRaises(gre_client.GreError) as ctx:
            gre_client.send_gre(self.company, "x", b"z")
        self.assertEqual(ctx.exception.code, "RED")

    def test_get_status_accepted_in_process_and_error(self):
        cdr = b"cdr-zip"
        accepted = {"codRespuesta": "0", "arcCdr": base64.b64encode(cdr).decode()}
        in_process = {"codRespuesta": "98"}
        failed = {"codRespuesta": "99", "error": {"numError": "2018", "desError": "Documento inválido"}}
        expected = [(accepted, ("0", cdr, None)), (in_process, ("98", None, None)),
                    (failed, ("99", None, "2018 - Documento inválido"))]
        for payload, result in expected:
            with mock.patch(OAUTH_POST, return_value=self.token_ok), \
                    mock.patch(REQUEST, return_value=_resp(200, payload)) as req:
                self.assertEqual(gre_client.get_status(self.company, "T-1"), result)
            self.assertTrue(req.call_args.args[1].endswith("envios/T-1"))

    def test_token_rejects_test_credentials_in_production(self):
        self.company.write({"sunat_gre_env": "prod", "sunat_sol_user": "MODDATOS", "sunat_sol_password": "moddatos"})
        with mock.patch(OAUTH_POST) as post, self.assertRaises(gre_client.GreError) as ctx:
            gre_client.get_token(self.company)
        self.assertEqual(ctx.exception.code, "CFG")
        post.assert_not_called()  # ni siquiera se intenta autenticar con credenciales de pruebas
