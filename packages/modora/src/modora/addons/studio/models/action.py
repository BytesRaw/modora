# SPDX-License-Identifier: Apache-2.0
"""The actions that buttons made in the client run (:mod:`modora.addons.studio.actions`)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from modora import _
from modora.addons.base.models.sys_view import PLAIN
from modora.addons.studio.actions import action_values
from modora.exceptions import UserError
from modora.orm import Command, api, fields, models

MADE_BY_STUDIO = "studio_makes_actions"
OFFERED = ("kanban", "calendar", "pivot", "graph")
"""The types of views that the studio offers beside the lists and boards of a model."""


class SysActionStudio(models.Model):
    _inherit = "sys.action"

    customization_id = fields.Many2one("studio.customization", "Button of", ondelete="cascade",
                                       index=True, readonly=True, copy=False)  # fmt: skip
    button = fields.Char(readonly=True, copy=False)
    made_from = fields.Json(readonly=True, copy=False)

    @api.readonly
    def load_action(self, ref: int | str, active_id: int | None = None) -> dict[str, Any]:
        """The action, with the views that were added to its records' lists and boards."""
        parent: Any = super()
        values = parent.load_action(ref, active_id)
        if values["type"] != "window" or self.env.context.get(PLAIN):
            return values
        types = [part.strip() for part in (values["view_mode"] or "").split(",")]
        if {"list", "kanban"} & set(types):
            more = [type_ for type_ in self._more_views(values["res_model"]) if type_ not in types]
            values["view_mode"] = ",".join([*types, *more])
        return values

    @api.model
    @api.private
    def _more_views(self, model: str) -> list[str]:
        """The types of views that the studio offers for the records of ``model``."""
        rows = self.env["studio.customization"].sudo().search_read(
            [("model", "=", model), ("type", "in", list(OFFERED))], ["type", "operations"]
        )  # fmt: skip
        found = {
            row["type"] for row in rows for one in row["operations"] or []
            if one["op"] == "change" and one["set"].get("offered") and "in" not in one["item"]
        }  # fmt: skip
        return [type_ for type_ in OFFERED if type_ in found]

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
            raise UserError(
                _("This belongs to a button of a screen: customize the screen instead.")
            )
        return super().write(vals)
