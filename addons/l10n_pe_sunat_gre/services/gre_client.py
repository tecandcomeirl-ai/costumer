"""Cliente REST de la plataforma GRE de SUNAT (OAuth2 password grant + envío por ticket)."""
import base64
import hashlib

import requests

from odoo.addons.l10n_pe_sunat_beta.services.oauth import fetch_access_token
from odoo.exceptions import UserError


class GreError(Exception):
    def __init__(self, code, message):
        super().__init__("%s - %s" % (code, message))
        self.code, self.message = code, message


def _raise_for(resp):
    if resp.status_code < 400:
        return
    try:
        data = resp.json()
    except ValueError:
        raise GreError(resp.status_code, resp.text[:300]) from None
    errors = data.get("errors") or []
    if errors:
        raise GreError(errors[0].get("codError", resp.status_code), errors[0].get("desError", ""))
    raise GreError(data.get("cod", resp.status_code), data.get("msg") or data.get("error_description") or "")


def _network_error(exc):
    raise GreError("RED", "No se pudo conectar con SUNAT: %s" % exc) from exc


def _request(method, url, token, **kwargs):
    try:
        resp = requests.request(method, url, headers={"Authorization": "Bearer %s" % token}, **kwargs)
    except requests.RequestException as e:
        _network_error(e)
    _raise_for(resp)
    return resp


def get_token(company):
    company = company.sudo()  # los secretos solo los lee el administrador; el envío lo hacen usuarios normales
    if not (company.sunat_gre_client_id and company.sunat_gre_client_secret):
        raise GreError("CFG", "Configure Client ID y Client Secret de la API SUNAT en la compañía.")
    token_url, _api = company._gre_urls()
    try:
        username, password = company._sunat_sol_credentials(prod=company.sunat_gre_env == "prod")
    except UserError as e:
        raise GreError("CFG", e.args[0]) from e
    data = {
        "grant_type": "password",
        "scope": "https://api-cpe.sunat.gob.pe",
        "client_id": company.sunat_gre_client_id,
        "client_secret": company.sunat_gre_client_secret,
        "username": username,
        "password": password,
    }
    return fetch_access_token(token_url, data, _raise_for, on_network_error=_network_error)


def send_gre(company, base_name, zip_bytes):
    """Envía el ZIP firmado; devuelve el número de ticket."""
    token = get_token(company)
    _t, api = company._gre_urls()
    payload = {"archivo": {
        "nomArchivo": base_name + ".zip",
        "arcGreZip": base64.b64encode(zip_bytes).decode(),
        "hashZip": hashlib.sha256(zip_bytes).hexdigest(),
    }}
    resp = _request("POST", api + base_name, token, json=payload, timeout=60)
    ticket = resp.json().get("numTicket")
    if not ticket:
        raise GreError("SIN_TICKET", "SUNAT no devolvió el número de ticket.")
    return ticket


def get_status(company, ticket):
    """Devuelve (codRespuesta, cdr_bytes|None, mensaje_error|None). 0=ok, 98=en proceso, 99=error."""
    token = get_token(company)
    _t, api = company._gre_urls()
    data = _request("GET", api + "envios/" + ticket, token, timeout=30).json()
    cdr = base64.b64decode(data["arcCdr"]) if data.get("arcCdr") else None
    err = data.get("error") or {}
    msg = ("%s - %s" % (err.get("numError"), err.get("desError"))) if err else None
    return str(data.get("codRespuesta")), cdr, msg
