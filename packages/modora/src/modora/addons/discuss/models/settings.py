# SPDX-License-Identifier: Apache-2.0
"""How long messages are kept (Settings)."""

from __future__ import annotations

from typing import Any

from modora import ui, view
from modora.orm import fields, models

KEEP = {kind: f"discuss.keep_{kind}_days" for kind in ("open", "private", "direct")}
"""The ``sys.config`` parameter of each kind of room (empty or 0: messages are kept)."""


class SysSettingsDiscuss(models.TransientModel):
    _inherit = "sys.settings"

    discuss_keep_open_days = fields.Integer(
        "Open rooms (days)", config_param=KEEP["open"], help="0: messages are kept for good."
    )
    discuss_keep_private_days = fields.Integer("Private rooms (days)", config_param=KEEP["private"])
    discuss_keep_direct_days = fields.Integer("Direct chats (days)", config_param=KEEP["direct"])

    @view(id="settings_form_discuss", inherit_id="base.settings_form")
    def _view_settings_form(self) -> Any:
        return ui.inherit(
            ui.inside(
                ui.sheet(),
                ui.group(
                    ui.group(
                        ui.field("discuss_keep_open_days"), ui.field("discuss_keep_private_days"),
                        ui.field("discuss_keep_direct_days"),
                        string="Delete messages after", name="discuss_keep",
                    ),
                    string="Discuss", name="discuss",
                ),
            )
        )  # fmt: skip
