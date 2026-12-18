import base64
from unittest import mock

from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase, tagged

from ..services import oauth

SECRET_FIELDS = ("sunat_sol_password", "sunat_cert", "sunat_cert_password")
POST = "odoo.addons.l10n_pe_sunat_beta.services.oauth.requests.post"


def _response(status=200, payload=None, text=""):
    resp = mock.Mock(status_code=status, text=text)
    resp.json.return_value = payload or {}
    return resp


@tagged("post_install", "-at_install")
class TestSecretsSecurity(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.write({
            "vat": "20000000001", "sunat_sol_user": "MODDATOS", "sunat_sol_password": "clave-sol",
            "sunat_cert": base64.b64encode(b"pfx"), "sunat_cert_password": "clave-cert"})
        cls.user = cls.env["res.users"].create({
            "name": "Contador", "login": "contador_sunat", "company_id": cls.company.id,
            "company_ids": [(6, 0, cls.company.ids)],
            "group_ids": [(6, 0, [cls.env.ref("base.group_user").id,
                                  cls.env.ref("account.group_account_invoice").id])]})

    def test_secret_fields_are_admin_only(self):
        for name in SECRET_FIELDS:
            self.assertEqual(self.env["res.company"]._fields[name].groups, "base.group_system", name)

    def test_regular_user_cannot_read_secrets(self):
        company = self.company.with_user(self.user)
        for name in SECRET_FIELDS:
            with self.assertRaises(AccessError, msg=name):
                company.mapped(name)
        with self.assertRaises(AccessError):
            company.read(["sunat_sol_password"])

    def test_regular_user_still_gets_credentials_for_sending(self):
        """El envío a SUNAT lo hacen usuarios sin permisos de administrador: usa sudo() internamente."""
        doc = self.env["sunat.document"].new({"company_id": self.company.id}).with_user(self.user)
        user, password = doc._credentials()
        self.assertEqual((user, password), ("20000000001MODDATOS", "clave-sol"))


@tagged("post_install", "-at_install")
class TestOauth(TransactionCase):
    def test_returns_access_token(self):
        with mock.patch(POST, return_value=_response(200, {"access_token": "TKN"})) as post:
            token = oauth.fetch_access_token("https://x/token", {"a": 1}, on_error=mock.Mock())
        self.assertEqual(token, "TKN")
        post.assert_called_once_with("https://x/token", data={"a": 1}, timeout=oauth.DEFAULT_TIMEOUT)

    def test_error_is_delegated_to_caller(self):
        class MyError(Exception):
            pass

        def on_error(resp):
            raise MyError(resp.status_code)

        with mock.patch(POST, return_value=_response(401, text="no")), self.assertRaises(MyError):
            oauth.fetch_access_token("https://x/token", {}, on_error)

    def test_on_error_that_does_not_raise_is_a_bug(self):
        with mock.patch(POST, return_value=_response(500)), self.assertRaises(RuntimeError):
            oauth.fetch_access_token("https://x/token", {}, on_error=lambda resp: None)


@tagged("post_install", "-at_install")
class TestSolCredentials(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.write({"vat": "20000000001", "sunat_sol_user": "MODDATOS", "sunat_sol_password": "moddatos",
                           "sunat_env": "beta"})

    def test_beta_accepts_test_credentials(self):
        self.assertEqual(self.company._sunat_sol_credentials(), ("20000000001MODDATOS", "moddatos"))

    def test_production_rejects_test_credentials(self):
        self.company.sunat_env = "prod"
        with self.assertRaisesRegex(UserError, "PRODUCCI"):
            self.company._sunat_sol_credentials()
        # Con usuario real pero la clave de pruebas, también se rechaza.
        self.company.sunat_sol_user = "USUARIO1"
        with self.assertRaisesRegex(UserError, "PRODUCCI"):
            self.company._sunat_sol_credentials()

    def test_production_accepts_real_credentials(self):
        self.company.write({"sunat_env": "prod", "sunat_sol_user": "USUARIO1", "sunat_sol_password": "Real#2026"})
        self.assertEqual(self.company._sunat_sol_credentials(), ("20000000001USUARIO1", "Real#2026"))

    def test_explicit_prod_flag_overrides_company_environment(self):
        """La GRE tiene su propio ambiente: se valida según el ambiente del envío, no el de la factura."""
        with self.assertRaises(UserError):
            self.company._sunat_sol_credentials(prod=True)
        self.company.sunat_env = "prod"
        self.company.write({"sunat_sol_user": "USUARIO1", "sunat_sol_password": "Real#2026"})
        self.assertTrue(self.company._sunat_sol_credentials(prod=False))

    def test_missing_credentials(self):
        self.company.sunat_sol_password = False
        with self.assertRaisesRegex(UserError, "SOL"):
            self.company._sunat_sol_credentials()
