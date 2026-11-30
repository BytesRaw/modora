# SPDX-License-Identifier: Apache-2.0
"""The module catalogue: one ``sys.module`` row per addon known to the database."""

from __future__ import annotations

from typing import Any

from modora import ui, view
from modora.orm import fields, models

MODULE_STATES = [
    ("uninstalled", "Not installed"),
    ("installed", "Installed"),
    ("to install", "To install"),
    ("to upgrade", "To upgrade"),
    ("to remove", "To remove"),
]


class SysModule(models.Model):
    _name = "sys.module"
    _description = "Module"
    _order = "name, id"

    name = fields.Char(required=True, help="Technical name: the addon package name.")
    title = fields.Char(help="Name shown to users (the manifest's 'name').")
    summary = fields.Char()
    description = fields.Text()
    author = fields.Char()
    website = fields.Char()
    category = fields.Char()
    license = fields.Char()
    version = fields.Char(help="Installed version (empty when not installed).")
    state = fields.Selection(MODULE_STATES, default="uninstalled", required=True, index=True)
    application = fields.Boolean()
    auto_install = fields.Boolean()
    demo = fields.Boolean(help="Installed with demo data.")
    dependency_ids = fields.One2many("sys.module.dependency", "module_id", string="Dependencies")

    _name_unique = models.UniqueIndex("name", message="Module names must be unique.")

    @view(id="module_kanban", type="kanban")
    def _view_kanban(self) -> Any:
        return ui.kanban(
            ui.div(ui.field("title"), class_="md-card-title"),
            ui.field("summary"),
            ui.div(ui.field("name"), ui.field("state", widget="badge"), class_="md-card-meta"),
            create=False,
        )

    @view(id="module_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("title"), ui.field("name"), ui.field("category"), ui.field("version"),
            ui.field("state", widget="badge"),
            default_order="name", create=False,
        )  # fmt: skip

    @view(id="module_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.sheet(
                ui.group(
                    ui.group(ui.field("title"), ui.field("name"), ui.field("summary"),
                             ui.field("category"), name="main"),
                    ui.group(ui.field("version"), ui.field("state", widget="badge"),
                             ui.field("author"), ui.field("website"), ui.field("license"),
                             name="details"),
                ),
                ui.notebook(
                    ui.page("Description", ui.field("description", nolabel=True),
                            name="description"),
                    ui.page("Dependencies",
                            ui.field("dependency_ids", ui.list(ui.field("name")), nolabel=True),
                            name="dependencies"),
                ),
            ),
            create=False,
        )  # fmt: skip

    @view(id="module_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field(
                "title", filter_domain="['|', ('title', 'ilike', self), ('name', 'ilike', self)]"
            ),
            ui.field("category"),
            ui.filter("installed", "Installed", domain=[("state", "=", "installed")]),
            ui.filter("not_installed", "Not installed", domain=[("state", "=", "uninstalled")]),
            ui.group_by("category"),
            ui.group_by("state"),
        )


class SysModuleDependency(models.Model):
    _name = "sys.module.dependency"
    _description = "Module Dependency"
    _order = "module_id, name, id"

    module_id = fields.Many2one("sys.module", required=True, ondelete="cascade", index=True)
    name = fields.Char(required=True, help="Name of the module depended on.")
