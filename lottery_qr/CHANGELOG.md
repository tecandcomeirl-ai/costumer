# lottery_qr — versión 19.0.1.3.0 (Fase C: experiencia y comunicación)

## Aviso al ganador
- Correo automático al sortear y al reasignar un premio (plantilla editable «Sorteos QR: aviso al ganador»), con premio,
  código, fecha límite y enlace de validación. Se puede desactivar por campaña. Un fallo de correo nunca frena el sorteo.
- Botones «Avisar por correo» y «Avisar por WhatsApp» en el ticket ganador (el enlace usa el teléfono del cliente y,
  si no trae código de país, el de la compañía). Se registra la fecha del aviso.

## Páginas públicas
- Validación rediseñada: logo de la compañía, mensaje claro por estado, enlace a las bases.
- Nueva página de **bases del sorteo** (`/lottery/rules/<id>`): vigencia, cómo participar (generado de las reglas),
  productos, premios y condiciones adicionales (campo «Bases del sorteo», texto con formato). Solo campañas iniciadas.

## Análisis y vistas
- Indicadores por campaña: premios otorgados, reclamados, expirados, tasa de reclamo; ventas de productos
  participantes durante la campaña frente al periodo anterior de igual duración.
- Vistas pivote y gráfico de tickets, menú «Análisis», botón «Análisis» en la campaña, filtros por estado.
- Botón inteligente «Tickets de sorteo» en la orden del POS. Chatter con seguimiento en la campaña (estado, sorteo,
  reasignaciones). Descripción del premio visible.

## Correcciones
- Odoo 19 eliminó `res.partner.mobile`: se usa `phone`.
- «Usuario de Sorteos» ahora incluye el rol de usuario interno de Odoo (necesario para el chatter y para leer contactos).
- El acta lee el nombre del cliente con permisos del sistema.
- 66 pruebas automáticas.

## Migración
- `-u lottery_qr` desde 19.0.1.0.0, 19.0.1.1.0 o 19.0.1.2.0 (probado desde 1.0.0 y 1.1.0). Nueva dependencia: `mail`.

# Versión 19.0.1.2.0 (Fase B: reglas de negocio)

## Reglas de participación (por campaña)
- **Vigencia:** los tickets solo se emiten entre la fecha de inicio y la de fin (ambas inclusive), en la fecha de la venta.
- **Emisión:** un ticket por compra, o un ticket por cada monto (con tope por compra). Compra mínima. Tope de tickets
  por cliente (los que sobran salen Anulados, porque el recibo ya imprimió su código). Opción de exigir cliente.
- **Bloqueo de reglas:** una campaña iniciada ya no cambia productos, fecha de inicio ni reglas; solo fecha de fin,
  fecha de sorteo y plazo de reclamo.
- Validaciones: fin >= inicio, sorteo >= fin, monto por ticket > 0, premios con cantidad > 0.

## Devoluciones
- Una devolución anula automáticamente los tickets de la compra original que ya no corresponden (parcial o total),
  empezando por los de mayor número. Un ganador devuelto libera su premio para reasignar. Un premio ya entregado no se toca.

## Sorteo auditable
- Asistente de confirmación con advertencias (menos tickets que premios, suplentes que no alcanzan) y observaciones.
- El sorteo solo se puede ejecutar después de la fecha de fin de la campaña.
- **Suplentes** por premio. **Acta** inmutable por sorteo (usuario, fecha, participantes, huella SHA-256 de los códigos,
  resultado) con PDF imprimible. Menú «Actas de sorteo».
- **Reasignación** de premios vacantes (ganador anulado o con plazo vencido): primero el siguiente suplente; si no hay,
  un ticket participante al azar. Exige motivo y deja acta.

## Reclamo y vencimiento
- El plazo de reclamo se cuenta desde el día del sorteo (o de la reasignación). Reclamar fuera de plazo se rechaza.
- Se registra quién entregó el premio y cuándo.
- Tarea diaria: los premios no reclamados a tiempo pasan a **Expirado**.
- Botón **Cerrar campaña**; tarea diaria que cierra las campañas sorteadas sin premios pendientes y que inicia
  automáticamente las campañas marcadas «Iniciar automáticamente».

## Otros
- Multi-compañía: campaña, ticket y acta con compañía y reglas de registro; el POS solo emite tickets de su compañía.
- El recibo del POS muestra todos los códigos de la compra y aplica las mismas reglas (fechas, monto, cliente).
- El administrador de sorteos puede leer productos (necesario para configurar campañas).
- 50 pruebas automáticas.

## Migración
- Desde 19.0.1.0.0 o 19.0.1.1.0: `-u lottery_qr`. Probado desde ambas versiones.
- Campañas existentes: compañía = la actual, emisión «un ticket por compra», sin mínimo ni tope (comportamiento anterior).

## Prueba manual obligatoria (recibo del POS, JavaScript no probado en navegador)
Además de la lista de la versión 19.0.1.1.0: cobre una compra que dé 2 o más tickets (campaña «por monto») y verifique
que el recibo lista todos los códigos y que cada uno existe en Tickets Emitidos; cobre una compra bajo el mínimo y
verifique que el recibo no muestra el recuadro.

# Versión 19.0.1.1.0 (Fase A: estabilización y seguridad)

## Corrección crítica
- **Las ventas del POS fallaban al sincronizar** (`TypeError`): el módulo sobreescribía `pos.order._process_order`
  con la firma antigua de 3 argumentos; Odoo 19 la llama con 2. Ahora acepta ambas.
- Quien cobra en el POS no necesita permisos de sorteos: la emisión del ticket se hace con permisos del sistema.

## Seguridad
- Los tickets ya no se crean, modifican ni eliminan a mano (ni siquiera el administrador): solo las acciones
  Reclamar y Anular, que validan el rol. El rol Usuario ya no puede convertir un ticket en ganador.
- Código público aleatorio de 10 caracteres (ej. K7M2P-9XQ4T), único en base de datos. El correlativo LOT-000001
  queda como N.º de participación interno y ya no abre la página pública (salvo tickets antiguos, ver migración).
- Página pública: mismo mensaje para código inexistente o mal escrito; límite de 20 consultas por minuto por IP
  (respuesta 429); no muestra datos del cliente.
- Sorteo protegido contra doble ejecución simultánea (bloqueo de la campaña).
- Nuevo estado **Anulado** y asistente «Anular» con motivo (solo administrador de sorteos); no participa en el sorteo.

## Funcional
- QR generado al imprimir con la URL base vigente (ya no se guarda un adjunto por ticket).
- Un ticket por orden y campaña (restricción única); reprocesar la orden no duplica. Órdenes no pagadas y
  devoluciones no generan ticket.
- Recibo del POS reescrito para Odoo 19: el código se calcula en el POS desde el UUID de la orden y coincide con
  el ticket que el servidor crea al sincronizar. Cualquier error en el recibo se ignora (nunca rompe la venta).
- Vistas de tickets de solo lectura, con búsqueda, filtros y agrupación.

## Calidad
- `@api.model_create_multi`, mensajes traducibles con `_()`, `author` en el manifiesto, 22 pruebas automáticas.

## Migración desde 19.0.1.0.0
- Se asigna código público a los tickets existentes. Sus QR ya impresos siguen validando por el N.º antiguo
  (marca `legacy_name_lookup`). Duplicados por reprocesamiento quedan Anulados (se conserva el primero).
- Se eliminan los adjuntos de QR antiguos.

## Prueba manual obligatoria antes de producción
El recibo del POS (JavaScript) no se pudo probar en un navegador en el entorno de desarrollo:
1. Con una campaña En Curso, cobre una venta con un producto participante y verifique que el recibo muestra
   código y QR, y que el mismo código aparece luego en Sorteos QR → Tickets.
2. Cobre una venta sin producto participante: el recibo no debe mostrar el bloque de sorteo.
3. Escanee el QR con un celular y verifique la página de validación.
