import logging

_logger = logging.getLogger(__name__)


def post_init_hook(env):
    """Activa PEN y lo fija como moneda de la compañía solo si no hay contabilidad instalada."""
    pen = env.ref('base.PEN', raise_if_not_found=False)
    if not pen:
        return
    if not pen.active:
        pen.active = True
    if 'account.move' not in env:
        for company in env['res.company'].search([('currency_id', '!=', pen.id)]):
            company.currency_id = pen
            _logger.info("grass_management: moneda de %s establecida en PEN", company.name)
