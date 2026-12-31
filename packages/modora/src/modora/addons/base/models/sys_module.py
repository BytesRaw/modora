# SPDX-License-Identifier: Apache-2.0
"""The module catalogue: one ``sys.module`` row per addon known to the database. Those whose
manifest has ``connects`` join two apps: *Settings → Connections* switches them on and off
(ARCHITECTURE §5.11)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from modora import _, ui, view
from modora.exceptions import AccessError, UserError
from modora.orm import api, fields, models
from modora.tools.i18n import translate

_logger = logging.getLogger(__name__)
_INSTALLED = ("installed", "to upgrade", "off")

MODULE_STATES = [
    ("uninstalled", "Not installed"),
    ("installed", "Installed"),
    ("off", "Switched off"),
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
    connects = fields.Char(help="What the module changes, when it joins the apps it depends on.")
    aside = fields.Json(private=True, copy=False)  # by model, the records to make active again
    off_since = fields.Datetime(readonly=True)
    dependency_ids = fields.One2many("sys.module.dependency", "module_id", string="Dependencies")

    # of a connection (Settings > Connections)
    connection_name = fields.Char(string="Connection", compute="_compute_connection")
    connection_text = fields.Char(string="What it does", compute="_compute_connection")
    connected_apps = fields.Char(string="Between", compute="_compute_connection")
    is_on = fields.Boolean(string="On", compute="_compute_connection")
    is_possible = fields.Boolean(string="Its apps are installed", compute="_compute_connection",
                                 search="_search_is_possible")  # fmt: skip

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

    # ------------------------------------------------------------ connections
    @api.depends("connects", "state", "title", "dependency_ids.name")
    def _compute_connection(self) -> None:
        apps = self.search([("name", "in", self.mapped("dependency_ids.name"))])
        found = {app.name: app for app in apps}
        lang = self.env.lang
        for module in self:
            needed = [found[name] for name in module.dependency_ids.mapped("name") if name in found]
            module.is_on = module.state in ("installed", "to upgrade")
            module.connection_name = translate(module.name, lang, module.title or module.name)
            module.connection_text = translate(module.name, lang, module.connects or "") or False
            module.connected_apps = " + ".join(
                translate(app.name, lang, app.title or app.name) for app in needed
            )
            module.is_possible = bool(module.connects) and all(
                app.state in _INSTALLED for app in needed
            )

    def _search_is_possible(self, operator: str, value: Any) -> list[Any]:
        if operator != "=" or not value:
            raise ValueError("is_possible: only = True is supported")
        connections = self.search([("connects", "!=", False)])
        return [("id", "in", connections.filtered("is_possible").ids)]

    def action_switch_on(self) -> dict[str, Any]:
        """Join the apps: installs the connection, or takes up where it was switched off."""
        names = self._to_switch("is_possible", _("First install what it joins: {apps}."))
        return self._after_commit(lambda loader: loader.install(names), names)

    def action_switch_off(self) -> dict[str, Any]:
        """Stop what the connection does. What it made stays, for when it is on again."""
        names = self._to_switch("is_on", _("{apps}: this connection is not on."))
        return self._after_commit(lambda loader: loader.switch_off(names), names)

    @api.private
    def _to_switch(self, ready: str, problem: str) -> list[str]:
        if not (self.env.su or self.env.user.has_group("base.group_admin")):
            raise AccessError(_("Only administrators change the settings."))
        for module in self:
            if not module.connects:
                raise UserError(_("{module} is not a connection.", module=module.title))
            if not module[ready]:
                raise UserError(problem.format(apps=module.connected_apps))
        return self.mapped("name")

    @api.private
    def _after_commit(self, work: Callable[[Any], Any], names: list[str]) -> dict[str, Any]:
        """Run ``work`` on the loader once this transaction is over (it has one of its own);
        the page then reloads with the new menus and views."""
        loader = self.env.registry.loader
        if loader is None:
            raise UserError(
                _("Modules cannot be installed from here: use `modora module install`.")
            )

        def run() -> None:
            try:
                work(loader)
            except Exception:
                _logger.exception("switching %s failed", ", ".join(names))

        self.env.cr.postcommit.add(run)
        return {"type": "url", "url": "/web/connections", "target": "self"}

    @view(id="connection_kanban", type="kanban", priority=50)
    def _view_connections(self) -> Any:
        return ui.kanban(
            ui.div(ui.field("connection_name"), class_="md-card-title"),
            ui.div(ui.field("connection_text"), class_="md-card-text"),
            ui.div(ui.field("connected_apps"), ui.field("state", widget="badge"),
                   ui.field("is_on", invisible=True), class_="md-card-meta"),
            ui.button("action_switch_on", string="Switch on", class_="md-primary",
                      invisible="is_on"),
            ui.button("action_switch_off", string="Switch off", invisible="not is_on",
                      confirm="Switch it off? What it made stays, and is there again when you "
                      "switch it on."),
            create=False, string="Connections",
        )  # fmt: skip


class SysModuleDependency(models.Model):
    _name = "sys.module.dependency"
    _description = "Module Dependency"
    _order = "module_id, name, id"

    module_id = fields.Many2one("sys.module", required=True, ondelete="cascade", index=True)
    name = fields.Char(required=True, help="Name of the module depended on.")
