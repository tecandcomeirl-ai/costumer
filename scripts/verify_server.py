#!/usr/bin/env python3
"""Verifica que un Odoo EN MARCHA carga correctamente los módulos del proyecto.

Comprueba: salud, login, versión, autenticación, módulos instalados, que cada modelo propio responde y sus vistas se
construyen, que las acciones abren sus vistas, que los menús existen y que los paquetes JS/CSS del cliente web se generan.

Uso:   python3 scripts/verify_server.py [URL] [BASE_DE_DATOS] [USUARIO] [CLAVE]
       python3 scripts/verify_server.py http://localhost:8069 odoo19 admin admin        (valores por defecto)
       make verify DB=odoo19                                                           (desde la carpeta del proyecto)
Sale con código 1 si algo falla. Solo usa la biblioteca estándar de Python.
"""
import http.cookiejar
import json
import re
import sys
import urllib.request
import xmlrpc.client

URL = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8069").rstrip("/")
DB = sys.argv[2] if len(sys.argv) > 2 else "odoo19"
LOGIN = sys.argv[3] if len(sys.argv) > 3 else "admin"
PASSWORD = sys.argv[4] if len(sys.argv) > 4 else "admin"
OURS = ("document_series", "l10n_pe_apisperu", "l10n_pe_edi_stock", "l10n_pe_reports", "l10n_pe_reports_stock",
        "l10n_pe_sunat_beta", "l10n_pe_sunat_consulta", "l10n_pe_sunat_detraccion", "l10n_pe_sunat_edi", "l10n_pe_sunat_gre")
results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(("[OK]    " if ok else "[FALLA] ") + name + (" — " + detail if detail else ""), flush=True)


def main():
    try:
        health = json.load(urllib.request.urlopen(URL + "/web/health", timeout=10))
    except Exception as e:  # noqa: BLE001
        check("el servidor responde en %s" % URL, False, str(e)[:120])
        return
    check("/web/health", health == {"status": "pass"})
    html = urllib.request.urlopen("%s/web/login?db=%s" % (URL, DB), timeout=20).read().decode()
    check("/web/login carga el formulario", 'name="login"' in html and 'name="password"' in html)
    common = xmlrpc.client.ServerProxy(URL + "/xmlrpc/2/common")
    version = common.version()
    check("versión del servidor", version["server_version_info"][0] == 19, version["server_version"])
    try:
        uid = common.authenticate(DB, LOGIN, PASSWORD, {})
        detail = "uid=%s" % uid if uid else "usuario o clave incorrectos"
    except Exception as e:  # noqa: BLE001
        uid, detail = None, "la base «%s» no existe o no responde (%s)" % (DB, str(e).replace("\n", " ")[-90:])
    check("autenticación en la base «%s»" % DB, bool(uid), detail)
    if not uid:
        return
    proxy = xmlrpc.client.ServerProxy(URL + "/xmlrpc/2/object", allow_none=True)

    def call(model, method, *args, **kwargs):
        return proxy.execute_kw(DB, uid, PASSWORD, model, method, list(args), kwargs)

    installed = {r["name"] for r in call("ir.module.module", "search_read", [["state", "=", "installed"]], fields=["name"])}
    missing = sorted(set(OURS) - installed)
    check("módulos del proyecto instalados", not missing and "l10n_pe" in installed,
          "faltan: %s (instálalos con «make install-all»)" % ", ".join(missing) if missing else "%d de %d" % (len(OURS), len(OURS)))
    if missing:
        return
    ours = list(OURS)
    xml_ids = call("ir.model.data", "search_read", [["module", "in", ours]], fields=["model", "res_id"])
    by_model = {}
    for rec in xml_ids:
        by_model.setdefault(rec["model"], []).append(rec["res_id"])
    models = sorted({r["model"] for r in call("ir.model", "read", by_model.get("ir.model", []), fields=["model", "transient"])
                     if not r["transient"]})
    bad = []
    for model in models:
        try:
            call(model, "fields_get", attributes=["type"])
            if call("ir.model.access", "search_count", [["model_id.model", "=", model]]):  # los abstractos no tienen tabla
                call(model, "search_count", [])
            types = {v["type"] for v in call("ir.ui.view", "search_read",
                                             [["model", "=", model], ["type", "in", ["form", "list", "search"]]], fields=["type"])}
            if types:
                call(model, "get_views", [[False, t] for t in sorted(types)])
        except Exception as e:  # noqa: BLE001
            bad.append("%s: %s" % (model, str(e).replace("\n", " ")[:110]))
    check("modelos propios: campos, datos y vistas (%d)" % len(models), not bad, "; ".join(bad))
    bad = []
    for act_id in by_model.get("ir.actions.act_window", []):
        try:
            act = call("ir.actions.act_window", "read", [act_id], fields=["res_model", "view_mode"])[0]
            modes = [m for m in act["view_mode"].split(",") if m in ("list", "form", "kanban", "pivot", "graph")]
            call(act["res_model"], "get_views", [[False, m] for m in modes])
        except Exception as e:  # noqa: BLE001
            bad.append(str(e).replace("\n", " ")[:100])
    check("acciones de ventana (%d) abren sus vistas" % len(by_model.get("ir.actions.act_window", [])), not bad, "; ".join(bad))
    menus = call("ir.ui.menu", "read", by_model.get("ir.ui.menu", []), fields=["complete_name"]) if by_model.get("ir.ui.menu") else []
    check("menús del proyecto (%d)" % len(menus), bool(menus))
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    body = json.dumps({"jsonrpc": "2.0", "params": {"db": DB, "login": LOGIN, "password": PASSWORD}}).encode()
    session = json.load(opener.open(urllib.request.Request(URL + "/web/session/authenticate", body, {"Content-Type": "application/json"})))
    check("sesión web", bool(session.get("result", {}).get("uid")))
    page = opener.open(URL + "/odoo", timeout=60).read().decode()
    assets = sorted(set(re.findall(r'(?:src|href)="(/web/assets/[^"]+)"', page)))
    bad = []
    for asset in assets:
        resp = opener.open(URL + asset, timeout=180)
        if resp.status != 200 or len(resp.read()) < 1000:
            bad.append(asset[:60])
    check("cliente web: %d paquetes JS/CSS se generan" % len(assets), bool(assets) and not bad, "; ".join(bad))


main()
print("\nRESULTADO: %d comprobaciones, %d fallos" % (len(results), results.count(False)))
sys.exit(1 if False in results else 0)
