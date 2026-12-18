# Changelog

## [Verificación de arranque] – 2026-12-18
### Corregido (crítico)
- `requirements.txt`: `signxml` sin tope instalaba `cryptography` ≥ 43 y **Odoo no arrancaba** (conflicto con pyOpenSSL).
  Ahora `signxml==3.2.2` y `cryptography>=41,<43`.
- `docker-compose.yml`: `config/odoo.conf` no se montaba en el contenedor; `admin_passwd`, `workers` y límites se ignoraban.
### Cambiado
- `l10n_pe_apisperu` 19.0.1.1.0: grupo «Consulta DNI/RUC», caché, estado SUNAT del RUC, onchange solo Perú, contador mensual en UTC.
- README: la lista de instalación incluye `l10n_pe_apisperu` y `document_series`.

## [Fase 2] – 2026-12-18
### Corregido (crítico)
- `signer`: la firma digital **fallaba con signxml ≥ 4** («Unable to resolve reference URI: #»); `requirements.txt` no
  fija tope, así que una imagen Docker nueva no podía firmar ningún comprobante. Ahora se firma con `<Reference URI="">`.
- `sunat.summary`: el correlativo del resumen/baja se calculaba **contando**; se repetía al borrar un resumen o al crear
  varios a la vez (SUNAT exige identificador único). Ahora usa el último + 1 y hay restricción única en base de datos.
### Añadido
- `res.company._sunat_sol_credentials()`: arma usuario/clave SOL en un solo lugar (antes en 4) y **bloquea el envío a
  producción con las credenciales de pruebas** (MODDATOS / moddatos). La GRE se valida según su propio ambiente.
- Errores de red, respuestas no XML/JSON y respuestas sin CDR/ticket ahora son errores propios y claros
  (`SunatError`, `GreError`, `ConsultaError`) con la causa original encadenada; antes salían como excepciones crudas.
- 46 pruebas nuevas (suite: 71 → 108): firma verificada criptográficamente, `soap_client`, `gre_client`,
  `consulta_client`, credenciales SOL, correlativos de resúmenes.
### Cambiado
- Envío masivo (`action_send_sunat`): una consulta para todos los comprobantes en vez de una por comprobante.
- `author` en los 10 manifiestos.

## [Fase 1] – 2026-12-18
### Añadido
- Módulo `l10n_pe_apisperu` (consulta DNI/RUC vía APIsPERU) integrado al proyecto.
- `l10n_pe_sunat_beta/services/xml_common.py`: utilidades UBL comunes (namespaces, `sub`, `qname`, `fmt_amount`, `add_signature_reference`).
- `l10n_pe_sunat_beta/services/oauth.py`: obtención de token OAuth2 común (consulta CPE y GRE).
- Pruebas: golden XML (6 documentos), `xml_common`, OAuth, seguridad de secretos, `document_series` (13).
  Total de la suite: 42 → 71 pruebas.
### Cambiado
- Los generadores `ubl_builder`, `summary_builder` y `gre_builder` usan `xml_common` (XML idéntico byte a byte).
- Clientes `consulta_client` y `gre_client` usan `oauth.fetch_access_token` (mismos tipos de error).
- Clave SOL, certificado, clave del certificado y `client_secret` (consulta y GRE) solo visibles/editables por administradores
  (`groups="base.group_system"`); el envío a SUNAT accede con `sudo()` interno.
- `raise ... from e` en 8 puntos (se conserva la causa original en el log).
### Corregido
- `Dockerfile` sin `FROM`.
- `l10n_pe_sunat_consulta`: vista con campo inexistente (`env`) impedía instalar el módulo.
- `l10n_pe_apisperu`: con `l10n_pe` el tipo por defecto «VAT» (código 0) impedía detectar DNI/RUC.
- `Makefile`: `document_series` y `l10n_pe_apisperu` faltaban en `ALL_MODULES`.
