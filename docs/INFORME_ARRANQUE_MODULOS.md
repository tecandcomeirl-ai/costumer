# Verificación de arranque y dependencias de los módulos

Entorno: Odoo 19.0 (código oficial) + PostgreSQL 16, **base de datos nueva y vacía por cada módulo**, instalando solo ese módulo.

## Resultado
Los 10 módulos propios se instalan por separado, **sin ningún error**, y Odoo carga automáticamente todo lo que cada uno necesita.
Además, las pruebas de cada módulo pasan **dentro de su propia base aislada** (si un módulo usara algo que no declara en
`depends`, fallaría ahí). Con los 10 instalados juntos: **239 pruebas, 0 fallos**.

| Módulo | Instalación | Módulos propios que arrastra | Pruebas aisladas |
|---|---|---|---|
| l10n_pe_apisperu | OK | (solo `base`; 15 módulos en total) | 23 |
| document_series | OK | — (account, stock, l10n_latam_invoice_document) | 13 |
| l10n_pe_sunat_beta | OK | l10n_pe | 34 |
| l10n_pe_sunat_detraccion | OK | l10n_pe, sunat_beta | 10 |
| l10n_pe_sunat_consulta | OK | l10n_pe, sunat_beta | 23 |
| l10n_pe_sunat_gre | OK | l10n_pe, sunat_beta | 24 |
| l10n_pe_reports | OK | l10n_pe, sunat_beta | 24 |
| l10n_pe_edi_stock | OK | l10n_pe, sunat_beta, sunat_gre | 16 |
| l10n_pe_sunat_edi | OK | l10n_pe, sunat_beta, consulta, gre | 64 |
| l10n_pe_reports_stock | OK | l10n_pe, sunat_beta, reports, gre, edi_stock | 8 |

Sin errores ni advertencias de los módulos en ninguna instalación. (Única advertencia: el parámetro `--without-demo=all` que usé,
que en Odoo 19 se escribe distinto; no tiene relación con los módulos.)

## Análisis estático de dependencias
Se revisaron importaciones `odoo.addons.X`, modelos heredados con `_inherit`, referencias XML y dependencias externas de Python.
**No hay dependencias sin declarar.** Las librerías externas (`lxml`, `signxml`, `cryptography`, `requests`, `num2words`,
`xlsxwriter`) se importan correctamente, y el `Dockerfile` las instala desde `requirements.txt`.

## Dependencias opcionales (por diseño)
Algunas funciones se activan solo si está instalado otro módulo; el código lo contempla y el módulo arranca igual:
- **`l10n_pe_reports` (libros PLE) sin `l10n_pe_sunat_edi`:** los comprobantes dados de baja **no se marcan como anulados** (estado 2)
  en el libro de ventas. Si se usan los libros PLE, conviene instalar también `l10n_pe_sunat_edi`.
- **`l10n_pe_edi_stock` sin `l10n_pe_sunat_edi`:** la GRE automática se crea pero no se envía sola (no existe el ajuste «Envío a SUNAT»).
- **`l10n_pe_apisperu` sin `l10n_pe`:** consulta DNI/RUC y rellena el nombre; el tipo de documento se decide por la longitud (8 = DNI, 11 = RUC).
- **`l10n_pe_reports_stock`:** la guía de remisión aceptada solo se informa como documento de traslado si `l10n_pe_sunat_gre` está
  instalado (lo está, porque `edi_stock` depende de él).

## Defectos encontrados en la verificación (ninguno en el código de producción)
Cuatro pruebas suponían que otros módulos estaban instalados y fallaban al correr aisladas; se corrigieron:
- GRE: dos pruebas ejercitaban conductor/vehículo/documento relacionado, que pertenecen a `l10n_pe_edi_stock` → reubicadas.
- `l10n_pe_edi_stock`: dos pruebas configuraban «Envío a SUNAT» (campo de `l10n_pe_sunat_edi`) → se omiten si no está.
- `l10n_pe_apisperu`: una prueba suponía los tipos de identificación de `l10n_latam` → se omite si no existen.
- `l10n_pe_sunat_edi`: pruebas de integración global (libro PLE, otras compañías) → se omiten si faltan esos módulos.

## Cambio de configuración
- `requirements.txt`: `signxml>=3.2,<5` (antes `>=3.2` sin tope; en este informe se había propuesto `>=5.4,<6`, **un error**: signxml 5.x
  rompe el arranque en Docker, ver `docs/SOLUCION_PROBLEMAS_DOCKER.md`).

## Cómo repetirlo
```bash
make check-deps         # análisis estático (rápido)
make check-isolation    # instala cada módulo por separado y ejecuta sus pruebas (dentro del contenedor)
scripts/check_isolation.sh l10n_pe_sunat_gre    # un solo módulo
```
Nota: en este entorno 5 instalaciones simultáneas saturaron la CPU; el script las hace una por una.
