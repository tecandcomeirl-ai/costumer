def migrate(cr, version):
    """La cantidad de un premio pasa a ser obligatoriamente positiva: se corrigen datos antiguos."""
    cr.execute("UPDATE lottery_prize SET quantity = 1 WHERE quantity IS NULL OR quantity <= 0")
