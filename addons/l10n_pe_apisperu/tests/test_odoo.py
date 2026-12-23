from unittest import mock

from odoo import SUPERUSER_ID, api
from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase, tagged

from ..services import client

DNI_OK = {"dni": "12345678", "nombres": "JUAN CARLOS", "apellidoPaterno": "PEREZ",
          "apellidoMaterno": "GOMEZ", "codVerifica": 3}


def fake_response(status=200, json_data=None):
    resp = mock.Mock()
    resp.status_code = status
    resp.json.return_value = json_data
    return resp


@tagged("post_install", "-at_install")
class TestApisPeruOdoo(TransactionCase):
    def setUp(self):
        super().setUp()
        self.company = self.env.company
        self.company.sudo().write({"apisperu_token": "TOKEN-TEST", "apisperu_name_format": "last_first"})

    def _log_count(self):
        """Cuenta el historial con un cursor propio (ver test_log_is_masked)."""
        with self.registry.cursor() as cr:
            return api.Environment(cr, SUPERUSER_ID, {})["apisperu.log"].search_count([])

    def test_lookup_fills_partner_name(self):
        partner = self.env["res.partner"].create({"name": "12345678", "vat": "12345678"})
        with mock.patch.object(client.requests, "get", return_value=fake_response(200, DNI_OK)):
            partner.action_apisperu_lookup()
        self.assertEqual(partner.name, "PEREZ GOMEZ JUAN CARLOS")
        self.assertFalse(partner.is_company)

    def test_name_format_first_last(self):
        self.company.sudo().apisperu_name_format = "first_last"
        partner = self.env["res.partner"].create({"name": "x", "vat": "12345678"})
        with mock.patch.object(client.requests, "get", return_value=fake_response(200, DNI_OK)):
            partner.action_apisperu_lookup()
        self.assertEqual(partner.name, "JUAN CARLOS PEREZ GOMEZ")

    def test_error_becomes_user_error_without_token_leak(self):
        with mock.patch.object(client.requests, "get", return_value=fake_response(401, {"message": "x"})):
            with self.assertRaises(UserError) as ctx:
                self.env["apisperu.service"].lookup_dni("12345678")
        self.assertNotIn("TOKEN-TEST", str(ctx.exception))

    def test_invalid_number_does_not_call_api_nor_log(self):
        before = self._log_count()
        with mock.patch.object(client.requests, "get") as get:
            with self.assertRaises(UserError):
                self.env["apisperu.service"].lookup_dni("123")
        get.assert_not_called()
        self.assertEqual(self._log_count(), before)

    def test_log_is_masked(self):
        with mock.patch.object(client.requests, "get", return_value=fake_response(200, DNI_OK)):
            self.env["apisperu.service"].lookup_dni("12345678")
        # El historial se escribe con un cursor propio (persiste aunque la transacción se revierta);
        # por eso se lee con otro cursor: no depende del modo de prueba ni del snapshot de la transacción.
        with self.registry.cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            log = env["apisperu.log"].search([("company_id", "=", self.company.id)], order="id desc", limit=1)
            self.assertEqual(log.masked_number, "12****78")
            self.assertTrue(log.success)

    def test_bulk_stops_on_first_error(self):
        partners = self.env["res.partner"].create([
            {"name": "11111111", "vat": "11111111"}, {"name": "22222222", "vat": "22222222"}])
        with mock.patch.object(client.requests, "get", return_value=fake_response(429, {})) as get:
            partners.action_apisperu_fill_names()
        self.assertEqual(get.call_count, 1)  # no sigue gastando consultas tras el límite

    def test_bulk_skips_partners_with_real_name(self):
        partner = self.env["res.partner"].create({"name": "MARIA LOPEZ", "vat": "12345678"})
        with mock.patch.object(client.requests, "get") as get:
            partner.action_apisperu_fill_names()
        get.assert_not_called()

    def test_wizard_creates_partner(self):
        wiz = self.env["apisperu.lookup.wizard"].create({"kind": "dni", "number": "12345678"})
        with mock.patch.object(client.requests, "get", return_value=fake_response(200, DNI_OK)):
            wiz.action_lookup()
        self.assertEqual(wiz.state, "done")
        action = wiz.action_create_partner()
        partner = self.env["res.partner"].browse(action["res_id"])
        self.assertEqual(partner.vat, "12345678")
        self.assertEqual(partner.name, "PEREZ GOMEZ JUAN CARLOS")

    def test_token_hidden_from_regular_users(self):
        user = self.env["res.users"].with_context(no_reset_password=True).create(
            {"name": "Usuario", "login": "apisperu_user"})  # por defecto: usuario interno
        company = self.company.with_user(user)
        with self.assertRaises(Exception):
            company.apisperu_token  # noqa: B018 - protegido por grupo base.group_system

    def test_default_vat_type_is_decided_by_length(self):
        """Regresión: con l10n_pe el tipo por defecto («VAT», código 0) no debe impedir detectar DNI/RUC."""
        partner = self.env["res.partner"].new({"name": "x", "vat": "12345678"})
        self.assertEqual(partner._apisperu_doc_info(), ("dni", "12345678"))
        partner.vat = "20100070970"
        self.assertEqual(partner._apisperu_doc_info(), ("ruc", "20100070970"))
        partner.vat = "123456789"
        self.assertEqual(partner._apisperu_doc_info()[0], False)

    def test_foreign_document_type_is_not_queried(self):
        if "l10n_latam.identification.type" not in self.env:
            self.skipTest("l10n_latam_base no instalado: el módulo funciona sin tipos de identificación")
        ident = self.env["l10n_latam.identification.type"].search([("l10n_pe_vat_code", "=", "B")], limit=1)
        if not ident:
            self.skipTest("l10n_pe no instalado")
        partner = self.env["res.partner"].new({"name": "x", "vat": "12345678", "l10n_latam_identification_type_id": ident.id})
        self.assertFalse(partner._apisperu_doc_info()[0])
