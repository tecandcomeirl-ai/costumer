from odoo import api, models


class ReportGrassGeneric(models.AbstractModel):
    _name = 'report.grass_management.report_generic_document'
    _description = 'Reporte genérico de Grass (PDF)'

    @api.model
    def _get_report_values(self, docids, data=None):
        wizards = self.env['grass.report.wizard'].browse(docids)
        wizards._require_supervisor()
        return {
            'doc_ids': docids,
            'doc_model': 'grass.report.wizard',
            'docs': wizards,
            'datasets': {wizard.id: wizard._dataset() for wizard in wizards},
        }
