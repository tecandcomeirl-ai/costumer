"""Integridad de la interfaz de TODOS los módulos del proyecto: vistas, botones, acciones, menús y permisos."""
from lxml import etree

from odoo.tests.common import TransactionCase, tagged

OUR_MODULES = (
    "document_series", "l10n_pe_apisperu", "l10n_pe_edi_stock", "l10n_pe_reports", "l10n_pe_reports_stock",
    "l10n_pe_sunat_beta", "l10n_pe_sunat_consulta", "l10n_pe_sunat_detraccion", "l10n_pe_sunat_edi",
    "l10n_pe_sunat_gre")


@tagged("post_install", "-at_install")
class TestUiIntegrity(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        installed = cls.env["ir.module.module"].search([("name", "in", OUR_MODULES), ("state", "=", "installed")])
        cls.modules = installed.mapped("name")
        data = cls.env["ir.model.data"].search([("module", "in", cls.modules)])
        cls.views = cls.env["ir.ui.view"].browse(data.filtered(lambda d: d.model == "ir.ui.view").mapped("res_id")).exists()
        cls.actions = cls.env["ir.actions.act_window"].browse(
            data.filtered(lambda d: d.model == "ir.actions.act_window").mapped("res_id")).exists()
        cls.menus = cls.env["ir.ui.menu"].browse(data.filtered(lambda d: d.model == "ir.ui.menu").mapped("res_id")).exists()

    def test_modules_under_test_are_installed(self):
        if len(self.modules) < len(OUR_MODULES):
            self.skipTest("instalación parcial (solo se prueba la integridad de lo instalado)")
        self.assertEqual(set(self.modules), set(OUR_MODULES))
        self.assertGreater(len(self.views), 20)

    def test_every_view_compiles(self):
        """get_view valida campos, dominios, atributos y grupos de la vista ya combinada con sus herencias."""
        failures = []
        for view in self.views.filtered(lambda v: v.type != "qweb" and v.model):
            try:
                self.env[view.model].get_view(view.inherit_id.id and view.inherit_id.id or view.id, view.type)
            except Exception as e:  # noqa: BLE001
                failures.append("%s (%s): %s" % (view.name, view.model, str(e)[:160]))
        self.assertFalse(failures, "\n".join(failures))

    def test_object_buttons_call_existing_methods(self):
        missing = []
        for view in self.views.filtered(lambda v: v.type in ("form", "list") and v.model):
            arch = etree.fromstring(self.env[view.model].get_view(view.id, view.type)["arch"])
            # Los botones dentro de un <field> (subvista de líneas) pertenecen al modelo hijo, no al de la vista.
            for button in arch.xpath("//button[@type='object'][not(ancestor::field)]"):
                name = button.get("name")
                if not hasattr(self.env[view.model], name):
                    missing.append("%s.%s (vista %s)" % (view.model, name, view.name))
        self.assertFalse(missing, "\n".join(missing))

    def test_action_buttons_reference_existing_actions(self):
        broken = []
        for view in self.views.filtered(lambda v: v.type == "form" and v.model):
            arch = etree.fromstring(self.env[view.model].get_view(view.id, view.type)["arch"])
            for button in arch.xpath("//button[@type='action']"):
                name = button.get("name")
                try:
                    action = self.env.ref(name) if "." in name else self.env["ir.actions.actions"].browse(int(name))
                    action.exists() or broken.append(name)
                except Exception:  # noqa: BLE001
                    broken.append("%s (vista %s)" % (name, view.name))
        self.assertFalse(broken, "\n".join(broken))

    def test_actions_point_to_real_models_and_views(self):
        problems = []
        for action in self.actions:
            if action.res_model not in self.env:
                problems.append("%s: modelo %s inexistente" % (action.name, action.res_model))
                continue
            for mode in (action.view_mode or "").split(","):
                if mode in ("form", "list", "kanban", "pivot", "graph", "calendar"):
                    try:
                        self.env[action.res_model].get_view(action.view_id.id or None, mode)
                    except Exception as e:  # noqa: BLE001
                        problems.append("%s: vista %s no carga: %s" % (action.name, mode, str(e)[:100]))
        self.assertFalse(problems, "\n".join(problems))

    def test_menus_lead_somewhere(self):
        dead = [m.complete_name for m in self.menus if not m.action and not m.child_id]
        self.assertFalse(dead, "Menús sin acción ni submenús: %s" % dead)

    def test_every_persistent_model_has_access_rules(self):
        data = self.env["ir.model.data"].search([("module", "in", self.modules), ("model", "=", "ir.model")])
        models = self.env["ir.model"].browse(data.mapped("res_id")).exists().filtered(lambda m: not m.transient)
        self.assertTrue(models)
        orphans = []
        for model in models:
            if model.model not in self.env or self.env[model.model]._abstract:
                continue
            if not self.env["ir.model.access"].search_count([("model_id", "=", model.id)]):
                orphans.append(model.model)
        self.assertFalse(orphans, "Modelos sin permisos (ir.model.access): %s" % orphans)

    def test_company_form_hides_secrets_from_regular_users(self):
        """Los secretos no aparecen en la vista ni en fields_get de quien no es administrador (sí para el admin)."""
        secrets = ("sunat_sol_password", "sunat_cert_password", "sunat_api_client_secret",
                   "sunat_gre_client_secret", "sunat_cert")
        user = self.env["res.users"].create({
            "name": "Contador", "login": "contador_ui", "company_id": self.env.company.id,
            "company_ids": [(6, 0, self.env.company.ids)],
            "group_ids": [(6, 0, [self.env.ref("base.group_user").id,
                                  self.env.ref("account.group_account_manager").id])]})
        admin_arch = etree.fromstring(self.env["res.company"].get_view(view_type="form")["arch"])
        user_arch = etree.fromstring(self.env["res.company"].with_user(user).get_view(view_type="form")["arch"])
        user_fields = self.env["res.company"].with_user(user).fields_get()
        for secret in secrets:
            self.assertTrue(admin_arch.xpath("//field[@name='%s']" % secret), "%s no está en la vista" % secret)
            self.assertFalse(user_arch.xpath("//field[@name='%s']" % secret), "%s visible para un usuario" % secret)
            self.assertNotIn(secret, user_fields, secret)

    def test_company_scoped_models_have_multicompany_rules(self):
        """Todo modelo propio con ``company_id`` necesita una regla de registro: sin ella, un usuario de una
        compañía vería los comprobantes, guías, resúmenes o series de las demás."""
        data = self.env["ir.model.data"].search([("module", "in", self.modules), ("model", "=", "ir.model")])
        models = self.env["ir.model"].browse(data.mapped("res_id")).exists().filtered(lambda m: not m.transient)
        unprotected = []
        for model in models:
            if model.model not in self.env or "company_id" not in self.env[model.model]._fields:
                continue
            rules = self.env["ir.rule"].search([("model_id", "=", model.id), ("active", "=", True)])
            if not any("company" in (rule.domain_force or "") for rule in rules):
                unprotected.append(model.model)
        self.assertFalse(unprotected, "Modelos con company_id sin regla multicompañía: %s" % unprotected)

    def test_records_of_another_company_are_invisible(self):
        """Aislamiento real: un usuario de la compañía A no ve comprobantes, resúmenes, guías ni libros de la B."""
        needed = ("sunat.gre", "sunat.summary", "l10n_pe.ple.report", "l10n_pe.driver", "sunat.consulta.log")
        if any(model not in self.env for model in needed):
            self.skipTest("instalación parcial: faltan modelos de otros módulos del proyecto")
        company_a = self.env.company
        company_b = self.env["res.company"].create({"name": "OTRA EMPRESA SAC"})
        user_a = self.env["res.users"].create({
            "name": "Contador A", "login": "contador_a_mc", "company_id": company_a.id,
            "company_ids": [(6, 0, company_a.ids)],
            "group_ids": [(6, 0, [self.env.ref("base.group_user").id,
                                  self.env.ref("account.group_account_manager").id,
                                  self.env.ref("stock.group_stock_manager").id])]})
        partner = self.env["res.partner"].create({"name": "Cliente", "vat": "20131312955"})
        records = {
            "sunat.gre": self.env["sunat.gre"].with_company(company_b).create({
                "company_id": company_b.id, "partner_id": partner.id, "series": "T001",
                "line_ids": [(0, 0, {"description": "x"})]}),
            "sunat.summary": self.env["sunat.summary"].create({
                "company_id": company_b.id, "kind": "RC", "reference_date": "2026-10-05"}),
            "l10n_pe.ple.report": self.env["l10n_pe.ple.report"].with_company(company_b).create({
                "company_id": company_b.id, "book": "140100", "year": 2026, "month": "10"}),
            "l10n_pe.driver": self.env["l10n_pe.driver"].create({
                "company_id": company_b.id, "first_name": "A", "last_name": "B", "doc_number": "11111111",
                "license": "Q1"}),
            "sunat.consulta.log": self.env["sunat.consulta.log"].create({
                "company_id": company_b.id, "series": "F001", "number": "1"}),
        }
        for model, record in records.items():
            self.assertTrue(record.exists(), model)
            self.assertFalse(self.env[model].with_user(user_a).search([("id", "=", record.id)]),
                             "%s de otra compañía es visible" % model)
            self.assertTrue(self.env[model].search([("id", "=", record.id)]), "el administrador sí debe verlo: " + model)
