# Informe Fase 4 – Validación de punta a punta e interfaz

Entorno: Odoo 19.0 + PostgreSQL 16. Verificado con instalación desde cero de los 11 módulos ejecutando las pruebas durante la instalación.

## Resultado
| Métrica | Fase 3 | Fase 4 |
|---|---|---|
| Pruebas (instalación limpia) | 209 | **238**, 0 fallos |
| Cobertura total | 92 % | **94 %** (todos los módulos ≥ 84 %) |

## Qué se pudo validar y qué NO (importante)
**No se validó contra el ambiente beta real de SUNAT**: desde este entorno no hay conectividad con SUNAT y no dispongo de
credenciales. En su lugar se construyó un **servidor SUNAT simulado** (`l10n_pe_sunat_beta/tests/fake_sunat.py`) que corre en
localhost con HTTP real y aplica reglas parecidas a las de SUNAT: usuario/clave SOL, nombre del archivo, ZIP con un solo XML,
**firma digital verificada criptográficamente**, ID del XML = nombre de archivo, suma de líneas, base + IGV = total, IGV = 18 %,
duplicados (1033), bajas de comprobantes inexistentes, tokens OAuth de los dos servicios REST y tickets con estado «en proceso».

Límites: no es SUNAT, no valida contra los XSD oficiales UBL 2.1 y los códigos `SIMxx` son propios del simulador (solo 0102 y
1033 imitan a SUNAT). Detecta errores de integración propios; **no certifica** que SUNAT acepte. Eso lo cubre la guía
`docs/GUIA_PRUEBAS_BETA.md` con credenciales reales (sección «Pendiente»).

## Escenarios de punta a punta (todos pasan)
Factura (firmada, validada y aceptada; reenvío bloqueado) · nota de crédito · boleta individual · **impuestos mixtos
(gravado + exonerado) y descuento** (aritmética consistente) · documento alterado → rechazo con CDR · clave SOL incorrecta y reintento
· servidor caído y recuperación · archivo duplicado (1033) · límite de reintentos · **20 comprobantes en lote** (cada firma distinta)
· resumen diario con ticket «en proceso» y cron de consulta · boleta ya informada no se resume de nuevo · baja de factura →
consulta «anulado» → libro PLE 14.1 con importes en cero y estado 2 · baja de comprobante inexistente rechazada y sin marcar ·
consulta de validez (existente / inexistente) · recuperación de CDR en producción · GRE con ticket pendiente · GRE con credenciales
erróneas y reintento · representación impresa (HTML).

## Interfaz y seguridad
- Todas las vistas de los 11 módulos compilan; los botones llaman a métodos existentes; las acciones y menús resuelven; todo
  modelo persistente tiene permisos; los **secretos no aparecen** en la vista ni en `fields_get` de un usuario no administrador.
- **Hallazgo de seguridad corregido (alto): faltaban reglas multicompañía en 8 modelos** (documentos SUNAT, resúmenes, guías,
  libros PLE, conductores, vehículos e historiales). En una base con varias empresas, un usuario de una podía ver los comprobantes
  y guías de otra. La prueba genérica falló antes de añadir las reglas y pasa después; otra prueba comprueba el aislamiento real.
- No se probó la interfaz en un navegador (no hay Chrome en el entorno): no hay «tours» de clics; la validación es estructural.

## Representación impresa (PDF)
Se generó un PDF real con `wkhtmltopdf` (`docs/muestra_representacion_impresa.pdf`): contiene tipo de documento, RUC y número,
cliente, ítems, importes, leyenda en letras y hash. Pero esta muestra tiene limitaciones **del entorno**, no del módulo:
- Falta el encabezado con los datos del emisor: el `wkhtmltopdf` de este entorno no es la versión con parche de Qt y descarta
  el encabezado (los datos sí están en el HTML y la prueba lo comprueba). Debe verificarse en la imagen Docker oficial.
- El QR sale roto porque la imagen la sirve el servidor web de Odoo, que aquí no estaba corriendo.
- Las fechas salen `mm/dd/aaaa` porque la base de prueba solo tiene inglés (EE. UU.). **Para Perú hay que activar
  «Español (PE)» y usarlo como idioma de usuarios y clientes** para obtener `dd/mm/aaaa` (ya está en el manual de uso por escribir).
- La generación de PDF no es posible dentro de las pruebas automáticas de Odoo; se verificó aparte.

## Otros cambios
- `seed_beta.py` ahora crea las series F001, B001, FC01, BC01, FD01, T001 (probado dos veces: idempotente).
- La guía de pruebas beta y el README tenían un comando de instalación que omitía `l10n_pe_apisperu`, `document_series` y los
  reportes: corregido.

## Pendiente
1. **Validación contra SUNAT beta real** (requiere credenciales y conexión): seguir `docs/GUIA_PRUEBAS_BETA.md` (casos CP-01 a CP-…),
   registrar resultados con su plantilla (sección 7) y usar los criterios de la sección 9 antes de producción.
2. Comprobar en la imagen Docker oficial: PDF con encabezado y QR, idioma es_PE, `docker compose up` (no hay Docker aquí).
3. Aún sin pruebas del generador de XML para exportación y operaciones gratuitas (beta 88 %).
4. **Fase 5: manual de usuario y manual técnico.**
