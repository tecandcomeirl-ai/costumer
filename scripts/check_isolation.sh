#!/usr/bin/env bash
# Instala CADA módulo por separado en una base nueva y ejecuta sus pruebas: demuestra que arranca cargando solo las
# dependencias que declara. Uso (dentro del contenedor o donde esté `odoo`):
#     scripts/check_isolation.sh [modulo ...]        # sin argumentos: todos los módulos propios
# Variables: ADDONS_DIR (carpeta con los módulos; en el contenedor suele ser /mnt/extra-addons), ODOO_CMD (por defecto «odoo»), ODOO_ARGS (p. ej. --addons-path=... --db_host=... -r user -w pass),
#            DB_PREFIX (por defecto «iso_»).  Las bases creadas se borran al terminar si KEEP_DB no está definida.
set -u
ODOO_CMD=${ODOO_CMD:-odoo}; ODOO_ARGS=${ODOO_ARGS:-}; DB_PREFIX=${DB_PREFIX:-iso_}
ADDONS_DIR=${ADDONS_DIR:-$(cd "$(dirname "$0")/.." 2>/dev/null && pwd)/addons}
MODULES=${*:-$(cd "$ADDONS_DIR" && for d in */; do [ -f "$d/__manifest__.py" ] && echo "${d%/}"; done)}
fail=0
printf "%-28s %-12s %s\n" MÓDULO INSTALACIÓN PRUEBAS
for m in $MODULES; do
  db="${DB_PREFIX}${m}"
  $ODOO_CMD -d "$db" -i "$m" --stop-after-init $ODOO_ARGS > "/tmp/${db}.install.log" 2>&1; rc_i=$?
  err=$(grep -cE " (ERROR|CRITICAL) " "/tmp/${db}.install.log")
  $ODOO_CMD -d "$db" -u "$m" --test-enable --test-tags "/$m" --stop-after-init $ODOO_ARGS > "/tmp/${db}.test.log" 2>&1; rc_t=$?
  res=$(grep -E "tests.result" "/tmp/${db}.test.log" | sed 's/.*result: //; s/ when loading.*//')
  status_i=OK; [ $rc_i -ne 0 ] || [ "$err" -gt 0 ] && status_i="FALLA($err err)"
  status_t="$res"; [ $rc_t -ne 0 ] && status_t="FALLA: $res"
  [ "$status_i" != OK ] || [ $rc_t -ne 0 ] && fail=1
  printf "%-28s %-12s %s\n" "$m" "$status_i" "${status_t:-sin resultado}"
  [ -z "${KEEP_DB:-}" ] && dropdb "$db" 2>/dev/null
done
exit $fail
