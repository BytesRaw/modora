# SPDX-License-Identifier: Apache-2.0
"""Menus and window actions (stored by data files; the web client reads them)."""

from __future__ import annotations

from typing import Any

from modora.exceptions import MissingError, ValidationError
from modora.orm import api, fields, models

ACTION_TYPES = [("window", "Window"), ("url", "URL"), ("server", "Server")]


class SysAction(models.Model):
    _name = "sys.action"
    _description = "Action"
    _order = "name, id"

    name = fields.Char(required=True)
    type = fields.Selection(ACTION_TYPES, default="window", required=True)
    res_model = fields.Char(string="Model", help="Model a window action opens.")
    view_mode = fields.Char(default="list,form", help="View types, comma-separated.")
    domain = fields.Json(help="Domain applied to the records shown.")
    context = fields.Json(help="Context given to the views.")
    target = fields.Selection(
        [("current", "Main area"), ("new", "Dialog")], default="current", required=True
    )
    url = fields.Char(help="Address opened by a URL action.")
    method = fields.Char(help="Public model method called by a server action.")
    help = fields.Html(help="Shown when the action has no records.")

    @api.constrains("type", "res_model", "url", "method")
    def _check_type(self) -> None:
        for action in self:
            if action.type in ("window", "server") and not action.res_model:
                raise ValidationError(
                    f"Action {action.name}: a {action.type} action needs a model."
                )
            if action.type == "url" and not action.url:
                raise ValidationError(f"Action {action.name}: a URL action needs a URL.")
            if action.type == "server" and not action.method:
                raise ValidationError(f"Action {action.name}: a server action needs a method.")

    @api.readonly
    def load_action(self, ref: int | str) -> dict[str, Any]:
        """The action with id or external id ``ref``, as the web client opens it."""
        if isinstance(ref, str) and not ref.isdigit():
            action = self.env.ref(ref, raise_if_not_found=False)
            if action is None or action._name != self._name:
                raise MissingError(f"Action {ref} not found.")
        else:
            action = self.browse(int(ref)).exists()
            if not action:
                raise MissingError(f"Action {ref} not found.")
        fields_ = ["name", "type", "res_model", "view_mode", "domain", "context", "target",
                   "url", "method", "help"]  # fmt: skip
        return action.read(fields_)[0]


class SysMenu(models.Model):
    _name = "sys.menu"
    _description = "Menu"
    _order = "sequence, id"

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    parent_id = fields.Many2one("sys.menu", ondelete="cascade", index=True)
    child_ids = fields.One2many("sys.menu", "parent_id", string="Submenus")
    action_id = fields.Many2one("sys.action", ondelete="set null")
    group_ids = fields.Many2many("auth.group", help="Groups that see the menu (empty: every user).")
    icon = fields.Char()
    active = fields.Boolean(default=True)

    @api.readonly
    def load_menus(self) -> list[dict[str, Any]]:
        """The tree of active menus the user may see (a menu with groups is shown to their
        members; a menu without an action shows when it has visible submenus)."""
        groups = None if self.env.su else self.env.user.sudo()._effective_group_ids()
        rows = self.search_read([], ["name", "parent_id", "action_id", "icon", "group_ids"])
        children: dict[int | None, list[dict[str, Any]]] = {}
        for row in rows:
            if (
                groups is not None
                and row["group_ids"]
                and not groups.intersection(row["group_ids"])
            ):
                continue
            node = {"id": row["id"], "name": row["name"], "icon": row["icon"],
                    "action_id": row["action_id"], "children": []}  # fmt: skip
            children.setdefault(row["parent_id"], []).append(node)

        def build(parent: int | None) -> list[dict[str, Any]]:
            result = []
            for node in children.get(parent, []):
                node["children"] = build(node["id"])
                if node["action_id"] or node["children"]:
                    result.append(node)
            return result

        return build(None)

    @api.constrains("parent_id")
    def _check_parent(self) -> None:
        for menu in self:
            seen = {menu.id}
            parent = menu.parent_id
            while parent:
                if parent.id in seen:
                    raise ValidationError(f"Menu {menu.name} cannot be its own parent.")
                seen.add(parent.id)
                parent = parent.parent_id
