# SPDX-License-Identifier: Apache-2.0
"""The search over everything (P13.8): what the web client's command palette (Ctrl+K) finds
besides the menus. Records come from the models that name ``_search_fields``."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from modora import api, models
from modora.exceptions import AccessError

MAX_NAMES = 50


class SysSearch(models.AbstractModel):
    _name = "sys.search"
    _description = "Search over everything"

    @api.readonly
    def find(self, text: str, limit: int = 5) -> dict[str, list[dict[str, Any]]]:
        """What the words of ``text`` find among what the user may see:

        * ``actions``: window actions by their name: ``{"id", "name", "path"}``;
        * ``records``: per model with ``_search_fields``, up to ``limit`` of its records, best
          first: ``{"model", "name", "path", "records": [{"id", "name", "detail"}]}``. ``name``
          and ``path`` are those of the window action that opens the model.
        """
        if not isinstance(text, str):
            raise ValueError("a search needs a text")
        limit = max(1, min(int(limit), 20))
        words = text.lower().split()
        if not words:
            return {"actions": [], "records": []}
        actions = self._window_actions()
        openers: dict[str, dict[str, Any]] = {}
        # as sys.action._main_action: the first action with a form, so not a dashboard
        for action in sorted(actions, key=lambda row: (not row.pop("form"), row["id"])):
            openers.setdefault(action["res_model"], action)
        records = []
        for model, action in openers.items():
            if not self.env.registry[model]._search_fields:
                continue
            try:
                found = self.env[model]._find_text(text, limit)
            except AccessError:  # a field of the index is not for this user
                continue
            if found:
                records.append(
                    {"model": model, "name": action["name"], "path": action["path"],
                     "records": found}
                )  # fmt: skip
        named = [
            {key: action[key] for key in ("id", "name", "path")}
            for action in actions
            if all(word in action["name"].lower() for word in words)
        ]
        return {"actions": named[:limit], "records": records}

    @api.private
    def _window_actions(self) -> list[dict[str, Any]]:
        """The window actions that can be opened from anywhere, of models the user may read:
        those that need the record they are opened from are left out."""
        actions = self.env["sys.action"]
        if not actions._access_info("read")[0]:  # not a user of the web client
            return []
        rows = actions.search_read(
            [("type", "=", "window"), ("target", "!=", "new"), ("res_model", "!=", False)],
            ["name", "path", "res_model", "domain", "context", "view_mode"],
        )
        readable: dict[str, bool] = {}
        result = []
        for row in rows:
            model = row["res_model"]
            if model not in readable:
                known = model in self.env.registry and not self.env.registry[model]._abstract
                readable[model] = known and self.env[model]._access_info("read")[0]
            if readable[model] and "active_id" not in f"{row['domain']} {row['context']}":
                row["path"] = row["path"] or f"action-{row['id']}"
                row["form"] = "form" in (row["view_mode"] or "").split(",")
                result.append(row)
        return result

    @api.readonly
    def names(self, records: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """``[{"model", "id", "name"}]`` of ``records`` (``[{"model", "id"}]``, the recent ones
        a browser remembers), in their order, without those deleted or not for the user."""
        wanted = [
            (row["model"], row["id"])
            for row in records[:MAX_NAMES]
            if isinstance(row, dict) and type(row.get("id")) is int and row.get("model")
        ]
        by_model: dict[str, list[int]] = defaultdict(list)
        for model, id_ in wanted:
            by_model[model].append(id_)
        found: dict[tuple[str, int], str] = {}
        for model, ids in by_model.items():
            if model not in self.env.registry or self.env.registry[model]._abstract:
                continue
            if not self.env[model]._access_info("read")[0]:
                continue
            rows = self.env[model].with_context(active_test=False).search_read(
                [("id", "in", ids)], ["display_name"]
            )  # fmt: skip
            found.update(((model, row["id"]), row["display_name"]) for row in rows)
        return [
            {"model": model, "id": id_, "name": found[model, id_]}
            for model, id_ in dict.fromkeys(wanted)
            if (model, id_) in found
        ]
