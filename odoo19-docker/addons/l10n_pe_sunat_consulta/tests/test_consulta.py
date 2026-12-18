from odoo.tests.common import TransactionCase, tagged

from ..models.account_move import VENDOR_NUM_RE
from ..services import consulta_client


@tagged("post_install", "-at_install")
class TestConsulta(TransactionCase):
    def test_vendor_number_regex(self):
        match = VENDOR_NUM_RE.search("FFI E001-00000045")
        self.assertEqual(match.groups(), ("E001", "00000045"))

    def test_catalogs(self):
        self.assertEqual(consulta_client.ESTADO_RUC["00"], "ACTIVO")
        self.assertEqual(consulta_client.COND_DOMI["00"], "HABIDO")

    def test_wizard_requires_credentials(self):
        company = self.env.company
        company.sunat_api_client_id = False
        with self.assertRaises(consulta_client.ConsultaError):
            consulta_client.get_token(company)


    def test_token_works_for_regular_user_without_exposing_secret(self):
        from unittest import mock

        from odoo.exceptions import AccessError
        company = self.env.company
        company.write({"sunat_api_client_id": "cid", "sunat_api_client_secret": "sec"})
        user = self.env["res.users"].create({
            "name": "Contador", "login": "contador_consulta", "company_id": company.id,
            "company_ids": [(6, 0, company.ids)],
            "group_ids": [(6, 0, [self.env.ref("base.group_user").id])]})
        with self.assertRaises(AccessError):
            company.with_user(user).sunat_api_client_secret
        resp = mock.Mock(status_code=200)
        resp.json.return_value = {"access_token": "T"}
        with mock.patch("odoo.addons.l10n_pe_sunat_beta.services.oauth.requests.post", return_value=resp) as post:
            self.assertEqual(consulta_client.get_token(company.with_user(user)), "T")
        self.assertEqual(post.call_args.kwargs["data"]["client_secret"], "sec")

    def test_token_error_keeps_consulta_error_type(self):
        from unittest import mock
        company = self.env.company
        company.write({"sunat_api_client_id": "cid", "sunat_api_client_secret": "sec"})
        resp = mock.Mock(status_code=401, text="invalid_client")
        with mock.patch("odoo.addons.l10n_pe_sunat_beta.services.oauth.requests.post", return_value=resp), \
                self.assertRaisesRegex(consulta_client.ConsultaError, "401"):
            consulta_client.get_token(company)
