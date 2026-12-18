import hashlib
import json
import logging
import time
from datetime import timedelta

from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import AccessError, UserError

from ..services import client

_logger = logging.getLogger(__name__)

GROUP_XMLID = "group_apisperu_user"


class ApisPeruService(models.AbstractModel):
    """Todos los métodos empiezan con «_»: Odoo no los expone por RPC, así que solo se usan desde código
    del módulo, que verifica el grupo «Consulta DNI/RUC» antes de gastar cuota."""
    _name = "apisperu.service"
    _description = "Servicio de consulta APIsPERU"

    # ------------------------------------------------------------------ permisos
    @api.model
    def _user_can_lookup(self):
        return bool(self.env.su or self.env.user.has_group("%s.%s" % (self._module, GROUP_XMLID)))

    @api.model
    def _has_token(self, company=None):
        return bool((company or self.env.company).sudo().apisperu_token)

    # ------------------------------------------------------------------ historial
    @api.model
    def _write_log(self, company, kind, number, success, error=None, duration_ms=0, cached=False):
        """Registra la consulta en un cursor aparte para que persista aunque la transacción se revierta."""
        try:
            with self.env.registry.cursor() as cr:
                env = api.Environment(cr, SUPERUSER_ID, {})
                env["apisperu.log"].create({
                    "company_id": company.id, "user_id": self.env.uid, "kind": kind,
                    "masked_number": client.mask(client.digits(number)), "success": success, "cached": cached,
                    "error_code": error.code if error else False,
                    "message": (error.message[:200] if error else False), "duration_ms": duration_ms,
                })
        except Exception:  # noqa: BLE001 - el historial nunca debe impedir la consulta
            _logger.warning("APIsPERU: no se pudo registrar el historial de consultas", exc_info=False)

    # ------------------------------------------------------------------ caché
    @api.model
    def _cache_key(self, company, kind, number):
        raw = "%s:%s:%s" % (company.id, kind, number)
        return hashlib.sha256(raw.encode()).hexdigest()

    @api.model
    def _cache_get(self, company, kind, number):
        """Lee con cursor propio: ve lo ya confirmado aunque esta transacción tenga un snapshot anterior
        (por ejemplo, una consulta repetida dentro de la misma petición)."""
        if (company.apisperu_cache_hours or 0) <= 0:
            return None
        try:
            with self.env.registry.cursor() as cr:
                env = api.Environment(cr, SUPERUSER_ID, {})
                rec = env["apisperu.cache"].search([
                    ("key", "=", self._cache_key(company, kind, number)),
                    ("expires_at", ">", fields.Datetime.now())], limit=1)
                return json.loads(rec.result_json) if rec else None
        except Exception:  # noqa: BLE001 - la caché es opcional: ante cualquier problema se consulta la API
            _logger.warning("APIsPERU: no se pudo leer la caché de consultas", exc_info=True)
            return None

    @api.model
    def _cache_set(self, company, kind, number, data):
        """Guarda en un cursor aparte: la cuota ya se gastó aunque la transacción se revierta."""
        hours = company.apisperu_cache_hours or 0
        if hours <= 0:
            return
        try:
            with self.env.registry.cursor() as cr:
                env = api.Environment(cr, SUPERUSER_ID, {})
                key = self._cache_key(company, kind, number)
                vals = {"company_id": company.id, "kind": kind, "result_json": json.dumps(data),
                        "expires_at": fields.Datetime.now() + timedelta(hours=hours)}
                rec = env["apisperu.cache"].search([("key", "=", key)], limit=1)
                if rec:
                    rec.write(vals)
                else:
                    env["apisperu.cache"].create(dict(vals, key=key))
        except Exception:  # noqa: BLE001 - la caché es opcional
            _logger.warning("APIsPERU: no se pudo guardar la caché de consultas", exc_info=False)

    # ------------------------------------------------------------------ consulta
    @api.model
    def _lookup(self, kind, number, company=None):
        if not self._user_can_lookup():
            raise AccessError(_("No tiene permiso para consultar DNI/RUC. Pida a un administrador "
                                "que le asigne el grupo «Consulta DNI/RUC (APIsPERU)»."))
        company = (company or self.env.company).sudo()
        func = client.lookup_dni if kind == "dni" else client.lookup_ruc
        started = time.monotonic()
        error = None
        data = None
        clean = client.digits(number)
        cached = False
        try:
            clean = client.validate_number(kind, number)  # validación local: no gasta consulta ni toca la caché
            data = self._cache_get(company, kind, clean)
            if data is not None:
                cached = True
            else:
                data = func(clean, company.apisperu_token, company.apisperu_base_url or client.DEFAULT_BASE_URL,
                            company.apisperu_timeout or client.DEFAULT_TIMEOUT)
        except client.ApisPeruError as exc:
            error = exc
        elapsed = int((time.monotonic() - started) * 1000)
        # Las validaciones locales (número mal escrito, sin token) no consumen consulta: no se registran.
        if error is None or error.code not in ("invalid", "config"):
            self._write_log(company, kind, clean, error is None, error, elapsed, cached=cached)
        if error:
            raise UserError(error.message)
        if not cached:
            self._cache_set(company, kind, clean, data)
        return data

    @api.model
    def _lookup_dni(self, number, company=None):
        return self._lookup("dni", number, company)

    @api.model
    def _lookup_ruc(self, number, company=None):
        return self._lookup("ruc", number, company)
