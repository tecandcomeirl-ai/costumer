# Odoo 19 Community: canchas de grass y consulta DNI/RUC

| Módulo | Qué hace | Depende de |
|---|---|---|
| `grass_management` | Reservas, control de tiempo, cobros, ventas y caja | base, mail, contacts, product, stock, web |
| `l10n_pe_apisperu` | Consulta DNI/RUC con apisperu.com y completa contactos | base |

## Instalación
1. Cambia las claves en `.env` y `admin_passwd` en `config/odoo.conf`.
2. `docker compose up -d`
3. Crea la base en http://localhost:8069/web/database/manager (base `odoo19`, País = Perú).
4. `make install-all`, luego `docker compose restart odoo`.

El token de APIsPERU se configura en Ajustes > Compañías > pestaña **APIsPERU**.

## Si ya tenías una base con los módulos anteriores
Haz un respaldo y **desinstala los módulos quitados antes de cambiar los archivos**, o usa una base nueva.
Desinstalar un módulo borra sus datos.

## Comandos
`make logs`, `make update-all`, `make test` (mejor en una base de pruebas), `make backup`, `make verify`.
