---
title: "Grass Sintético — Manual de usuario"
subtitle: "Módulo grass_management · Odoo 19 · versión 19.0.1.5.0"
lang: es
---

# 1. Qué hace el sistema

Grass Sintético administra un complejo de canchas: reservas, control del tiempo de juego, cobros, venta de golosinas con inventario, caja diaria, reportes y auditoría. Todo se opera desde el menú **Grass Sintético**.

Cada persona ve solo lo que su rol permite. Los roles se acumulan: cada uno incluye lo del anterior.

| Rol | Qué puede hacer |
|---|---|
| **Operador** | Ver el panel de canchas, la disponibilidad y las reservas; iniciar, pausar, extender y finalizar juegos. |
| **Recepcionista** | Lo anterior, más crear y editar reservas y clientes, y registrar cobros de reservas. |
| **Cajero** | Lo anterior, más punto de venta, ventas, caja, movimientos de caja y productos. |
| **Supervisor** | Lo anterior, más dashboard, reportes, anulaciones, cambio de situación de canchas y autorización de precios, descuentos y prórrogas. |
| **Administrador** | Lo anterior, más canchas, tarifas, métodos de pago, categorías y la bitácora de auditoría. |

> **Ajustes.** El menú *Configuración → Ajustes* modifica datos de la compañía, por eso además del rol Administrador de Grass requiere ser administrador de Odoo.

# 2. Puesta en marcha (administrador)

1. **Ajustes** (*Configuración → Ajustes*, sección Grass): zona horaria, hora de apertura y cierre, tiempo mínimo de alquiler, incremento facturable, tolerancia, alerta de finalización, descuento de pausas, impuesto, almacén de golosinas, venta sin stock, descuento máximo del cajero y la opción **Exigir caja abierta para cobrar** (recomendada).
2. **Canchas**: nombre, código, capacidad y precios por hora, media hora y minuto extra.
3. **Tarifas**: reglas por horario o día (por ejemplo, tarifa nocturna).
4. **Métodos de pago**: Efectivo, Yape, Plin, transferencia y tarjeta vienen creados. Los que requieren número de operación lo piden al cobrar y no permiten repetirlo.
5. **Productos e inventario**: marque cada producto como vendible, defina su stock mínimo y cargue existencias con un ajuste de inventario estándar.
6. **Usuarios**: en *Ajustes → Usuarios y compañías*, asigne a cada persona un solo rol de Grass.

# 3. Operación diaria

## 3.1 Abrir la caja (cajero)

*Caja → Nuevo*: indique el saldo inicial y guarde. Mientras no haya caja abierta no se pueden registrar cobros ni ventas (si la opción está activa). Solo puede haber una caja abierta por compañía.

## 3.2 Reservar (recepción)

1. *Reservas → Nuevo*: cliente, cancha, fecha y hora, duración. El precio se calcula solo con la tarifa vigente.
2. El sistema impide cruces de horario en la misma cancha y reservas fuera del horario de atención.
3. Estados: **Cotización → Reservada → Confirmada → En juego → Finalizada**. También **Cancelada** y **No asistió**.
4. *Disponibilidad* muestra las canchas libres por franja.

## 3.3 Cobrar una reserva

En la reserva, botón **Registrar pago**: elija monto, método y, si corresponde, el número de operación. Una vez cobrado el adelanto, use el botón **Confirmar** para pasar la reserva a Confirmada. Puede pagar en partes y con varios métodos; el saldo se actualiza solo. Cada cobro genera un comprobante imprimible.

## 3.4 Controlar el juego (operador)

En el **Panel de canchas** cada cancha muestra su situación: Disponible, Reservada, En juego, Tiempo cumplido o Mantenimiento.

- **Iniciar juego**: desde 30 minutos antes de la hora reservada. Un supervisor puede iniciar sin esa restricción.
- **Pausar / Reanudar**: el tiempo en pausa puede descontarse según los ajustes.
- **Agregar tiempo**: suma minutos cobrables a la reserva.
- **Prórroga**: da minutos de tolerancia. Una prórroga por encima del límite solo la autoriza un supervisor y queda en la bitácora.
- **Finalizar**: calcula el tiempo jugado, el exceso (con tolerancia e incremento facturable) y el saldo por cobrar.

El sistema avisa cuando el tiempo se cumple y cuando el juego en curso se cruza con la siguiente reserva.

## 3.5 Vender golosinas (cajero)

*Punto de venta* (o *Ventas → Nuevo*): agregue productos, elija el método de pago y confirme. Descuenta stock automáticamente. Si el producto no tiene stock, no se vende, salvo que el ajuste lo permita. Una venta puede cargarse a una reserva en lugar de cobrarse al momento.

El cajero puede dar descuentos hasta el máximo configurado; un descuento mayor o un precio distinto al de lista requiere supervisor.

## 3.6 Movimientos de caja

*Movimientos de caja*: registre ingresos (otros ingresos) y egresos (compras, servicios, personal, devoluciones) con concepto e importe. Se suman al arqueo.

## 3.7 Cerrar la caja (cajero)

En la caja abierta, botón **Cerrar caja**: cuente el efectivo por denominación. El sistema muestra el efectivo esperado (saldo inicial + efectivo cobrado + ingresos − egresos) y la diferencia. Si hay diferencia, el motivo es obligatorio. Una caja cerrada no puede reabrirse ni modificarse.

# 4. Anulaciones (supervisor)

Solo el supervisor anula pagos, ventas y movimientos de caja, siempre con motivo:

- **Pago**: el saldo de la reserva vuelve a pendiente.
- **Venta**: revierte el stock con una devolución de inventario y anula sus pagos.
- **Movimiento de caja**.
- **Reserva**: cancelar una reserva *confirmada*, marcar **No asistió** o reabrirla como cotización. Las cotizaciones y reservas aún no confirmadas las puede cancelar recepción.

Los registros anulados no se borran: quedan marcados, con quién y cuándo.

# 5. Dashboard y reportes (supervisor)

El **Dashboard** muestra canchas por situación, ingresos y ventas del día, juegos activos y gráficos de los últimos días.

*Reportes* ofrece diez reportes con filtros por periodo, cancha y usuario, que se pueden **imprimir en PDF** o **exportar a Excel**:

1. Reservas · 2. Horas alquiladas · 3. Tiempo adicional · 4. Ingresos por cancha · 5. Ventas de productos · 6. Productos más vendidos · 7. Inventario · 8. Caja diaria · 9. Pagos pendientes · 10. Ingresos y egresos.

El reporte de *Ingresos por cancha* incluye una fila "Ventas de productos (sin cancha)" para las ventas directas, de modo que su total coincide con lo cobrado.

# 6. Seguridad y auditoría

## 6.1 Qué protege el sistema

- Los permisos se validan **en el servidor**, no solo ocultando botones: aunque alguien intente invocar una acción sin permiso, es rechazada.
- Los menús y los reportes dependen del rol. Los usuarios de portal o público no tienen acceso.
- Cada compañía solo ve sus propios datos.
- Pagos, eventos de juego y la bitácora son **inmutables**: no se editan ni se borran.
- Los horarios de atención y los cruces de reservas se validan para todos los usuarios no administradores.

## 6.2 Bitácora de auditoría (administrador)

*Configuración → Bitácora de auditoría* registra, con usuario, fecha y detalle: anulaciones de pagos, ventas, movimientos y reservas; apertura y cierre de caja (con esperado, contado y diferencia); cambios de situación de cancha; reservas marcadas No asistió o reabiertas; autorizaciones de precio, descuento o prórroga; impresión y exportación de reportes; y cambios en los ajustes de Grass. Se filtra por usuario, tipo de evento y día. Nadie puede modificarla ni borrarla.

## 6.3 Recomendaciones

- Un usuario por persona; nunca compartir contraseñas.
- Dar el rol mínimo necesario. Reservar Supervisor y Administrador a pocas personas.
- Revisar la bitácora cada semana, filtrando *Anulaciones* y *Autorizaciones*.
- Mantener activada **Exigir caja abierta para cobrar**.
- Activar en Odoo una política de contraseñas y la autenticación de dos factores para supervisores y administradores.

# 7. Datos de demostración

Si instaló con datos de demostración encontrará 3 canchas, productos, clientes, 6 días de historial con cajas cerradas, una caja abierta, un juego en curso y ventas del día. Se crean estos usuarios, todos con la contraseña `grass1234`:

| Usuario | Rol |
|---|---|
| grass_operador | Operador |
| grass_recepcion | Recepcionista |
| grass_cajero | Cajero |
| grass_supervisor | Supervisor |
| grass_admin | Administrador |

**No instale los datos de demostración en producción.**

# 8. Problemas frecuentes

| Mensaje o síntoma | Causa y solución |
|---|---|
| "Debe abrir una caja" | No hay caja abierta. El cajero abre una en *Caja*. |
| "Fuera del horario de atención" | La reserva excede la apertura o cierre configurados. |
| "Ya existe una reserva" | La cancha está ocupada en ese horario; elija otra franja o cancha. |
| "El número de operación ya fue registrado" | Esa operación Yape/Plin/transferencia ya se cobró. |
| "Aún es temprano" al iniciar | Faltan más de 30 minutos. Espere o pida a un supervisor. |
| No veo un menú | Su rol no lo incluye; pídalo al administrador. |
| No aparece *Ajustes* | Requiere ser administrador de Odoo además del rol Grass. |
