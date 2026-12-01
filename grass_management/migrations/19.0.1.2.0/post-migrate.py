from odoo import SUPERUSER_ID, api

from odoo.addons.grass_management.hooks import load_demo_stock


def migrate(cr, version):
    """Al actualizar desde la Fase 5, carga las existencias de los productos demo si existen."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    load_demo_stock(env)
