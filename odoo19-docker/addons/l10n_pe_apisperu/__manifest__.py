{
    "name": "Perú - Consulta DNI y RUC (APIsPERU)",
    "version": "19.0.1.1.0",
    "category": "Accounting/Localizations",
    "summary": "Consulta nombres por DNI y datos por RUC con la API de apisperu.com y completa los contactos",
    "description": """
Conecta Odoo con la API de APIsPERU (https://apisperu.com):
- Completa el nombre de un contacto al escribir su DNI (8 dígitos) o RUC (11 dígitos)
- Botón «Consultar» en el contacto, asistente «Consultar DNI/RUC» y acción masiva en la lista de contactos
- Validación local del número antes de gastar una consulta (incluye dígito verificador del RUC)
- Historial de consultas SIN datos personales (números enmascarados) y contador mensual
- Caché temporal (24 h por defecto, configurable) para no gastar cuota con el mismo DNI/RUC; se borra sola
- Grupo «Consulta DNI/RUC (APIsPERU)»: solo sus miembros (y los administradores) pueden consultar
- Advierte cuando un RUC no está ACTIVO/HABIDO en SUNAT
- El token se guarda solo para administradores y nunca aparece en mensajes ni logs
""",
    "depends": ["base"],
    "external_dependencies": {"python": ["requests"]},
    "data": [
        "security/security.xml",
        "security/ir.model.access.csv",
        "data/apisperu_data.xml",
        "views/res_company_views.xml",
        "views/res_partner_views.xml",
        "views/lookup_wizard_views.xml",
        "views/apisperu_log_views.xml",
    ],
    "author": "Proyecto SUNAT Odoo 19",
    "license": "LGPL-3",
    "installable": True,
    "application": False,
}
