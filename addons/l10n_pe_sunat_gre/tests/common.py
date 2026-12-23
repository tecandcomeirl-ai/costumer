"""Fixture común de las pruebas de GRE: compañía con certificado, guía de ejemplo y envío simulado."""
import base64
from unittest import mock

from odoo.addons.l10n_pe_sunat_beta.tests.common import DAY, SunatTestCommon, make_cdr_zip, make_test_pfx

from ..services import gre_client

ACCEPTED = make_cdr_zip("0", "La Guia de remision ha sido aceptada")
REJECTED = make_cdr_zip("2017", "Guia rechazada")


class GreCommon(SunatTestCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        pfx, _cert = make_test_pfx()
        cls.company.write({
            "sunat_cert": base64.b64encode(pfx), "sunat_cert_password": "clave1234", "sunat_env": "beta",
            "sunat_sol_user": "MODDATOS", "sunat_sol_password": "moddatos"})
        cls.Gre = cls.env["sunat.gre"]

    def _gre(self, **kw):
        vals = {
            "partner_id": self.ruc.id, "partner_vat": "20131312955", "partner_doc_type": "6", "series": "T001",
            "date_issue": DAY, "transfer_date": DAY, "gross_weight": 10.0, "packages": 1,
            "origin_ubigeo": "150101", "origin_address": "Av. Origen 123",
            "dest_ubigeo": "040101", "dest_address": "Calle Destino 456",
            "driver_doc": "12345678", "driver_first_name": "Juan", "driver_last_name": "Perez",
            "driver_license": "Q12345678", "vehicle_plate": "ABC123",
            "line_ids": [(0, 0, {"description": "Caja de prueba", "quantity": 5})]}
        vals.update(kw)
        return self.Gre.create(vals)

    def _send(self, gre, status=("0", ACCEPTED, None), ticket="T-9"):
        with mock.patch.object(gre_client, "send_gre", return_value=ticket) as send, \
                mock.patch.object(gre_client, "get_status", return_value=status):
            gre.action_send()
        return send
