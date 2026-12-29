# SPDX-License-Identifier: Apache-2.0
"""The menus as they were arranged in the client (ARCHITECTURE §6.6).

A ``studio.menu`` holds what was changed about one ``sys.menu``. The menu itself stays as its
module defines it, and is written by the module's upgrades as before; the changes are put on
top when the client loads the menus. A menu made in the client is a ``sys.menu`` of its own,
with an action of its own.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from modora import _
from modora.addons.base.models.sys_view import PLAIN
from modora.addons.studio.models.customization import check_studio
from modora.exceptions import ValidationError
from modora.orm import api, fields, models
from modora.orm.commands import Command

_CHANGES = frozenset({"name", "parent_id", "sequence", "hidden", "group_ids"})
_NEW = frozenset({"key", "name", "parent_id", "sequence", "group_ids", "model", "domain", "rules",
                  "dashboard"})  # fmt: skip
MAX_MENUS = 2000


def arranged(
    rows: Sequence[Mapping[str, Any]], changes: Mapping[int, Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Menu ``rows`` (in order) with the ``changes`` by menu id, in their new order. A place
    that is gone, or below the menu itself, is not used: the menu stays in its module's."""
    found = {row["id"]: {**row, **changes.get(row["id"], {})} for row in rows}
    for row in rows:
        if "parent_id" not in changes.get(row["id"], {}):
            continue
        above, seen = found[row["id"]]["parent_id"], {row["id"]}
        while above in found and above not in seen:
            seen.add(above)
            above = found[above]["parent_id"]
        if above is not None:  # it leads nowhere, or round in a circle
            found[row["id"]]["parent_id"] = row["parent_id"]
    return sorted(found.values(), key=lambda row: (row["sequence"] or 0, row["id"]))


class StudioMenu(models.Model):
    _name = "studio.menu"
    _description = "Changed Menu"

    menu_id = fields.Many2one("sys.menu", "Menu", required=True, ondelete="cascade", index=True)
    changes = fields.Json()
    made = fields.Boolean(help="The menu was made in the client: it belongs to no module.")
    rules = fields.Json(help="The rules its records are chosen by, as the editor shows them.")

    _menu_unique = models.UniqueIndex("menu_id", message="A menu has one set of changes.")

    @api.model
    @api.private
    def _changes(self) -> dict[int, dict[str, Any]]:
        """What was changed, by menu."""
        rows = self.sudo().search_read([("changes", "!=", None)], ["menu_id", "changes"])
        return {row["menu_id"]: row["changes"] for row in rows if row["changes"]}

    @api.model
    @api.readonly
    @api.tool(listed=True)
    def load(self) -> dict[str, Any]:
        """What the menu editor needs: ``{"menus", "groups", "models"}``. A menu is ``{"id",
        "name", "parent_id", "sequence", "hidden", "group_ids", "opens", "made", "changed",
        "original"}``, in order; ``original`` is what its module says."""
        check_studio(self.env)
        rows = self.env["sys.menu"].sudo().search_read(
            [], ["name", "sequence", "parent_id", "action_id", "group_ids"]
        )  # fmt: skip
        for row in rows:
            row["hidden"] = False
        changes = self._changes()
        original = {row["id"]: {key: row[key] for key in sorted(_CHANGES)} for row in rows}
        made = set(self.sudo().search([("made", "=", True)]).mapped("menu_id").ids)
        actions = {row["id"]: row for row in self.env["sys.action"].sudo().search_read(
            [("id", "in", sorted({r["action_id"] for r in rows if r["action_id"]}))],
            ["name", "res_model"],
        )}  # fmt: skip
        menus = []
        for row in arranged(rows, changes):
            action = actions.get(row.pop("action_id"))
            menus.append({**row, "opens": action and action["name"], "made": row["id"] in made,
                          "changed": row["id"] in changes, "original": original[row["id"]]})  # fmt: skip
        groups = self.env["auth.group"].sudo().search([], order="name")
        return {"menus": menus, "groups": [[g.id, g.display_name] for g in groups],
                "models": self._openable()}  # fmt: skip

    @api.model
    @api.private
    def _openable(self) -> list[list[str]]:
        """The models a new menu may open: those with records the user may read, by label."""
        choices = self.env["sys.action"].fields_get(["res_model"])["res_model"]["selection"]
        return [
            [name, label] for name, label in choices
            if not getattr(self.env.registry[name], "_transient", False)
            and self.env[name]._access_info("read")[0]
        ]  # fmt: skip

    @api.model
    @api.tool(confirm=True, listed=True)
    def apply(self, changes: Mapping[str, Any]) -> dict[str, Any]:
        """Change the menus for everyone, and return what :meth:`load` does::

            {"set": {menu: {"name", "parent_id", "sequence", "hidden", "group_ids"}},
             "add": [{"key", "name", "parent_id", "sequence", "group_ids", "model", "domain",
                      "rules", "dashboard"}],
             "delete": [menu], "restore": [menu]}

        A new menu opens the records of ``model`` matching ``domain``, or with ``dashboard`` a
        new dashboard about them, to be filled; without a model it is a heading (or an app) for
        others. ``key`` is a negative number that stands for it as a
        ``parent_id`` in the same call. ``set`` holds only what is different now; ``delete``
        takes menus made here; ``restore`` drops every change of a menu."""
        check_studio(self.env)
        if not isinstance(changes, Mapping) or set(changes) - {"set", "add", "delete", "restore"}:
            raise ValidationError(_("Unknown changes of the menus."))
        rows = {row["id"]: row for row in self.env["sys.menu"].sudo().search_read(
            [], ["name", "sequence", "parent_id", "group_ids"]
        )}  # fmt: skip
        own = self.sudo().search([])
        by_menu = {row.menu_id.id: row for row in own}
        for menu_id in changes.get("restore") or []:
            if menu_id in by_menu:
                by_menu[menu_id].changes = None
        self._delete(by_menu, changes.get("delete") or [])
        made: dict[int, int] = {}  # the ids of the new menus by their keys
        for values in changes.get("add") or []:
            self._add(rows, made, values)
        self._set(rows, by_menu, made, changes.get("set") or {})
        own.exists().filtered(lambda row: not row.made and not row.changes).unlink()
        self.env["sys.bus"].sudo()._send_many([("broadcast", "menus/changed", {})])
        return self.load()

    @api.model
    @api.private
    def _set(
        self, rows: Mapping[int, Any], by_menu: dict[int, Any], made: Mapping[int, int], changes: Any
    ) -> None:  # fmt: skip
        if not isinstance(changes, Mapping) or len(changes) > MAX_MENUS:
            raise ValidationError(_("Unknown changes of the menus."))
        new = []
        for key, given in changes.items():
            menu_id = int(key) if str(key).isdigit() else 0
            if menu_id not in rows:
                raise ValidationError(_("This menu does not exist any more. Reload the menus."))
            values = given
            if isinstance(given, Mapping) and given.get("parent_id") in made:
                values = {**given, "parent_id": made[given["parent_id"]]}
            row = by_menu.get(menu_id)
            changed = {**((row and row.changes) or {}), **self._checked(rows, values)}
            defined = {**rows[menu_id], "hidden": False}  # what is as its module says is no change
            kept = {name: value for name, value in changed.items() if value != defined[name]}
            if row is not None:
                row.changes = kept or None
            elif kept:
                new.append({"menu_id": menu_id, "changes": kept})
        self.sudo().create(new)
        every = self._changes()
        parents = {
            menu_id: every.get(menu_id, {}).get("parent_id", row["parent_id"])
            for menu_id, row in rows.items()
        }
        for menu_id in parents:
            seen, above = {menu_id}, parents[menu_id]
            while above is not None:
                if above in seen:
                    raise ValidationError(_("A menu cannot be placed below itself."))
                seen.add(above)
                above = parents.get(above)

    @api.model
    @api.private
    def _checked(self, rows: Mapping[int, Any], values: Any) -> dict[str, Any]:
        if not isinstance(values, Mapping) or set(values) - _CHANGES:
            raise ValidationError(_("Unknown changes of a menu."))
        found = dict(values)
        if "name" in found and not str(found["name"] or "").strip():
            raise ValidationError(_("A menu needs a name."))
        if "name" in found:
            found["name"] = str(found["name"]).strip()
        if found.get("parent_id") is not None and found["parent_id"] not in rows:
            raise ValidationError(_("The menu above it does not exist any more."))
        if "sequence" in found and type(found["sequence"]) is not int:
            raise ValidationError(_("The order of a menu is a number."))
        if "hidden" in found:
            found["hidden"] = bool(found["hidden"])
        if "group_ids" in found:
            groups = found["group_ids"]
            if not isinstance(groups, list) or not all(type(g) is int for g in groups):
                raise ValidationError(_("The groups of a menu are a list."))
            found["group_ids"] = self.env["auth.group"].sudo().browse(groups).exists().ids
            if groups and not found["group_ids"]:
                raise ValidationError(_("These groups do not exist any more."))
        return found

    @api.model
    @api.private
    def _add(self, rows: dict[int, Any], made: dict[int, int], values: Any) -> None:
        if not isinstance(values, Mapping) or set(values) - _NEW:
            raise ValidationError(_("Unknown settings of a new menu."))
        parent: Any = values.get("parent_id")
        siblings = [row["sequence"] or 0 for row in rows.values() if row["parent_id"] == parent]
        checked = self._checked(rows, {
            "name": values.get("name"), "parent_id": made.get(parent, parent),
            "sequence": values.get("sequence", max(siblings, default=0) + 10),
            "group_ids": values.get("group_ids") or [],
        })  # fmt: skip
        action = None
        if model := str(values.get("model") or ""):
            domain = values.get("domain") or []
            action = self._action(checked["name"], model, domain, bool(values.get("dashboard")))
        menu = self.env["sys.menu"].sudo().create({
            **checked, "group_ids": [Command.set(checked["group_ids"])],
            "action_id": action and action.id,
        })  # fmt: skip
        rows[menu.id] = {**checked, "id": menu.id}
        if type(values.get("key")) is int:
            made[values["key"]] = menu.id
        self.sudo().create({"menu_id": menu.id, "made": True, "rules": values.get("rules")})

    @api.model
    @api.private
    def _action(self, name: str, model: str, domain: list[Any], dashboard: bool = False) -> Any:
        """The action of a new menu: the records of ``model`` matching ``domain``, or a
        ``dashboard`` of its own about them."""
        if model not in {one for one, _label in self._openable()}:
            raise ValidationError(_("Choose what the menu opens."))
        self.env[model].search(domain, limit=1)  # a wrong domain is refused here
        if dashboard:
            shown = self.env["studio.customization"]._new_dashboard(model)
            return self.env["sys.action"].sudo().create({
                "name": name, "type": "window", "res_model": model, "domain": domain,
                "view_mode": "dashboard", "view_id": shown.id,
            })  # fmt: skip
        board = (
            self.env["sys.view"]
            .sudo()
            .search(
                [("model", "=", model), ("mode", "=", "primary"), ("type", "=", "kanban")], limit=1
            )
        )
        return self.env["sys.action"].sudo().create({
            "name": name, "type": "window", "res_model": model, "domain": domain,
            "view_mode": "list,kanban,form" if board else "list,form",
        })  # fmt: skip

    @api.model
    @api.private
    def _delete(self, by_menu: dict[int, Any], menu_ids: Any) -> None:
        for menu_id in menu_ids:
            row = by_menu.get(menu_id)
            if row is None or not row.made:
                raise ValidationError(_("A menu of a module can be hidden, not deleted."))
            menu, action = row.menu_id, row.menu_id.action_id
            shown = action.view_id
            if self.env["sys.menu"].sudo().search([("parent_id", "=", menu.id)], limit=1):
                raise ValidationError(
                    _("{menu} has menus below it. Move them first.", menu=menu.name)
                )
            del by_menu[menu_id]
            menu.unlink()
            if action and not self.env["sys.menu"].sudo().search(
                [("action_id", "=", action.id)], limit=1
            ):
                action.unlink()
                self.env["studio.customization"]._of(shown).filtered("generated").view_id.unlink()


class SysMenuStudio(models.Model):
    _inherit = "sys.menu"

    @api.private
    def _menu_rows(self) -> list[dict[str, Any]]:
        parent: Any = super()
        rows = parent._menu_rows()
        if self.env.context.get(PLAIN):
            return rows
        changes = self.env["studio.menu"]._changes()
        if not changes:
            return rows
        return [row for row in arranged(rows, changes) if not row.get("hidden")]
