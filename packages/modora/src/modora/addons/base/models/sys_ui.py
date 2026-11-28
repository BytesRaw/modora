# SPDX-License-Identifier: Apache-2.0
"""Menus and window actions (stored by data files; the web client reads them, PLAN P6.4)."""

from __future__ import annotations

from modora.exceptions import ValidationError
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
