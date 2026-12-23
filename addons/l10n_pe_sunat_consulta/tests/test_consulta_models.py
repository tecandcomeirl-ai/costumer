import base64
from unittest import mock

from odoo.exceptions import UserError
from odoo.tests.common import tagged

from odoo.addons.l10n_pe_sunat_beta.services import soap_client
from odoo.addons.l10n_pe_sunat_beta.tests.common import DAY, SunatTestCommon, make_cdr_zip, make_test_pfx

from ..services import consulta_client

VALIDATE = "odoo.addons.l10n_pe_sunat_consulta.services.consulta_client.validar_comprobante"


def _result(estado="1", ruc="00", domi="00", obs="Sin observaciones"):
    return {"estado_cp": estado, "estado_ruc": ruc, "cond_domi": domi, "observaciones": obs, "raw": "{}"}


@tagged("post_install", "-at_install")
class TestConsultaMove(SunatTestCommon):
    def _bill(self, ref, move_type="in_invoice", partner=None, **kw):
        return self._move(move_type, partner or self.ruc, None, ref=ref, **kw)

    # ------------------------------------------------------------------ parámetros
    def test_params_for_sales_documents(self):
        invoice = self._invoice(self.ruc, "F001-00000012", "01")
        self.assertEqual(invoice._sunat_consulta_params(),
                         ("20000000001", "01", "F001", "00000012", DAY, invoice.amount_total))
        with self.assertRaisesRegex(UserError, "no es un comprobante"):
            self._invoice(self.ruc, "NV-00000001", "NV")._sunat_consulta_params()

    def test_params_for_vendor_bills_use_supplier_ruc_and_reference(self):
        bill = self._bill("F001-123")
        ruc, code, series, number, day, amount = bill._sunat_consulta_params()
        self.assertEqual((ruc, code, series, number, day, amount), ("20131312955", "01", "F001", "123", DAY,
                                                                   bill.amount_total))
        refund = self._bill("FC01-9", "in_refund", reversed_entry_id=bill.id)
        self.assertEqual(refund._sunat_consulta_params()[1:4], ("07", "FC01", "9"))

    def test_params_validation_errors(self):
        with self.assertRaisesRegex(UserError, "SERIE-NÚMERO"):
            self._bill("sin numero")._sunat_consulta_params()
        no_vat = self.env["res.partner"].create({"name": "Proveedor sin RUC"})
        with self.assertRaisesRegex(UserError, "no tiene RUC"):
            self._bill("F001-1", partner=no_vat)._sunat_consulta_params()
        entry = self.env["account.move"].create({"move_type": "entry"})
        with self.assertRaisesRegex(UserError, "no soportado"):
            entry._sunat_consulta_params()

    # ------------------------------------------------------------------ consulta
    def test_consult_stores_state_and_log(self):
        invoice = self._invoice(self.ruc, "F001-00000012", "01")
        with mock.patch(VALIDATE, return_value=_result("1", "00", "00", "OK")) as validate:
            action = invoice.action_consult_sunat()
        self.assertEqual(validate.call_args.args[1:6], ("20000000001", "01", "F001", "00000012", DAY))
        self.assertEqual((invoice.sunat_cp_state, action["params"]["type"]), ("1", "success"))
        self.assertTrue(invoice.sunat_cp_checked)
        log = self.env["sunat.consulta.log"].search([("move_id", "=", invoice.id)])
        self.assertEqual((log.estado_cp, log.series, log.number, log.estado_ruc, log.cond_domi),
                         ("1", "F001", "00000012", consulta_client.ESTADO_RUC["00"], consulta_client.COND_DOMI["00"]))

    def test_consult_non_accepted_state_is_a_warning(self):
        invoice = self._invoice(self.ruc, "F001-00000012", "01")
        with mock.patch(VALIDATE, return_value=_result("2")):
            action = invoice.action_consult_sunat()
        self.assertEqual((invoice.sunat_cp_state, action["params"]["type"]), ("2", "warning"))

    def test_consult_errors_become_user_errors(self):
        invoice = self._invoice(self.ruc, "F001-00000012", "01")
        with mock.patch(VALIDATE, side_effect=consulta_client.ConsultaError("Credenciales inválidas")), \
                self.assertRaisesRegex(UserError, "Credenciales inválidas"):
            invoice.action_consult_sunat()
        with mock.patch(VALIDATE, side_effect=ConnectionError("sin red")), self.assertRaisesRegex(UserError, "sin red"):
            invoice.action_consult_sunat()
        self.assertFalse(invoice.sunat_cp_state)
        draft = self.env["account.move"].create({"move_type": "out_invoice", "partner_id": self.ruc.id})
        with self.assertRaisesRegex(UserError, "fecha de emisión"):
            draft.action_consult_sunat()


@tagged("post_install", "-at_install")
class TestConsultaWizard(SunatTestCommon):
    def _wizard(self, **kw):
        vals = {"series": "f001", "number": " 12 ", "amount": 118.0, "issue_date": DAY}
        vals.update(kw)
        return self.env["sunat.consulta.wizard"].create(vals)

    def test_wizard_consults_and_logs(self):
        wizard = self._wizard()
        with mock.patch(VALIDATE, return_value=_result("1", "00", "00", "Todo bien")) as validate:
            action = wizard.action_consult()
        self.assertEqual(validate.call_args.args[1:7], ("20000000001", "01", "F001", "12", DAY, 118.0))
        self.assertEqual((wizard.estado_cp, wizard.observaciones, action["res_id"]), ("1", "Todo bien", wizard.id))
        log = self.env["sunat.consulta.log"].search([("series", "=", "f001")])
        self.assertEqual(log.estado_cp, "1")

    def test_wizard_errors(self):
        with mock.patch(VALIDATE, side_effect=consulta_client.ConsultaError("Token inválido")), \
                self.assertRaisesRegex(UserError, "Token inválido"):
            self._wizard().action_consult()
        with mock.patch(VALIDATE, side_effect=OSError("caído")), self.assertRaisesRegex(UserError, "Error de conexión"):
            self._wizard().action_consult()


@tagged("post_install", "-at_install")
class TestConsultCdr(SunatTestCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        pfx, _cert = make_test_pfx()
        cls.company.write({"sunat_cert": base64.b64encode(pfx), "sunat_cert_password": "clave1234",
                           "sunat_sol_user": "USUARIO1", "sunat_sol_password": "Real#2026", "sunat_env": "prod"})

    def _doc(self):
        invoice = self._invoice(self.ruc, "F001-00000012", "01")
        return self.env["sunat.document"].create({"move_id": invoice.id, "name": "d", "state": "draft"})

    def test_only_available_in_production(self):
        self.company.sunat_env = "beta"
        with self.assertRaisesRegex(UserError, "solo está disponible en producción"):
            self._doc().action_consult_cdr()

    def test_cdr_recovered_accepted_and_rejected(self):
        doc = self._doc()
        accepted = make_cdr_zip("0", "Factura aceptada")
        with mock.patch.object(consulta_client, "get_status_cdr", return_value=("0004", "Existe", accepted)) as call:
            doc.action_consult_cdr()
        self.assertEqual(call.call_args.args[1:], ("20000000001USUARIO1", "Real#2026", "20000000001", "01",
                                                   "F001", "00000012"))
        self.assertEqual((doc.state, doc.response_code, doc.response_message), ("accepted", "0", "Factura aceptada"))
        self.assertTrue(doc.cdr_file)
        with mock.patch.object(consulta_client, "get_status_cdr",
                               return_value=("0004", "Existe", make_cdr_zip("2335", "Rechazada"))):
            doc.action_consult_cdr()
        self.assertEqual((doc.state, doc.response_code), ("rejected", "2335"))

    def test_message_only_and_service_error(self):
        doc = self._doc()
        with mock.patch.object(consulta_client, "get_status_cdr", return_value=("0127", "No existe", None)):
            doc.action_consult_cdr()
        self.assertEqual((doc.state, doc.response_message), ("draft", "No existe"))
        with mock.patch.object(consulta_client, "get_status_cdr", side_effect=soap_client.SunatError("RED", "caído")), \
                self.assertRaises(UserError):
            doc.action_consult_cdr()

    def test_production_with_test_credentials_is_blocked(self):
        self.company.write({"sunat_sol_user": "MODDATOS", "sunat_sol_password": "moddatos"})
        with mock.patch.object(consulta_client, "get_status_cdr") as call, self.assertRaisesRegex(UserError, "PRODUCCI"):
            self._doc().action_consult_cdr()
        call.assert_not_called()

