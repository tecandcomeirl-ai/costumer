import logging

_logger = logging.getLogger(__name__)

# Existencias iniciales de los productos demo (0 = agotado, por debajo del mínimo = stock bajo)
DEMO_STOCK = {
    'demo_product_cola': 48, 'demo_product_water': 60, 'demo_product_energy': 4,
    'demo_product_cookies': 25, 'demo_product_chips': 0, 'demo_product_chocolate': 20,
    'demo_product_candy': 100,
}


def load_demo_stock(env):
    """Crea las existencias iniciales de los productos demo mediante un ajuste de inventario estándar."""
    warehouse = env['stock.warehouse'].search([('company_id', '=', env.company.id)], limit=1)
    if not warehouse:
        return
    for xmlid, qty in DEMO_STOCK.items():
        product = env.ref('grass_management.%s' % xmlid, raise_if_not_found=False)
        if not product or not qty:
            continue
        try:
            with env.cr.savepoint():
                env['stock.quant'].with_context(inventory_mode=True).create({
                    'product_id': product.id, 'location_id': warehouse.lot_stock_id.id,
                    'inventory_quantity': qty}).action_apply_inventory()
        except Exception as error:  # el stock demo nunca debe impedir la instalación
            _logger.warning("grass_management: no se pudo cargar stock demo de %s: %s", xmlid, error)


def post_init_hook(env):
    """Activa PEN y lo fija como moneda de la compañía solo si no hay contabilidad instalada."""
    pen = env.ref('base.PEN', raise_if_not_found=False)
    if pen:
        if not pen.active:
            pen.active = True
        if 'account.move' not in env:
            for company in env['res.company'].search([('currency_id', '!=', pen.id)]):
                company.currency_id = pen
                _logger.info("grass_management: moneda de %s establecida en PEN", company.name)
    load_demo_stock(env)
    from .demo_activity import load_demo_activity
    load_demo_activity(env)
