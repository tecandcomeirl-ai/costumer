"""Obtención de tokens OAuth2 de SUNAT, común a la API de consulta de CPE y a la de GRE."""
import requests

DEFAULT_TIMEOUT = 30


def fetch_access_token(url, data, on_error, timeout=DEFAULT_TIMEOUT, on_network_error=None):
    """POST ``application/x-www-form-urlencoded`` al endpoint de token y devuelve ``access_token``.

    ``on_error(resp)`` se invoca cuando la respuesta no es 200 y debe lanzar la excepción propia de cada
    API (``GreError``, ``ConsultaError``…), de modo que cada módulo conserve su tipo de error y mensaje.
    ``on_network_error(exc)`` hace lo mismo con los fallos de conexión/tiempo de espera; sin él se relanzan.
    """
    try:
        resp = requests.post(url, data=data, timeout=timeout)
    except requests.RequestException as e:
        if on_network_error is None:
            raise
        on_network_error(e)
        raise RuntimeError("on_network_error debe lanzar una excepción.") from e
    if resp.status_code != 200:
        on_error(resp)
        raise RuntimeError("on_error debe lanzar una excepción (HTTP %s)." % resp.status_code)
    return resp.json()["access_token"]
