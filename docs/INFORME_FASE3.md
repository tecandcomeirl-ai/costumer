# Informe Fase 3 – Pruebas de reportes, flujos EDI/GRE y consulta

Entorno: Odoo 19.0 + PostgreSQL 16. Verificado con **instalación desde cero** de los 11 módulos ejecutando las pruebas
durante la instalación, y con actualización sobre una base existente.

## Resultado
| Métrica | Fase 2 | Fase 3 |
|---|---|---|
| Pruebas (instalación limpia) | 108 | **209**, 0 fallos |
| Cobertura total | 66 % | **92 %** |

| Módulo | Fase 2 | Fase 3 |
|---|---|---|
| l10n_pe_reports (PLE 14.1/8.1/5.1/5.3) | 42 % | 95 % |
| l10n_pe_reports_stock (12.1/13.1) | 43 % | 97 % |
| l10n_pe_sunat_edi | 51 % | 97 % |
| l10n_pe_sunat_gre | 66 % | 97 % |
| l10n_pe_edi_stock | 61 % | 97 % |
| l10n_pe_sunat_consulta | 64 % | 99 % |
| l10n_pe_sunat_detraccion | 77 % | 100 % |
| l10n_pe_sunat_beta | 79 % | 81 % |
| l10n_pe_apisperu | 84 % | 84 % |
| document_series | 91 % | 94 % |

## Qué se prueba ahora
- **PLE:** cada línea termina en `|` y tiene exactamente tantos campos como etiquetas del layout; importes y signos de facturas,
  boletas, notas de crédito y anulados; cliente sin documento; omitidos con aviso; filtro por periodo; compras con y sin IGV;
  el diario 5.1 **cuadra (debe = haber) y contiene todas las líneas**; dato estructurado según SIRE; plan contable sin duplicados;
  nombres de archivo, xlsx, codificación cp1252 con tildes, RUC inválido, año bisiesto.
- **Inventario valorizado/físico:** saldo inicial de un mes anterior, entradas, salidas (en negativo), saldo corrido, traslados
  internos ignorados, tipo de operación y documento de traslado (GRE aceptada).
- **Resumen diario y bajas:** aceptado / en proceso / rechazado (por CDR y por estado 99) / errores / producción bloqueada con
  credenciales de pruebas / división en lotes / pendientes / crons / baja de factura (RA) y de boleta (RC condición 3).
- **Facturación EDI:** cuándo un comprobante es enviable, envío al publicar, que un error de envío nunca rompe la contabilidad,
  enrutamiento de boletas al resumen, cron de reintentos, QR y leyenda, hash, correo con PDF+XML+CDR.
- **GRE:** número consecutivo, estados, errores, validación de todos los datos obligatorios, desde inventario, y GRE automática
  al validar (incompleta → queda en borrador y avisa en el chatter, sin bloquear el inventario).
- **Detracciones, consulta de comprobantes y recuperación de CDR en producción.**

## Hallazgos
**Corregidos**
1. **Pruebas golden dependientes de la fecha**: el XML de la factura incluía el vencimiento = hoy y el de la GRE la fecha de
   traslado = hoy; las referencias se habrían roto al día siguiente (me ocurrió con el cambio de día durante la fase). Fijado.
2. **Redundancia de unidades de medida**: la guía mantenía su propia tabla (`UOM_MAP`) e ignoraba el código SUNAT que
   `l10n_pe_edi_stock` guarda en cada unidad. Ahora lo usa y conserva la tabla como respaldo. Al hacerlo introduje un error
   (`super()` dentro de un `staticmethod`) que una prueba detectó antes de entregar.
3. `except (ConsultaError, Exception)` redundante en consulta de comprobantes.

**Para tu decisión (no los cambié: son decisiones funcionales)**
- **Libro 8.1 de compras:** solo incluye comprobantes cuya fecha de emisión cae en el periodo. El código prevé los estados
  «6/7» (comprobantes de periodos anteriores registrados tarde), pero esa rama **nunca se ejecuta**. Si necesitan declarar
  compras de meses anteriores, hay que ampliar la búsqueda por fecha contable.
- **`ple_sire` viene activado por defecto**: los libros 14.1/8.1 incluyen la nota SIRE y el diario 5.1 no informa el dato estructurado.
- La descripción de los bienes en la GRE incluye el código entre corchetes (`[CH1] Caja…`) además del campo de código.
- Un comprobante de venta creado después de renombrar otro hereda el formato del anterior (comportamiento de Odoo);
  conviene usar siempre series de `document_series` para no mezclar numeraciones.

## Pendiente
- `l10n_pe_sunat_beta` (81 %): faltan caminos de `ubl_builder` poco comunes (descuentos globales, gratuitas, exportación).
- No hay pruebas de interfaz (vistas, botones, traducciones es_PE) ni validación contra el ambiente beta real de SUNAT:
  es la **Fase 4**, y la última pieza del prompt es el **manual de uso (Fase 5)**.
