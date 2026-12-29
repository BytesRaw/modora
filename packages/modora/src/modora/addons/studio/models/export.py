# SPDX-License-Identifier: Apache-2.0
"""*Export customizations*: the form asking for the addon's name, and what it will hold."""

from __future__ import annotations

from typing import Any

from modora import _, ui, view
from modora.addons.studio.export import Export, export
from modora.exceptions import AccessError, UserError, ValidationError
from modora.orm import api, fields, models

ADMIN = "base.group_admin"
SCRIPTS = "base.group_script"
_LABELS = {"fields": "Custom fields", "views": "Changed screens", "scripts": "Scripts",
           "actions": "Actions", "rules": "Automation rules", "menus": "Menus"}  # fmt: skip


class StudioExport(models.TransientModel):
    _name = "studio.export"
    _description = "Export Customizations"
    _rec_name = "title"

    title = fields.Char("Name", required=True, default="Our customizations")
    name = fields.Char("Technical name", required=True, default="our_customizations",
                       help="Of the module: lowercase letters, digits and underscores.")  # fmt: skip
    scripts = fields.Boolean(
        "With the scripts", help="Whoever installs the module gets their code."
    )
    content = fields.Text("What it holds", compute="_compute_content")
    left_out = fields.Text("What stays here", compute="_compute_content")

    @api.private
    def _export(self) -> Export:
        """The addon, for administrators: it tells what every rule and menu is about."""
        self.ensure_one()
        if not self.env.su and not self.env.user.has_group(ADMIN):
            raise AccessError(_("Only administrators export customizations."))
        if self.scripts and not self.env.su and not self.env.user.has_group(SCRIPTS):
            raise AccessError(_('Only members of the group "Write scripts" export scripts.'))
        return export(self.env, self.name or "", title=self.title, scripts=bool(self.scripts))

    @api.depends("name", "scripts")
    def _compute_content(self) -> None:
        for wizard in self:
            try:
                result = wizard._export()
            except (AccessError, UserError, ValidationError) as error:
                wizard.content, wizard.left_out = str(error), False
                continue
            wizard.content = "\n".join(
                f"{_LABELS[kind]}: {count}" for kind, count in result.counts.items()
            )
            wizard.left_out = "\n".join(result.left_out) or False

    def action_download(self) -> dict[str, Any]:
        """Download the module as a zip file."""
        self._export()  # its errors show here, not in the download
        return {"type": "url", "url": f"/studio/export/{self.id}", "name": self.title}

    @view(id="export_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(ui.button("action_download", string="Download", class_="primary")),
            ui.sheet(
                ui.group(ui.field("title"), ui.field("name"), ui.field("scripts"), name="main"),
                ui.group(ui.field("content"), ui.field("left_out", invisible="not left_out"),
                         name="content"),
            ),
        )  # fmt: skip
