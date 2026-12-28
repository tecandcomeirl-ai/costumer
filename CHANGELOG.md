# Changelog

## [Solo grass_management y l10n_pe_apisperu] – 2026-12-28
- Eliminados los demás módulos y sus dependencias (SUNAT, certificado de prueba, librerías de `vendor/`, documentos).
- Se usa la imagen oficial `odoo:19.0`, sin Dockerfile propio.
- Makefile, README y `verify_server.py` ajustados a los 2 módulos.

## [Verificación de carga] – 2026-12-28
### Añadido
- `scripts/verify_server.py` (`make verify`): comprueba contra un Odoo en marcha que los módulos cargan: salud, login, autenticación,
  módulos instalados, modelos y vistas, acciones, menús y paquetes JS/CSS del cliente web. Sale con código 1 si algo falla.
### Corregido
- `config/odoo.conf`: `http_interface = 0.0.0.0` explícito (quita la advertencia «missing --http-interface»).
- Prueba del bloqueo de producción: silencia el log esperado, de modo que un log de instalación limpio tiene 0 errores.
### Verificado (sobre el zip entregado, descomprimido en una carpeta limpia)
- 132 archivos Python compilan; 51 XML válidos; todos los archivos de los manifiestos existen; sin dependencias sin declarar.
- Instalación limpia de los 11 módulos: 239 pruebas, 0 fallos. Servidor Odoo real arrancado con la configuración del proyecto:
  10 comprobaciones de `verify_server.py` en verde y 0 errores en su log.

## [Corrección de arranque en Docker] – 2026-12-24
### Corregido (crítico)
- **Odoo no arrancaba en Docker** (`module 'lib' has no attribute 'GEN_EMAIL'`): el `pip install` del Dockerfile actualizaba
  `cryptography` (por `signxml` 5.x) y rompía el `pyOpenSSL` del sistema. Ahora el Dockerfile congela las librerías del sistema,
  `requirements.txt` limita `signxml>=3.2,<5` (pip elige la versión compatible con la imagen) y el build comprueba que todo se importa.
- Healthcheck de PostgreSQL: usa `-d postgres` (evita `FATAL: database "odoo" does not exist` en el log).
### Añadido
- `vendor/wheels`: signxml 3.2.2/4.0.5/4.5.1, num2words, docopt y certifi; la imagen se construye sin descargar nada de PyPI.
- `scripts/diagnose_docker.sh` (`make diagnose`), `make build`, `make build-offline`, `make check-image`.
- `docs/SOLUCION_PROBLEMAS_DOCKER.md`.
### Verificado
- Dockerfile simulado en 3 combinaciones de versiones del sistema (cryptography 41 / 42 / 43): instalación sin internet, firma real
  verificada y alteración detectada. Suite completa de Odoo con signxml 3.2.2: 239 pruebas, 0 fallos.
- **No** se pudo construir la imagen real (no hay Docker en el entorno de desarrollo).

## [Verificación de arranque] – 2026-12-23
### Añadido
- `scripts/check_dependencies.py` (`make check-deps`): detecta módulos que usan algo de otro módulo sin declararlo en `depends`.
- `scripts/check_isolation.sh` (`make check-isolation`): instala cada módulo por separado en una base nueva y ejecuta sus pruebas.
### Verificado
- Los 10 módulos se instalan por separado, sin errores, cargando solo sus dependencias; y sus pruebas pasan aisladas.
### Cambiado
- `requirements.txt`: `signxml>=5.4,<6` (antes `>=3.2` sin tope; la firma falla con las versiones 4+ si se usa el modo anterior).
- Las pruebas que ejercitan funciones de otro módulo se omiten cuando ese módulo no está instalado (antes fallaban o estaban
  en el módulo equivocado): conductor/vehículo/documento relacionado pasan a `l10n_pe_edi_stock`.

## [Fase 4] – 2026-12-20
### Seguridad (corregido)
- **Aislamiento entre compañías:** 8 modelos con `company_id` no tenían regla de registro multicompañía (documentos SUNAT,
  resúmenes/bajas, guías, libros PLE, conductores, vehículos y los historiales de consulta). Un usuario de una compañía podía
  ver los datos de otra. Añadidas las reglas en `security/security.xml` de cada módulo.
### Añadido
- Servidor SUNAT simulado (`l10n_pe_sunat_beta/tests/fake_sunat.py`, HTTP real en localhost) y 18 pruebas de punta a punta
  que recorren XML → firma → ZIP → SOAP/REST → CDR: factura, boleta, notas, impuestos mixtos y descuento, rechazo por firma
  alterada, clave SOL incorrecta y reintento, servidor caído, duplicados, límite de reintentos, 20 comprobantes en lote,
  resumen diario con ticket pendiente, baja, consulta de validez y CDR, GRE.
- Prueba de integridad de interfaz de los 11 módulos (vistas, botones, acciones, menús, permisos, secretos ocultos).
- `seed_beta.py` crea las series F001, B001, FC01, BC01, FD01 y T001 (idempotente).
### Corregido
- Guía de pruebas beta y README: el comando de instalación omitía `l10n_pe_apisperu`, `document_series` y los reportes.
- Suite: 209 → 238 pruebas; cobertura 92 % → 94 %.

## [Fase 3] – 2026-12-19
### Añadido
- Pruebas de los libros PLE 14.1, 8.1, 5.1 y 5.3 (formato de línea, nº de campos = etiquetas, el diario cuadra, signos de
  notas de crédito, anulados, SIRE, periodos, codificación cp1252), de los libros de inventario 12.1/13.1 con movimientos
  reales de almacén, del flujo completo de resumen diario y bajas (aceptado, en proceso, rechazado, errores, producción,
  lotes, crons), de la integración EDI con facturas y correo, del envío de GRE y de la GRE automática al validar inventario,
  de detracciones y de consulta de comprobantes/CDR. Suite: 108 → 209 pruebas; cobertura 66 % → 92 %.
- `l10n_pe_sunat_beta/tests/common.py`: fixture reutilizable (compañía, IGV, clientes, comprobantes, certificado y CDR de prueba).
### Corregido
- Las pruebas golden de XML dependían de la fecha de hoy (vencimiento de la factura y fecha de traslado de la GRE): se rompían
  al cambiar el día. Ahora las fechas se fijan en el fixture.
### Cambiado
- Unidad de medida de la GRE: ahora usa el código SUNAT guardado en la unidad (`l10n_pe_edi_stock`) con la tabla por nombre
  como respaldo; antes la guía ignoraba ese código y mantenía una segunda tabla.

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
