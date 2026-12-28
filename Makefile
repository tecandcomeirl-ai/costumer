comma := ,
DB ?= odoo19
MODULES = grass_management,l10n_pe_apisperu
MODULE ?= grass_management

up:          ; docker compose up -d
proxy:       ; docker compose --profile proxy up -d
down:        ; docker compose down
logs:        ; docker compose logs -f odoo
restart:     ; docker compose restart odoo
shell:       ; docker compose exec odoo odoo shell -d $(DB)
install:     ; docker compose exec odoo odoo -d $(DB) -i $(MODULE) --stop-after-init
install-all: ; docker compose exec odoo odoo -d $(DB) -i $(MODULES) --stop-after-init
update:      ; docker compose exec odoo odoo -d $(DB) -u $(MODULE) --stop-after-init
update-all:  ; docker compose exec odoo odoo -d $(DB) -u $(MODULES) --stop-after-init
test:        ; docker compose exec odoo odoo -d $(DB) -u $(MODULES) --test-enable --test-tags /grass_management$(comma)/l10n_pe_apisperu --stop-after-init
backup:      ; docker compose exec -T db sh -c 'pg_dump -U "$$POSTGRES_USER" $(DB)' > backup_$(DB).sql
reset-db:    ; docker compose down -v && docker compose up -d
fix-pass:    ; . ./.env && docker compose exec db psql -U $$POSTGRES_USER -d postgres -c "ALTER USER $$POSTGRES_USER WITH PASSWORD '$$POSTGRES_PASSWORD';"
check-deps:  ; python3 scripts/check_dependencies.py
verify:      ; python3 scripts/verify_server.py http://localhost:$${ODOO_PORT:-8069} $(DB) admin admin
