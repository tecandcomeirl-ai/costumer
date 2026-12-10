# Cambios — versión 19.0.1.5.0 (módulo completo, Fases 1-10)

## Fase 8 — Dashboard y reportes (integrada)
## Fase 9 — Seguridad y permisos
- Bitácora de auditoría inmutable (solo administrador) para anulaciones, caja, situación de canchas, autorizaciones, reportes y ajustes.
- Rol de supervisor exigido en el servidor para reportes y exportaciones.
- Permisos explícitos para los 7 asistentes (requeridos por Odoo 19).
- Horario de atención validado en create/write (las restricciones de Odoo 19 corren como superusuario).
- Aviso claro ante N.º de operación duplicado.
- Cajeros ya no reciben error por la pestaña de inventario de la venta.
## Fase 10 — Pruebas, demo, manual, optimización
- 121 pruebas automáticas (incluye matriz de permisos, seguridad y jornada completa).
- Datos demo: 5 usuarios por rol (clave grass1234), 6 días de historial, caja abierta, juego en curso y ventas.
- Manual de usuario (doc/MANUAL_USUARIO.md).
- Eliminados avisos de campos calculados; instalación nueva compatible con el Odoo 19 actual.
