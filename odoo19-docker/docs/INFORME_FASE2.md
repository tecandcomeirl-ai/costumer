# Informe Fase 2 – Robustez, seguridad en producción y pruebas de servicios

Entorno: Odoo 19.0 + PostgreSQL 16. Verificado con **instalación desde cero** de los 11 módulos ejecutando las
pruebas durante la instalación, y con actualización sobre una base existente.

## Resultado
| Métrica | Fase 1 | Fase 2 |
|---|---|---|
| Pruebas | 71 | **108** (0 fallos, instalación limpia y actualización) |
| Cobertura total | 61 % | 66 % |
| Cobertura de `services/` | `signer` 40 %, `soap_client` 47 %, `gre_client` 53 %, `consulta_client` 61 % | todos ≥ 86 % (los 4 anteriores, 100 %) |

## Defectos reales encontrados y corregidos
| # | Gravedad | Problema | Evidencia | Corrección |
|---|---|---|---|---|
| 1 | **Crítica** | La firma XMLDSig falla con `signxml` ≥ 4 (`reference_uri=""` se convierte en `"#"`). `requirements.txt` pide `signxml>=3.2` sin tope: una imagen nueva **no puede firmar ni un comprobante**. Ninguna prueba ejercitaba la firma. | Prueba de firma falló con «Unable to resolve reference URI: #» | Se firma sin `reference_uri` (resulta `<Reference URI="">`, lo que exige SUNAT); prueba verifica la firma con la clave pública, que lleva `Id=SignSUNAT` y que un documento alterado no verifica |
| 2 | Alta | Correlativo de resúmenes/bajas por conteo: se repite al borrar uno o al crear varios a la vez; identificador duplicado ante SUNAT | 3 de 4 pruebas nuevas fallaron con el código anterior | Último + 1 asignado antes de insertar + restricción única en BD |
| 3 | Alta | Se podía enviar a **producción** con usuario/clave de pruebas (MODDATOS/moddatos) | Prueba nueva | `_sunat_sol_credentials()` lo bloquea (también en GRE, según su ambiente) |
| 4 | Media | Un corte de red, timeout o respuesta HTML de SUNAT (502) llegaba como excepción cruda / `XMLSyntaxError` | Pruebas con simulación de red | Errores propios con mensaje claro y causa encadenada |
| 5 | Media | `sendBill`/`sendSummary` sin CDR/ticket fallaban con `TypeError` al decodificar `None` | Prueba | Error explícito (`SIN_CDR`, `SIN_TICKET`) |
| 6 | Baja | `parse_cdr` sin XML dentro del ZIP: `StopIteration` | Prueba | Error explícito (`CDR_INVALIDO`) |
| 7 | Baja | Envío masivo: una consulta por comprobante | Revisión | Una consulta para todo el lote |

Aclaración: mi primera versión del arreglo #2 modificaba los datos del llamador; una prueba que ya existía lo detectó y lo corregí.

## Redundancia eliminada en esta fase
- Armado de «RUC + usuario SOL» + clave: 4 copias → 1 método (`_sunat_sol_credentials`).
- Manejo de errores de red de los clientes REST: ahora uniforme (`_request` en GRE, `on_network_error` en OAuth).

## Cobertura por módulo (instalación limpia)
document_series 91 % · apisperu 84 % · beta 79 % · detracción 77 % · GRE 66 % · consulta 64 % · edi_stock 61 % ·
edi 51 % · reports_stock 43 % · reports (PLE) 42 %.

## Pendiente
- **Reportes PLE (42 %) y `l10n_pe_sunat_edi` (51 %)** son los menos probados: es el foco de la Fase 3 (formato de líneas,
  totales, nombre de archivo, flujos de baja y resumen).
- `signxml` sigue sin tope de versión; el código funciona con la 5.x probada aquí. Con la 3.x/4.x no lo he probado: conviene fijar
  una versión probada en `requirements.txt`.
- Unificar las credenciales repartidas en `res.company` (requiere migración).
- La restricción única del correlativo falla al actualizar una base que ya tenga resúmenes duplicados: revisar antes de actualizar en producción.
