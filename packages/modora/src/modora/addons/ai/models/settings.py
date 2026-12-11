# SPDX-License-Identifier: Apache-2.0
# pyright: reportAttributeAccessIssue=false
"""The AI section of the Settings page: Ora's name, who may use it, default models and
retention."""

from __future__ import annotations

from typing import Any

from modora import ui, view
from modora.orm import api, fields, models


class SysSettingsAi(models.TransientModel):
    _inherit = "sys.settings"

    ai_everyone = fields.Boolean(
        "Every user may ask Ora", implies_group="ai.group_user",
        help="Off: only members of AI / User do.",
    )  # fmt: skip
    ai_ora_name = fields.Char(
        "Assistant's name", config_param="ai.ora_name",
        help="The name users see (default Ora).",
    )  # fmt: skip
    ai_llm_agent = fields.Many2one(
        "ai.llm", string="Assistant model", config_param="ai.llm_agent",
        help="The model of conversations and agent work.",
    )  # fmt: skip
    ai_llm_fast = fields.Many2one(
        "ai.llm", string="Quick tasks model", config_param="ai.llm_fast",
        help="A cheaper model for short tasks: titles, classification, extraction.",
    )  # fmt: skip
    ai_run_retention_days = fields.Integer(
        "Keep usage (days)", config_param="ai.run_retention_days",
        help="Runs older than this are deleted (default 400).",
    )  # fmt: skip
    ai_chat_retention_days = fields.Integer(
        "Keep chats (days)", config_param="ai.chat_retention_days",
        help="Chats untouched for this long are deleted (empty: kept).",
    )  # fmt: skip

    @api.private
    def _set_values(self) -> list[str]:
        modules = super()._set_values()
        name = (self.ai_ora_name or "").strip()
        ora = self.env.ref("ai.user_ora", raise_if_not_found=False)
        if ora and name and ora.sudo().name != name:
            ora.sudo().name = name
        return modules

    @view(id="settings_form_ai", inherit_id="base.settings_form")
    def _view_settings_form(self) -> Any:
        return ui.inherit(
            ui.inside(
                ui.sheet(),
                ui.group(
                    ui.group(ui.field("ai_everyone"), ui.field("ai_ora_name"),
                             ui.field("ai_llm_agent"), ui.field("ai_llm_fast"), name="ai_ora"),
                    ui.group(ui.field("ai_run_retention_days"),
                             ui.field("ai_chat_retention_days"), name="ai_retention"),
                    string="AI", name="ai",
                ),
            )
        )  # fmt: skip
