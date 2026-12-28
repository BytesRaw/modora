# SPDX-License-Identifier: Apache-2.0
"""The actions that buttons made in the client run (:mod:`modora.addons.studio.actions`)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from modora.addons.studio.actions import action_values
from modora.exceptions import UserError
from modora.orm import Command, api, fields, models

MADE_BY_STUDIO = "studio_makes_actions"


class SysActionStudio(models.Model):
    _inherit = "sys.action"

    customization_id = fields.Many2one("studio.customization", "Button of", ondelete="cascade",
                                       index=True, readonly=True, copy=False)  # fmt: skip
    button = fields.Char(readonly=True, copy=False)
    made_from = fields.Json(readonly=True, copy=False)

    @api.model
    @api.private
    def _of_buttons(
        self, customization: Any, buttons: Mapping[str, Mapping[str, Any]]
    ) -> dict[str, str]:
        """Make the actions of the ``buttons`` of a customization what these say, and drop
        those of others; returns the actions by button, as views name them."""
        actions = self.sudo().with_context(**{MADE_BY_STUDIO: True})
        have = {row.button: row for row in actions.search(
            [("customization_id", "=", customization.id)])}  # fmt: skip
        names: dict[str, str] = {}
        for name, attrs in buttons.items():
            wanted = action_values(self.env, customization.model, attrs)
            if "action" in wanted:
                names[name] = f"action-{wanted['action']}"
                continue
            row = have.pop(name, None)
            if row is None or row.made_from != wanted:
                values = {key: value for key, value in wanted.items()
                          if key not in ("groups", "steps")}  # fmt: skip
                defaults = {"domain": None, "context": {}, "url": False, "report": False,
                            "from_model": False, "run_as": "user", "view_mode": False}  # fmt: skip
                values = {
                    **defaults, **values, "made_from": wanted, "in_list": False, "in_form": False,
                    "group_ids": [Command.set(wanted["groups"])],
                    "step_ids": [Command.clear(),
                                 *(Command.create(step) for step in wanted.get("steps", ()))],
                }  # fmt: skip
                if row is None:
                    row = actions.create(
                        {**values, "customization_id": customization.id, "button": name}
                    )
                else:
                    row.write(values)
            names[name] = f"action-{row.id}"
        gone = actions.browse([row.id for row in have.values()])
        if gone:
            gone.unlink()
        return names

    def write(self, vals: Any) -> bool:
        if not self.env.context.get(MADE_BY_STUDIO) and self.sudo().filtered("customization_id"):
            raise UserError("This belongs to a button of a screen: customize the screen instead.")
        return super().write(vals)
