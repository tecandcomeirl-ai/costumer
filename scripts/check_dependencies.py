#!/usr/bin/env python3
"""Análisis estático de dependencias: ¿algún módulo usa algo de otro módulo que no declara en ``depends``?

Revisa importaciones ``odoo.addons.X``, modelos heredados (``_inherit``), referencias XML (``ref="mod.id"``) y que las
``external_dependencies`` de Python se puedan importar. Uso:  python3 scripts/check_dependencies.py [ruta/addons]
Sale con código 1 si encuentra problemas.
"""
import ast
import glob
import os
import re
import sys

ADDONS = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "..", "addons")
os.chdir(ADDONS)
OURS = sorted(d for d in os.listdir(".") if os.path.isfile(d + "/__manifest__.py"))
MAN = {m: ast.literal_eval(open(m + "/__manifest__.py").read()) for m in OURS}
# Módulos que Odoo ya arrastra por sí solo (no se declaran dos veces): se asumen disponibles si el módulo depende de ellos.
IMPLIED = {"account": {"product", "base_setup", "web", "mail", "uom"}, "stock": {"product", "mail", "uom"}}


def closure(module, seen=None):
    seen = set() if seen is None else seen
    for dep in MAN.get(module, {}).get("depends", []):
        if dep not in seen:
            seen.add(dep)
            seen |= IMPLIED.get(dep, set())
            closure(dep, seen)
    return seen


our_models = {}
for m in OURS:
    for f in glob.glob(m + "/**/*.py", recursive=True):
        if "/tests/" not in f:
            for name in re.findall(r"_name\s*=\s*['\"]([\w.]+)['\"]", open(f).read()):
                our_models.setdefault(name, m)

problems = []
for m in OURS:
    deps = closure(m)
    for f in glob.glob(m + "/**/*.py", recursive=True):
        if "/tests/" in f:
            continue
        src = open(f).read()
        for mod in set(re.findall(r"odoo\.addons\.(\w+)", src)):
            if mod != m and mod not in deps:
                problems.append("%s: importa odoo.addons.%s sin declararlo (%s)" % (m, mod, f))
        for inherited in re.findall(r"_inherit\s*=\s*['\"]([\w.]+)['\"]", src):
            owner = our_models.get(inherited)
            if owner and owner != m and owner not in deps:
                problems.append("%s: hereda %s de %s sin declararlo (%s)" % (m, inherited, owner, f))
    for f in glob.glob(m + "/**/*.xml", recursive=True):
        for mod, xmlid in set(re.findall(r'ref="(\w+)\.(\w+)"', open(f).read())):
            if mod in OURS and mod != m and mod not in deps:
                problems.append("%s: referencia %s.%s sin declarar %s (%s)" % (m, mod, xmlid, mod, f))
    for libs in MAN[m].get("external_dependencies", {}).get("python", []):
        try:
            __import__(libs)
        except ImportError as e:
            problems.append("%s: dependencia Python no instalable/importable: %s (%s)" % (m, libs, e))

print("Módulos revisados:", ", ".join(OURS))
print("\n".join(problems) if problems else "OK: no hay dependencias sin declarar.")
sys.exit(1 if problems else 0)
