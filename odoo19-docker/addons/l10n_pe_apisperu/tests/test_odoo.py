from unittest import mock

from odoo import SUPERUSER_ID, api
from odoo.tools import mute_logger
from odoo.exceptions import AccessError, UserError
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
        self._cache_wipe()
        self.addCleanup(self._cache_wipe)

    # La caché y el historial se escriben con un cursor propio (persisten aunque la transacción se revierta),
    # así que en las pruebas se leen y se limpian también con un cursor propio.
    def _own_env(self, cr):
        return api.Environment(cr, SUPERUSER_ID, {})

    def _cache_wipe(self):
        with self.registry.cursor() as cr:
            self._own_env(cr)["apisperu.cache"].search([]).unlink()

    def _cache_rows(self):
        with self.registry.cursor() as cr:
            return [(r.key, r.kind) for r in self._own_env(cr)["apisperu.cache"].search([])]

    def _queries_month(self):
        with self.registry.cursor() as cr:
            return self._own_env(cr)["res.company"].browse(self.company.id).apisperu_queries_month

    def _log_count_where(self, domain):
        with self.registry.cursor() as cr:
            return self._own_env(cr)["apisperu.log"].search_count(domain)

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
                self.env["apisperu.service"]._lookup("dni", "12345678")
        self.assertNotIn("TOKEN-TEST", str(ctx.exception))

    def test_invalid_number_does_not_call_api_nor_log(self):
        before = self._log_count()
        with mock.patch.object(client.requests, "get") as get:
            with self.assertRaises(UserError):
                self.env["apisperu.service"]._lookup("dni", "123")
        get.assert_not_called()
        self.assertEqual(self._log_count(), before)

    def test_log_is_masked(self):
        with mock.patch.object(client.requests, "get", return_value=fake_response(200, DNI_OK)):
            self.env["apisperu.service"]._lookup("dni", "12345678")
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
        ident = self.env["l10n_latam.identification.type"].search([("l10n_pe_vat_code", "=", "B")], limit=1)
        if not ident:
            self.skipTest("l10n_pe no instalado")
        partner = self.env["res.partner"].new({"name": "x", "vat": "12345678", "l10n_latam_identification_type_id": ident.id})
        self.assertFalse(partner._apisperu_doc_info()[0])

    # ------------------------------------------------------------ seguridad
    def _make_user(self, login, with_group):
        user = self.env["res.users"].with_context(no_reset_password=True).create({"name": login, "login": login})
        if with_group:
            group = self.env.ref("%s.group_apisperu_user" % self.env["apisperu.service"]._module)
            group.write({"user_ids": [(4, user.id)]})
        return user

    def test_service_has_no_public_methods(self):
        service = self.env["apisperu.service"]
        self.assertFalse(hasattr(service, "lookup_dni"))  # los públicos se podían llamar por RPC
        self.assertFalse(hasattr(service, "lookup_ruc"))

    def test_user_without_group_cannot_lookup(self):
        user = self._make_user("apisperu_nogroup", with_group=False)
        with mock.patch.object(client.requests, "get") as get:
            with self.assertRaises(AccessError):
                self.env["apisperu.service"].with_user(user)._lookup("dni", "12345678")
        get.assert_not_called()

    @mute_logger("odoo.sql_db")  # el usuario recién creado aún no existe para el cursor del historial (esperado)
    def test_user_with_group_can_lookup(self):
        user = self._make_user("apisperu_group", with_group=True)
        with mock.patch.object(client.requests, "get", return_value=fake_response(200, DNI_OK)):
            data = self.env["apisperu.service"].with_user(user)._lookup("dni", "12345678")
        self.assertEqual(data["document"], "12345678")

    # ------------------------------------------------------------ caché
    def test_cache_avoids_second_api_call_and_quota(self):
        service = self.env["apisperu.service"]
        before = self._queries_month()
        before_cached = self._log_count_where([("cached", "=", True), ("company_id", "=", self.company.id)])
        with mock.patch.object(client.requests, "get", return_value=fake_response(200, DNI_OK)) as get:
            first = service._lookup("dni", "12345678")
            second = service._lookup("dni", "12345678")
        self.assertEqual(get.call_count, 1)
        self.assertEqual(first, second)
        self.assertEqual(self._queries_month() - before, 1)  # la segunda salió de la caché
        self.assertEqual(self._log_count_where([("cached", "=", True), ("company_id", "=", self.company.id)]) - before_cached, 1)

    def test_cache_disabled(self):
        self.company.sudo().apisperu_cache_hours = 0
        service = self.env["apisperu.service"]
        with mock.patch.object(client.requests, "get", return_value=fake_response(200, DNI_OK)) as get:
            service._lookup("dni", "12345678")
            service._lookup("dni", "12345678")
        self.assertEqual(get.call_count, 2)

    def test_errors_are_not_cached(self):
        service = self.env["apisperu.service"]
        with mock.patch.object(client.requests, "get", return_value=fake_response(404, {})) as get:
            for _i in range(2):
                with self.assertRaises(UserError):
                    service._lookup("dni", "12345678")
        self.assertEqual(get.call_count, 2)

    def test_cache_key_is_not_the_document(self):
        with mock.patch.object(client.requests, "get", return_value=fake_response(200, DNI_OK)):
            self.env["apisperu.service"]._lookup("dni", "12345678")
        rows = self._cache_rows()
        self.assertEqual(len(rows), 1)
        self.assertNotIn("12345678", rows[0][0])

    def test_expired_cache_is_ignored(self):
        service = self.env["apisperu.service"]
        with mock.patch.object(client.requests, "get", return_value=fake_response(200, DNI_OK)) as get:
            service._lookup("dni", "12345678")
            with self.registry.cursor() as cr:
                self._own_env(cr)["apisperu.cache"].search([]).write({"expires_at": "2000-01-01 00:00:00"})
            service._lookup("dni", "12345678")
        self.assertEqual(get.call_count, 2)

    # ------------------------------------------------------------ onchange solo para contactos peruanos
    def test_onchange_skips_foreign_partner(self):
        usa = self.env.ref("base.us")
        partner = self.env["res.partner"].new({"vat": "12345678", "country_id": usa.id})
        with mock.patch.object(client.requests, "get") as get:
            partner._onchange_vat_apisperu()
        get.assert_not_called()

    def test_onchange_fills_peruvian_or_countryless_partner(self):
        partner = self.env["res.partner"].new({"vat": "12345678"})
        with mock.patch.object(client.requests, "get", return_value=fake_response(200, DNI_OK)):
            partner._onchange_vat_apisperu()
        self.assertEqual(partner.name, "PEREZ GOMEZ JUAN CARLOS")

    # ------------------------------------------------------------ estado / condición del RUC
    def test_ruc_status_saved_and_alert(self):
        ruc = "20131312955"
        body = {"ruc": ruc, "razonSocial": "EMPRESA SAC", "nombreComercial": "-", "estado": "BAJA DE OFICIO",
                "condicion": "NO HABIDO", "direccion": "AV. X 1", "departamento": "LIMA",
                "provincia": "LIMA", "distrito": "LIMA", "ubigeo": "150101", "telefonos": []}
        partner = self.env["res.partner"].create({"name": ruc, "vat": ruc})
        with mock.patch.object(client.requests, "get", return_value=fake_response(200, body)):
            result = partner.action_apisperu_lookup()
        self.assertEqual(partner.apisperu_status, "BAJA DE OFICIO")
        self.assertEqual(partner.apisperu_condition, "NO HABIDO")
        self.assertTrue(partner.apisperu_alert)
        self.assertEqual(result["params"]["type"], "warning")

    def test_ruc_active_has_no_alert(self):
        ruc = "20131312955"
        body = {"ruc": ruc, "razonSocial": "EMPRESA SAC", "nombreComercial": "-", "estado": "ACTIVO",
                "condicion": "HABIDO", "direccion": "", "departamento": "", "provincia": "", "distrito": ""}
        partner = self.env["res.partner"].create({"name": ruc, "vat": ruc})
        with mock.patch.object(client.requests, "get", return_value=fake_response(200, body)):
            result = partner.action_apisperu_lookup()
        self.assertFalse(partner.apisperu_alert)
        self.assertEqual(result["params"]["type"], "success")
