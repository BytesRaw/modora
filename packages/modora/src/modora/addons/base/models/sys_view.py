# SPDX-License-Identifier: Apache-2.0
"""Stored views (ARCHITECTURE §6.1).

The module loader stores the ``@view`` methods of each installed module as ``sys.view`` rows
(external id ``<module>.<id>``), each with its **own** architecture. The architecture the
client receives is combined from a primary view and its extensions when first read, then
cached per registry, so installing modules in any order gives the same result.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from modora.exceptions import ValidationError
from modora.orm import api, fields, models
from modora.orm.client import VIEW_TYPES
from modora.views.expressions import compile_arch
from modora.views.inheritance import ViewRow, combine

_CACHE = "views"


class SysView(models.Model):
    _name = "sys.view"
    _description = "View"
    _order = "model, priority, id"

    name = fields.Char(required=True, help="The view's external id.")
    model = fields.Char(required=True, index=True)
    type = fields.Selection([(t, t.capitalize()) for t in VIEW_TYPES], required=True)
    arch = fields.Json(required=True, help="The view's own architecture or changes.")
    inherit_id = fields.Many2one("sys.view", ondelete="cascade", index=True)
    inherit_children_ids = fields.One2many("sys.view", "inherit_id", string="Inheriting views")
    mode = fields.Selection(
        [("primary", "Primary"), ("extension", "Extension")], default="primary", required=True
    )
    priority = fields.Integer(default=16)
    active = fields.Boolean(default=True)

    @api.constrains("inherit_id", "mode", "model", "type")
    def _check_inherit(self) -> None:
        for view in self:
            if view.mode == "extension" and not view.inherit_id:
                raise ValidationError(f"View {view.name}: an extension view needs a parent.")
            parent = view.inherit_id
            if parent and (parent.model, parent.type) != (view.model, view.type):
                raise ValidationError(
                    f"View {view.name}: it inherits a {parent.type} view of {parent.model}."
                )

    # ------------------------------------------------------------ cache upkeep
    def _forget(self) -> None:
        self.pool.cache.pop(_CACHE, None)

    def create(self, vals_list: Any) -> Any:
        records = super().create(vals_list)
        self._forget()
        return records

    def write(self, vals: Any) -> bool:
        result = super().write(vals)
        self._forget()
        return result

    def unlink(self) -> bool:
        result = super().unlink()
        self._forget()
        return result

    # ------------------------------------------------------------ combining
    @api.private
    def _rows(self, model_name: str) -> dict[int, ViewRow]:
        rows = self.sudo().search_read(
            [("model", "=", model_name)],
            ["name", "type", "arch", "inherit_id", "mode", "priority"],
            order="priority, id",
        )
        return {
            row["id"]: ViewRow(
                row["id"],
                row["name"],
                row["type"],
                row["arch"],
                row["inherit_id"] or None,
                row["mode"],
                row["priority"],
            )
            for row in rows
        }

    @api.private
    def _client_view(
        self, model_name: str, view_type: str, view_id: int | str | None = None
    ) -> dict[str, Any] | None:
        """``{"id", "model", "arch"}`` for the client (expressions compiled), cached per
        registry and language; ``None`` when the model has no stored view of the type."""
        lang = self.env.context.get("lang") or ""
        key = (model_name, view_type, view_id, lang)
        cache: dict[Any, Any] = self.pool.cache.setdefault(_CACHE, {})
        if key in cache:
            return cache[key]
        views = self.sudo()
        if isinstance(view_id, str):
            view = views.env.ref(view_id)
        elif view_id:
            view = views.browse(view_id).exists()
        else:
            view = views.search(
                [("model", "=", model_name), ("type", "=", view_type), ("mode", "=", "primary")],
                limit=1,
            )
        if not view:
            result = None
        else:
            if (view.model, view.type, view.mode) != (model_name, view_type, "primary"):
                raise ValueError(f"view {view.name} is not a primary {view_type} view of "
                                 f"{model_name}")  # fmt: skip
            rows = self._rows(model_name)
            arch = combine(rows, view.id, self.pool[model_name])
            from modora.tools.i18n import registry_catalog, translate_arch

            compiled = translate_arch(compile_arch(arch), registry_catalog(self.pool, lang))
            result = {"id": view.id, "model": model_name, "arch": compiled}
        cache[key] = result
        return result

    @api.private
    def _check_models(self, model_names: Iterable[str]) -> None:
        """Combine and validate every active primary view of ``model_names`` (after an
        install or upgrade, so a broken extension fails there and not when read)."""
        for model_name in sorted(set(model_names)):
            if model_name not in self.pool:
                continue
            rows = self._rows(model_name)
            for row in rows.values():
                if row.mode == "primary":
                    combine(rows, row.id, self.pool[model_name])
