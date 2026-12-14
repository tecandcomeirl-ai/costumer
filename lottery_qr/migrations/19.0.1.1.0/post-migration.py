def migrate(cr, version):
    """El QR ya no se guarda como adjunto: se genera al imprimir. Se eliminan los adjuntos antiguos."""
    cr.execute("DELETE FROM ir_attachment WHERE res_model = 'lottery.ticket' AND res_field = 'qr_image'")
