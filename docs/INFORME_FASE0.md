# Informe Fase 0 – Integración de `l10n_pe_apisperu` y diagnóstico

Entorno de prueba: Odoo 19.0 (código fuente oficial, rama 19.0), PostgreSQL 16, Python 3.12,
base limpia sin datos demo. Se instalaron los 11 módulos juntos y se ejecutó toda la suite.

## 1. Resultado

| Prueba | Antes de corregir | Después |
|---|---|---|
| Instalación conjunta de los 11 módulos | **Falla** (`l10n_pe_sunat_consulta`) | OK |
| Pruebas de `l10n_pe_apisperu` con `l10n_pe` instalado | 3 fallos | 23/23 OK |
| Suite completa (10 módulos con pruebas) | no ejecutable | **42 pruebas, 0 fallos** |

## 2. Integración del módulo nuevo

- Copiado a `addons/l10n_pe_apisperu`. Depende solo de `base`; no hay modelos duplicados con el resto
  (`apisperu.log`, `apisperu.service`, `apisperu.lookup.wizard`). Es el único módulo que hereda `res.partner`.
- No solapa con `l10n_pe_sunat_consulta`: ese consulta la **validez de comprobantes** (CPE); `apisperu`
  consulta **DNI/RUC** de contactos.
- Añadido a `ALL_MODULES` del `Makefile` (antes de `l10n_pe_sunat_edi`).
- Añadida la clave `author` al manifiesto.
- `requests` ya está en `l10n_pe_sunat_beta/requirements.txt`, no requiere cambios en Docker.

## 3. Defectos encontrados y corregidos

| # | Dónde | Problema | Corrección |
|---|---|---|---|
| 1 | `Dockerfile` | Faltaba `FROM` y `USER root`: la imagen no se podía construir | `FROM odoo:19.0` + `USER root` |
| 2 | `l10n_pe_sunat_consulta/views/sunat_document_views.xml` | La vista usaba el campo `env`, inexistente: **el módulo no se podía instalar** | `sunat_env` |
| 3 | `l10n_pe_apisperu/models/res_partner.py` | Con `l10n_pe`, todo contacto nuevo trae el tipo `VAT` (código `0`); el módulo lo trataba como explícito y nunca detectaba DNI/RUC (falló el autocompletado, el botón y la acción masiva) | El código `0` se trata como «sin determinar» y se decide por longitud; los tipos explícitos distintos de DNI/RUC no se consultan |
| 4 | `l10n_pe_apisperu/tests/test_odoo.py` | Dos pruebas leían el historial con la misma transacción: fallaban en instalación limpia (`-i`) y podían dar falsos positivos | Lectura con cursor propio |
| 5 | `l10n_pe_apisperu/models/apisperu_service.py` | Si fallaba el registro del historial se ocultaba la causa | `exc_info=True` (no contiene el token) |

Pruebas de regresión añadidas: `test_default_vat_type_is_decided_by_length`, `test_foreign_document_type_is_not_queried`.

## 4. Hallazgos pendientes (para las Fases 1–2)

**Seguridad (prioridad alta)**
- `sunat_sol_password`, `sunat_cert_password`, `sunat_api_client_secret` y `sunat_gre_client_secret`
  **no tienen `groups=`**: cualquier usuario con lectura de `res.company` podría verlos.
  `l10n_pe_apisperu` ya lo hace bien (`groups="base.group_system"`) y es el patrón a replicar.
- `sunat_sol_password` tiene por defecto `moddatos` (clave de beta): debe quedar vacío fuera de beta.
- `.env` y `certs/beta_test.pfx` viajan dentro del zip; verificar que no se publiquen en un repositorio.

**Redundancia real (confirmada)**
- `_q`, `_sub`, `_num` repetidos en `ubl_builder`, `summary_builder` y `gre_builder`; además el bloque de
  firma `cac:Signature` (≈9 líneas) está duplicado en los tres. → módulo/archivo común de utilidades UBL.
- Los diccionarios de namespaces UBL aparecen en `soap_client`, `signer`, `ubl_builder` y `gre_builder`.
- `get_token` (OAuth2) duplicado en `consulta_client` y `gre_client`; cuatro clientes con `requests.post/get`
  sin una capa común de timeouts, reintentos y errores.
- `external_dependencies` repetidas en 5 manifiestos.
- Siete módulos extienden `res.company`; hay credenciales SUNAT repartidas (SOL, cliente API consulta,
  cliente API GRE). Conviene una sección única de configuración.
- *Corrección de lo anticipado en el prompt:* **no** hay modelos duplicados entre módulos
  (`l10n_pe_edi_stock` y `l10n_pe_reports_stock` extienden con `_inherit`, que es correcto).

**Calidad**
- `ruff`: 180 avisos; los relevantes son 83 `%` formatting, 7 `raise` sin `from`, 5 funciones que usan la
  variable del bucle, 2 imports sin uso (los 64 restantes de F401 son los `__init__.py`, normales).
- Ningún manifiesto (salvo `l10n_pe_apisperu`) tiene `author`.
- `document_series`: **sin pruebas**, y no está en `ALL_MODULES` del `Makefile` ni en el README.
- Cobertura de pruebas baja en el núcleo: `l10n_pe_sunat_beta` 40 líneas de test para 764 de código;
  `l10n_pe_sunat_edi` 22 para 610; `l10n_pe_sunat_gre` 26 para 569.

## 5. Líneas de código base (antes del refactor)

| Módulo | Python | Tests | XML |
|---|---|---|---|
| document_series | 185 | 0 | 125 |
| l10n_pe_apisperu | 482 | 271 | 145 |
| l10n_pe_edi_stock | 310 | 21 | 153 |
| l10n_pe_reports | 411 | 25 | 75 |
| l10n_pe_reports_stock | 218 | 31 | 0 |
| l10n_pe_sunat_beta | 764 | 40 | 239 |
| l10n_pe_sunat_consulta | 298 | 22 | 142 |
| l10n_pe_sunat_detraccion | 122 | 20 | 155 |
| l10n_pe_sunat_edi | 610 | 22 | 259 |
| l10n_pe_sunat_gre | 569 | 26 | 249 |

## 6. Siguiente paso (Fase 1)

1. Proteger los secretos con `groups="base.group_system"` (con prueba de acceso).
2. Extraer utilidades UBL comunes y eliminar `_q/_sub/_num` y el bloque de firma duplicados.
3. Capa HTTP/OAuth2 común para consulta y GRE.
4. Pruebas para `document_series`, y para los servicios de `beta`, `edi` y `gre`.
