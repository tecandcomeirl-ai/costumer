from lxml import etree

from odoo.tests.common import TransactionCase, tagged

from ..services import gre_builder


@tagged("post_install", "-at_install")
class TestGre(TransactionCase):
    def test_build_and_validate(self):
        partner = self.env["res.partner"].create({"name": "Cliente GRE", "vat": "20123456789"})
        gre = self.env["sunat.gre"].create({
            "partner_id": partner.id, "partner_vat": "20123456789", "partner_doc_type": "6",
            "number": "1", "series": "T001", "gross_weight": 10.0, "packages": 1,
            "origin_ubigeo": "150101", "origin_address": "Av. Origen 123",
            "dest_ubigeo": "040101", "dest_address": "Calle Destino 456",
            "driver_doc": "12345678", "driver_first_name": "Juan", "driver_last_name": "Perez",
            "driver_license": "Q12345678", "vehicle_plate": "ABC123",
            "line_ids": [(0, 0, {"description": "Caja de prueba", "quantity": 5})],
        })
        gre.company_id.vat = "20000000001"
        xml = gre_builder.build_despatch(gre)
        root = etree.fromstring(xml)
        self.assertEqual(etree.QName(root).localname, "DespatchAdvice")
        self.assertEqual(gre.name, "T001-1")


    def test_token_works_for_regular_user_and_keeps_gre_error(self):
        from unittest import mock

        from ..services import gre_client
        company = self.env.company
        company.write({"vat": "20000000001", "sunat_gre_client_id": "cid", "sunat_gre_client_secret": "sec",
                       "sunat_sol_user": "USUARIO1", "sunat_sol_password": "pwd", "sunat_gre_env": "prod"})
        user = self.env["res.users"].create({
            "name": "Almacén", "login": "almacen_gre", "company_id": company.id,
            "company_ids": [(6, 0, company.ids)],
            "group_ids": [(6, 0, [self.env.ref("base.group_user").id])]})
        ok = mock.Mock(status_code=200)
        ok.json.return_value = {"access_token": "T"}
        post = "odoo.addons.l10n_pe_sunat_beta.services.oauth.requests.post"
        with mock.patch(post, return_value=ok) as mocked:
            self.assertEqual(gre_client.get_token(company.with_user(user)), "T")
        data = mocked.call_args.kwargs["data"]
        self.assertEqual((data["username"], data["password"]), ("20000000001USUARIO1", "pwd"))
        bad = mock.Mock(status_code=401, text="")
        bad.json.return_value = {"cod": "401", "msg": "Unauthorized"}
        with mock.patch(post, return_value=bad), self.assertRaises(gre_client.GreError):
            gre_client.get_token(company)
