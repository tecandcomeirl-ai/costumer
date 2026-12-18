from odoo import api, fields, models


class ApisPeruCache(models.Model):
    """Caché temporal de consultas exitosas, para no gastar cuota repitiendo el mismo DNI/RUC.

    La clave es un hash (compañía + tipo + número): el documento no se guarda en claro.
    Solo la usa el servicio; los registros vencen y se eliminan automáticamente.
    """
    _name = "apisperu.cache"
    _description = "Caché de consultas APIsPERU"

    key = fields.Char(required=True, index=True)
    company_id = fields.Many2one("res.company", ondelete="cascade")
    kind = fields.Selection([("dni", "DNI"), ("ruc", "RUC")])
    result_json = fields.Text()
    expires_at = fields.Datetime(required=True, index=True)

    _key_uniq = models.Constraint("UNIQUE(key)", "La clave de caché debe ser única.")

    @api.autovacuum
    def _gc_expired(self):
        self.search([("expires_at", "<", fields.Datetime.now())]).unlink()
