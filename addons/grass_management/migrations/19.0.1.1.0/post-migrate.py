import logging

from odoo import SUPERUSER_ID, api
from odoo.exceptions import ValidationError

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Los adelantos manuales de la Fase 3 pasan a ser pagos registrados."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    cr.execute("""SELECT 1 FROM information_schema.columns
                  WHERE table_name = 'grass_reservation' AND column_name = 'payment_method_id'""")
    has_method = bool(cr.fetchone())
    cash = env['grass.payment.method'].search([('method_type', '=', 'cash')], limit=1)
    cr.execute("""SELECT r.id, r.amount_paid, %s FROM grass_reservation r
                  WHERE r.amount_paid > 0
                    AND NOT EXISTS (SELECT 1 FROM grass_payment p WHERE p.reservation_id = r.id)"""
               % ("r.payment_method_id" if has_method else "NULL"))
    for reservation_id, amount, method_id in cr.fetchall():
        try:
            with cr.savepoint():
                env['grass.payment'].create({
                    'reservation_id': reservation_id, 'amount': amount, 'payment_type': 'advance',
                    'method_id': method_id or cash.id, 'note': 'Migrado desde la Fase 3'})
        except ValidationError as error:
            _logger.warning("Reserva %s: adelanto de %s no migrado (%s)", reservation_id, amount, error)
            cr.execute("UPDATE grass_reservation SET amount_paid = 0 WHERE id = %s", (reservation_id,))
    env['grass.reservation'].search([])._compute_paid()
