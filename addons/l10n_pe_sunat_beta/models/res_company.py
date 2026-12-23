from odoo import _, fields, models
from odoo.exceptions import UserError

# Credenciales SOL públicas del ambiente beta de SUNAT: jamás válidas en producción.
TEST_SOL_USER = "MODDATOS"
TEST_SOL_PASSWORD = "moddatos"

SUNAT_URLS = {
    "beta": "https://e-beta.sunat.gob.pe/ol-ti-itcpfegem-beta/billService",
    "prod": "https://e-factura.sunat.gob.pe/ol-ti-itcpfegem/billService",
}


class ResCompany(models.Model):
    _inherit = "res.company"

    sunat_env = fields.Selection(
        [("beta", "Beta (pruebas)"), ("prod", "Producción")],
        string="Ambiente SUNAT", default="beta", required=True,
    )
    sunat_sol_user = fields.Char(
        string="Usuario SOL", default="MODDATOS",
        help="Beta: MODDATOS. Producción: usuario secundario SOL.",
    )
    # Secretos: solo el administrador los lee/escribe. El código de envío accede con sudo().
    sunat_sol_password = fields.Char(string="Clave SOL", default="moddatos", groups="base.group_system",
                                     help="Beta: moddatos.")
    sunat_cert = fields.Binary(string="Certificado digital (.pfx/.p12)", attachment=True,
                               groups="base.group_system")
    sunat_cert_filename = fields.Char()
    sunat_cert_password = fields.Char(string="Clave del certificado", groups="base.group_system")
    sunat_ubigeo = fields.Char(string="Ubigeo del emisor", size=6, default="150101")
    sunat_estab_code = fields.Char(
        string="Código de establecimiento", size=4, default="0000",
        help="Código de establecimiento anexo según SUNAT (0000 = domicilio fiscal).")

    def _sunat_endpoint(self):
        self.ensure_one()
        return SUNAT_URLS[self.sunat_env]

    def _sunat_sol_credentials(self, prod=None):
        """Usuario SOL completo («RUC + usuario») y clave, listos para autenticar ante SUNAT.

        ``prod``: si el envío es a producción (por defecto, según ``sunat_env``). En producción se rechazan
        el usuario y la clave de pruebas (MODDATOS / moddatos) para no enviar con credenciales de beta.
        Lee los secretos con ``sudo()``: el código de envío lo ejecutan usuarios sin permisos de administrador.
        """
        self.ensure_one()
        company = self.sudo()
        if not (company.vat and company.sunat_sol_user and company.sunat_sol_password):
            raise UserError(_("Configure RUC, usuario y clave SOL en la compañía."))
        if prod is None:
            prod = company.sunat_env == "prod"
        if prod and (company.sunat_sol_user.strip().upper() == TEST_SOL_USER
                     or company.sunat_sol_password == TEST_SOL_PASSWORD):
            raise UserError(_(
                "Está enviando a PRODUCCIÓN con el usuario o la clave SOL de pruebas (MODDATOS / moddatos). "
                "Configure en la compañía las credenciales SOL reales."))
        return "%s%s" % (company.vat, company.sunat_sol_user), company.sunat_sol_password
