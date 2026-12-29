# SPDX-License-Identifier: Apache-2.0
"""Models and fields of the registry, reflected in the database (Technical, Data model).

The module loader keeps ``sys.model`` and ``sys.model.field`` in sync with the registry after
every install, upgrade and uninstall. The rows record which module owns each table, column and
relation table, so the loader can drop what a removed model or field leaves behind. The code
defines them, so nobody changes them here: an administrator looks up what a model holds and
where it comes from (:meth:`SysModel.describe` serves the client's developer details).
"""

from __future__ import annotations

from typing import Any

from modora import _, ui, view
from modora.exceptions import AccessError, MissingError
from modora.orm import api, fields, models

ADMIN = "base.group_admin"
MAX_COUNT = 1_000_000
"""Records counted at most for the form of a model."""


class SysModel(models.Model):
    _name = "sys.model"
    _description = "Model"
    _order = "name, id"

    name = fields.Char(required=True, help="Technical name, e.g. shop.order.")
    description = fields.Char()
    module = fields.Char(help="The module that defines the model.")
    modules = fields.Char(help="Every module that defines or extends the model, in load order.")
    table = fields.Char(help="Database table (empty for abstract models).")
    abstract = fields.Boolean()
    transient = fields.Boolean()
    field_ids = fields.One2many("sys.model.field", "model_id", string="Fields")
    kind = fields.Selection(
        [("stored", "Stored records"), ("transient", "Temporary records"),
         ("abstract", "Shared by other models")],
        compute="_compute_kind",
    )  # fmt: skip
    record_count = fields.Integer(
        "Records", compute="_compute_record_count", groups=ADMIN,
        help=f"Archived ones included; {MAX_COUNT:,} at most.",
    )  # fmt: skip
    takes_custom_fields = fields.Boolean(compute="_compute_related", groups=ADMIN)
    view_ids = fields.Many2many("sys.view", string="Views", compute="_compute_related",
                                groups=ADMIN)  # fmt: skip
    access_ids = fields.Many2many("sys.access", string="Access rules", compute="_compute_related",
                                  groups=ADMIN)  # fmt: skip
    rule_ids = fields.Many2many("sys.automation_rule", string="Automation rules",
                                compute="_compute_related", groups=ADMIN)  # fmt: skip
    custom_field_ids = fields.Many2many("sys.custom_field", string="Custom fields",
                                        compute="_compute_related", groups=ADMIN)  # fmt: skip

    _name_unique = models.UniqueIndex("name", message="Model names must be unique.")

    @api.depends("abstract", "transient")
    def _compute_kind(self) -> None:
        for row in self:
            row.kind = "abstract" if row.abstract else "transient" if row.transient else "stored"

    @api.depends("name", "abstract")
    def _compute_record_count(self) -> None:
        for row in self:
            row.record_count = 0
            if not row.abstract and row.name in self.env.registry:
                model = self.env[row.name].sudo().with_context(active_test=False)
                row.record_count = model.search_count([], limit=MAX_COUNT)

    @api.depends("name")
    def _compute_related(self) -> None:
        names = self.mapped("name")
        found: dict[str, dict[str, list[int]]] = {}
        for field, model in (("view_ids", "sys.view"), ("access_ids", "sys.access"),
                             ("rule_ids", "sys.automation_rule"),
                             ("custom_field_ids", "sys.custom_field")):  # fmt: skip
            by_model = found[field] = {}
            rows = self.env[model].with_context(active_test=False)
            for row in rows.search_read([("model", "in", names)], ["model"]):
                by_model.setdefault(row["model"], []).append(row["id"])
        for row in self:
            for field, by_model in found.items():
                row[field] = by_model.get(row.name, [])
            cls = self.env.registry.models.get(row.name)
            row.takes_custom_fields = bool(getattr(cls, "_custom_fields", False))

    # ------------------------------------------------------------ the client
    @api.readonly
    def action_open_records(self) -> dict[str, Any]:
        """Open the model's records, whether or not a menu does."""
        self.ensure_one()
        return self.env["sys.action"].load_action(f"model-{self.name}")

    @api.readonly
    def describe(
        self, model: str, field: str | None = None, view: int | None = None,
        action: int | None = None,
    ) -> list[dict[str, Any]]:  # fmt: skip
        """Where what is on the screen is defined, for administrators: rows of ``{"label",
        "value", "path", "id"}`` about ``field`` of ``model`` (or the model itself), the view
        ``view`` and the action ``action``. ``path`` and ``id`` address the record that defines
        it in the client (``null`` when there is nothing to open)."""
        if not (self.env.su or self.env.user.has_group(ADMIN)):
            raise AccessError(_("Only administrators see the developer details."))
        rows: list[dict[str, Any]] = []

        def add(label: str, value: Any, path: str | None = None, id_: int | None = None) -> None:
            if value:
                rows.append({"label": label, "value": value, "path": path, "id": id_})

        about = self.search([("name", "=", model)], limit=1)
        if not about:
            raise MissingError(_("Unknown model {model}.", model=model))
        if field is not None:
            defined = self.env[model]._fields.get(field)
            if defined is None:
                raise MissingError(_("{model} has no field {field}.", model=model, field=field))
            kind = defined.type
            if getattr(defined, "comodel_name", None):
                kind = f"{kind} ({defined.comodel_name})"
            if defined.custom:
                custom = self.env["sys.custom_field"].search(
                    [("model", "=", model), ("name", "=", field)], limit=1
                )
                add("Field", field, "custom-fields", custom.id)
                add("Type", kind)
                add("Defined by", "Custom field")
            else:
                found = self.env["sys.model.field"].search(
                    [("model", "=", model), ("name", "=", field)], limit=1
                )
                add("Field", field, "model-fields", found.id)
                add("Type", kind)
                add("Module", defined.module or about.module)
                add("Follows", defined.related)
                add("Value", "Computed" if found.computed else None)
        add("Model", model, "models", about.id)
        if field is None:
            add("Module", (about.modules or about.module or "").replace(",", ", "))
        shown = self.env["sys.view"].browse(view).exists() if view else None
        if shown:
            add("View", shown.name, "views", shown.id)
        opened = self.env["sys.action"].browse(action).exists() if action else None
        if opened:
            add("Action", opened.name, "actions", opened.id)
        return rows

    @api.private
    def _vacuum_transients(self) -> int:
        """Delete old records of every transient model (a scheduled action); returns how
        many."""
        registry = self.env.registry
        return sum(
            self.env[name]._transient_vacuum()
            for name, cls in registry.items()
            if cls._transient and not cls._abstract
        )

    # ------------------------------------------------------------ views
    @view(id="model_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("description"), ui.field("name"), ui.field("module"), ui.field("modules"),
            ui.field("kind"), ui.field("table", optional="hide"), create=False, delete=False,
        )  # fmt: skip

    @view(id="model_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(
                ui.button("base.action_add_custom_field", type="action",
                          string="Add a field", icon="plus",
                          invisible="not takes_custom_fields"),
            ),
            ui.sheet(
                ui.stat_buttons(
                    ui.stat_button("action_open_records", string="Records", icon="list",
                                   count="record_count", invisible="kind != 'stored'"),
                ),
                ui.group(
                    ui.group(ui.field("description"), ui.field("name"), ui.field("kind"),
                             ui.field("table", invisible="not table"), name="main"),
                    ui.group(ui.field("module"), ui.field("modules"),
                             ui.field("takes_custom_fields", string="Takes custom fields"),
                             name="origin"),
                ),
                ui.notebook(
                    ui.page("Fields", ui.field("field_ids", ui.list(
                        ui.field("string"), ui.field("name"), ui.field("type"),
                        ui.field("relation"), ui.field("module"), ui.field("required"),
                        ui.field("computed"),
                    ), nolabel=True), name="fields"),
                    ui.page("Custom fields", ui.field("custom_field_ids", ui.list(
                        ui.field("string"), ui.field("name"), ui.field("field_type"),
                    ), nolabel=True), name="custom_fields", invisible="not takes_custom_fields"),
                    ui.page("Views", ui.field("view_ids", ui.list(
                        ui.field("name"), ui.field("type"), ui.field("mode"),
                        ui.field("inherit_id"), ui.field("priority"), ui.field("active"),
                    ), nolabel=True), name="views"),
                    ui.page("Access rules", ui.field("access_ids", ui.list(
                        ui.field("name"), ui.field("group_id"), ui.field("operations"),
                        ui.field("domain"), ui.field("active"),
                    ), nolabel=True), name="access"),
                    ui.page("Automation rules", ui.field("rule_ids", ui.list(
                        ui.field("name"), ui.field("trigger"), ui.field("active"),
                    ), nolabel=True), name="rules"),
                    name="content",
                ),
            ),
            create=False, edit=False, delete=False,
        )  # fmt: skip

    @view(id="model_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("description"), ui.field("name"), ui.field("module"), ui.field("modules"),
            ui.filter("stored", "Stored records",
                      domain=[("abstract", "=", False), ("transient", "=", False)]),
            ui.group_by("module"),
        )  # fmt: skip


class SysModelField(models.Model):
    _name = "sys.model.field"
    _description = "Model Field"
    _order = "model, name, id"

    model_id = fields.Many2one("sys.model", required=True, ondelete="cascade", index=True)
    model = fields.Char(required=True, index=True)
    name = fields.Char(required=True)
    type = fields.Char(required=True)
    string = fields.Char()
    help = fields.Text()
    module = fields.Char(help="The module that added the field to the model.")
    required = fields.Boolean()
    readonly = fields.Boolean()
    store = fields.Boolean()
    index = fields.Boolean()
    computed = fields.Boolean()
    related = fields.Char()
    db_column = fields.Boolean(help="The field has its own column in the model's table.")
    relation = fields.Char(help="Comodel of a relational field.")
    inverse_name = fields.Char()
    relation_table = fields.Char()
    column1 = fields.Char()
    column2 = fields.Char()
    ondelete = fields.Char()
    groups = fields.Char()
    selection = fields.Json()

    _model_name_unique = models.UniqueIndex(
        "model", "name", message="A model cannot have two fields with the same name."
    )

    @view(id="model_field_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("string"), ui.field("name"), ui.field("model"), ui.field("type"),
            ui.field("relation"), ui.field("module"), ui.field("required", optional="hide"),
            ui.field("computed", optional="hide"), create=False, delete=False,
        )  # fmt: skip

    @view(id="model_field_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.sheet(
                ui.group(
                    ui.group(ui.field("string"), ui.field("name"), ui.field("type"),
                             ui.field("help"), ui.field("model_id"), ui.field("module"),
                             name="main"),
                    ui.group(ui.field("required"), ui.field("readonly"), ui.field("store"),
                             ui.field("index"), ui.field("computed"), ui.field("related"),
                             ui.field("groups"), name="behaviour"),
                ),
                ui.group(
                    ui.field("relation", invisible="not relation"),
                    ui.field("inverse_name", invisible="not inverse_name"),
                    ui.field("ondelete", invisible="not ondelete"),
                    ui.field("relation_table", invisible="not relation_table"),
                    ui.field("selection", invisible="not selection"),
                    name="values",
                ),
            ),
            create=False, edit=False, delete=False,
        )  # fmt: skip

    @view(id="model_field_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("string"), ui.field("name"), ui.field("model"), ui.field("relation"),
            ui.field("module"),
            ui.filter("relations", "Relations", domain=[("relation", "!=", False)]),
            ui.filter("computed", "Computed", domain=[("computed", "=", True)]),
            ui.group_by("model"), ui.group_by("type"), ui.group_by("module"),
        )  # fmt: skip
