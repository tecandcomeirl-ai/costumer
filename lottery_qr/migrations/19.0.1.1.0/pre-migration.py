import secrets

ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'


def migrate(cr, version):
    """Prepara los tickets ya emitidos: código público único, marca de validación por N.º antiguo y duplicados."""
    cr.execute("ALTER TABLE lottery_ticket ADD COLUMN IF NOT EXISTS code varchar")
    cr.execute("ALTER TABLE lottery_ticket ADD COLUMN IF NOT EXISTS legacy_name_lookup boolean")
    cr.execute("ALTER TABLE lottery_ticket ADD COLUMN IF NOT EXISTS cancel_reason varchar")

    # Los QR ya impresos apuntan al N.º antiguo (LOT-000123): se siguen aceptando solo para esos tickets.
    cr.execute("UPDATE lottery_ticket SET legacy_name_lookup = TRUE WHERE legacy_name_lookup IS NULL")

    cr.execute("SELECT code FROM lottery_ticket WHERE code IS NOT NULL")
    used = {row[0] for row in cr.fetchall()}
    cr.execute("SELECT id FROM lottery_ticket WHERE code IS NULL ORDER BY id")
    for (ticket_id,) in cr.fetchall():
        code = ''.join(secrets.choice(ALPHABET) for _i in range(10))
        while code in used:
            code = ''.join(secrets.choice(ALPHABET) for _i in range(10))
        used.add(code)
        cr.execute("UPDATE lottery_ticket SET code = %s WHERE id = %s", [code, ticket_id])

    # Órdenes reprocesadas que generaron más de un ticket: se conserva el primero y se anulan los demás,
    # para poder aplicar la restricción "un ticket por orden y campaña".
    cr.execute("""
        UPDATE lottery_ticket t
           SET state = 'cancelled', cancel_reason = 'Duplicado detectado en la actualización 19.0.1.1.0',
               pos_order_id = NULL
          FROM (
                SELECT id, ROW_NUMBER() OVER (PARTITION BY campaign_id, pos_order_id ORDER BY id) AS rn
                  FROM lottery_ticket WHERE pos_order_id IS NOT NULL
               ) d
         WHERE d.id = t.id AND d.rn > 1
    """)
