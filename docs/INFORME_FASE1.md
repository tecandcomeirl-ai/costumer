# Informe Fase 1 – Seguridad y eliminación de redundancia

Entorno: Odoo 19.0 + PostgreSQL 16, base limpia, los 11 módulos instalados juntos.

## Resultado
| Métrica | Fase 0 | Fase 1 |
|---|---|---|
| Pruebas | 42 | **71** (0 fallos) |
| Cobertura total (líneas) | – | 61 % |
| Funciones auxiliares UBL duplicadas (`_q`, `_sub`, `_num`) | 9 definiciones en 3 archivos | 0 (1 módulo común) |
| Bloques `cac:Signature` duplicados | 3 | 1 |
| Lógica de token OAuth2 duplicada | 2 | 1 |
| Secretos legibles por cualquier usuario | 5 campos | 0 |
| Avisos ruff relevantes (B904, F401) | 9 | 0 |

## Cambios
1. **Seguridad.** `sunat_sol_password`, `sunat_cert`, `sunat_cert_password`, `sunat_api_client_secret` y
   `sunat_gre_client_secret` pasan a `groups="base.group_system"`. Los 6 puntos de lectura (envío de
   comprobantes, resúmenes, GRE, token de consulta y de GRE) usan `sudo()` interno, de modo que contabilidad y
   almacén siguen enviando a SUNAT sin poder ver las claves. Pruebas: un usuario normal recibe `AccessError`
   al leerlas y aun así obtiene las credenciales de envío. Probado con mutación (quitar el grupo hace fallar 2 pruebas).
2. **UBL común** (`xml_common.py`): los tres generadores lo usan. Red de seguridad: se guardó el XML de factura,
   boleta, nota de crédito, resumen diario, baja y GRE antes del refactor; el resultado fue **idéntico byte a byte (6/6)**.
   Quedó como prueba permanente (`l10n_pe_sunat_edi/tests/test_xml_golden.py`, referencias en `tests/golden/`);
   probada con mutación (cambiar `SignSUNAT` la hace fallar).
3. **OAuth común** (`oauth.py`): cada API conserva su excepción (`GreError`, `ConsultaError`).
4. **`document_series`**: 13 pruebas nuevas (correlativos sin saltos, número inicial, unicidad, renombrado,
   borrado, asignación al publicar, serie por diario, permisos). Cobertura 91 %.

## Cobertura por módulo (líneas)
document_series 91 % · l10n_pe_apisperu 84 % · detracción 77 % · beta 69 % · GRE 58 % · edi_stock 56 % ·
consulta 54 % · edi 50 % · reports_stock 43 % · reports 42 %.
Puntos más débiles en `services/`: `signer` 40 %, `soap_client` 47 %, `gre_client` 53 %, `consulta_client` 61 %.

## Pendiente / decisiones para ti
- **Clave SOL por defecto `moddatos`**: es la clave de pruebas de SUNAT. No la cambié porque el entorno beta la
  necesita; recomiendo vaciarla en producción (Fase 2: validar que no se pueda enviar a producción con ella).
- **Credenciales en `res.company`**: siguen repartidas en 3 módulos; unificarlas en una sola sección de configuración
  requiere migración de datos, por eso queda para la Fase 2.
- **Los clientes SOAP (`soap_client`) y REST** aún no comparten manejo de timeouts/reintentos.
- Falsos positivos de ruff B023 (lambdas consumidas en el mismo ciclo): no se tocan.

## Siguiente (Fase 2/3)
Pruebas de `signer`, `soap_client`, `gre_client`; subir cobertura de `services/` a ≥ 80 %; reportes PLE; validación
de entorno producción; optimización de consultas (N+1) y `__manifest__.py` (author, external_dependencies).
