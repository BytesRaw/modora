# SPDX-License-Identifier: Apache-2.0
"""Stored views (ARCHITECTURE §6.1).

The module loader stores the ``@view`` methods of each installed module as ``sys.view`` rows
(external id ``<module>.<id>``), each with its **own** architecture. The architecture the
client receives is combined from a primary view and its extensions when first read, then
cached per registry, so installing modules in any order gives the same result.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import Any

from modora import _
from modora.exceptions import ValidationError
from modora.orm import api, fields, live, models
from modora.orm.client import VIEW_TYPES
from modora.views.expressions import compile_arch
from modora.views.inheritance import ViewRow, combine, named_views

_CACHE = "views"
_logger = logging.getLogger(__name__)

PLAIN = "without_customizations"
"""Context key: the views as the modules define them (``?studio=off`` in the client)."""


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
    custom = fields.Boolean(
        help="Changes made in the client: they apply after those of every module, and are "
        "switched off when they no longer fit."
    )

    @api.constrains("inherit_id", "mode", "model", "type")
    def _check_inherit(self) -> None:
        for view in self:
            if view.mode == "extension" and not view.inherit_id:
                raise ValidationError(
                    _("View {view}: an extension view needs a parent.", view=view.name)
                )
            parent = view.inherit_id
            if parent and (parent.model, parent.type) != (view.model, view.type):
                raise ValidationError(
                    _(
                        "View {view}: it inherits a {type} view of {model}.",
                        view=view.name,
                        type=parent.type,
                        model=parent.model,
                    )
                )

    # ------------------------------------------------------------ cache upkeep
    def _forget(self) -> None:
        """Views changed: this process forgets the combined ones now, the others when this
        commits (and this one again: another request may have kept the old ones meanwhile)."""
        cache = self.pool.cache
        cache.pop(_CACHE, None)
        live.bump(self.env.cr, live.VIEWS)
        self.env.cr.postrollback.add(lambda: cache.pop(_CACHE, None))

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
        return self._rows_by_model([model_name])[model_name]

    @api.private
    def _rows_by_model(self, model_names: Iterable[str]) -> dict[str, dict[int, ViewRow]]:
        """The active views of several models, first by priority, in one query."""
        names = sorted(set(model_names))
        found: dict[str, dict[int, ViewRow]] = {name: {} for name in names}
        rows = self.sudo().search_read(
            [("model", "in", names)],
            ["name", "model", "type", "arch", "inherit_id", "mode", "priority", "custom"],
            order="priority, id",
        )
        for row in rows:
            found[row["model"]][row["id"]] = ViewRow(
                row["id"],
                row["name"],
                row["type"],
                row["arch"],
                row["inherit_id"] or None,
                row["mode"],
                row["priority"],
                bool(row["custom"]),
            )
        return found

    @api.private
    def _by_external_id(self) -> dict[str, int]:
        """The ids of the views by external id (``module.name``)."""
        rows = self.env["sys.external_id"].sudo().search_read(
            [("model", "=", "sys.view")], ["module", "name", "res_id"]
        )  # fmt: skip
        return {f"{row['module']}.{row['name']}": row["res_id"] for row in rows}

    @api.private
    def _client_view(
        self, model_name: str, view_type: str, view_id: int | str | None = None
    ) -> dict[str, Any] | None:
        """``{"id", "model", "arch"}`` for the client (expressions compiled), cached per
        registry and language; ``None`` when the model has no stored view of the type."""
        if view_id is None:
            return self._client_views([(model_name, view_type, None)])[model_name, view_type, None]
        cache, variant = self._combined()
        key = (model_name, view_type, view_id, variant)
        if key not in cache:
            views = self.sudo()
            if isinstance(view_id, str):
                view = views.env.ref(view_id)
            else:
                view = views.browse(view_id).exists()
            if view and (view.model, view.type, view.mode) != (model_name, view_type, "primary"):
                raise ValueError(f"view {view.name} is not a primary {view_type} view of "
                                 f"{model_name}")  # fmt: skip
            rows = self._rows(model_name) if view else {}
            cache[key] = self._compiled(model_name, rows, view.id) if view else None
        return cache[key]

    @api.private
    def _client_views(
        self, wanted: Iterable[tuple[str, str, str | None]]
    ) -> dict[tuple[str, str, str | None], dict[str, Any] | None]:
        """What :meth:`_client_view` gives, for several ``(model, type, external id)`` at
        once: their number does not change the number of queries. Without an external id, or
        when that view is gone (its module was uninstalled), it is the model's first primary
        view of the type."""
        cache, variant = self._combined()
        wanted = list(dict.fromkeys(wanted))
        missing = [key for key in wanted if (*key, variant) not in cache]
        if missing:
            ids = self._by_external_id() if any(name for _m, _t, name in missing) else {}
            views = self._rows_by_model(model for model, _type, _name in missing)
            for key in missing:
                model_name, view_type, name = key
                rows = views[model_name]
                row = rows.get(ids.get(name, 0)) if name else None
                if name and (row is None or (row.type, row.mode) != (view_type, "primary")):
                    _logger.warning(
                        "there is no %s view %s of %s: the default one is shown",
                        view_type, name, model_name,
                    )  # fmt: skip
                    row = None
                row = row or next(
                    (r for r in rows.values() if (r.type, r.mode) == (view_type, "primary")), None
                )
                cache[(*key, variant)] = row and self._compiled(model_name, rows, row.id)
        return {key: cache[(*key, variant)] for key in wanted}

    def _combined(self) -> tuple[dict[Any, Any], tuple[str, bool]]:
        """The cache of combined views, and what else than the view they depend on."""
        cache: dict[Any, Any] = self.pool.cache.setdefault(_CACHE, {})
        return cache, (self.env.context.get("lang") or "", bool(self.env.context.get(PLAIN)))

    def _compiled(self, model_name: str, rows: dict[int, ViewRow], view_id: int) -> dict[str, Any]:
        from modora.tools.i18n import registry_catalog, translate_arch

        if self.env.context.get(PLAIN):
            rows = {id_: row for id_, row in rows.items() if not row.custom}
        broken: list[tuple[ViewRow, str]] = []
        arch = combine(rows, view_id, self.pool[model_name], broken=broken)
        for row, reason in broken:  # not noticed yet by _check_models
            _logger.warning("customization %s left out: %s", row.name, reason)
        catalog = registry_catalog(self.pool, self.env.context.get("lang") or "")
        compiled = translate_arch(compile_arch(arch), catalog)
        return {"id": view_id, "model": model_name, "arch": compiled}

    @api.private
    def _check_models(self, model_names: Iterable[str], modules: Iterable[str] = ()) -> None:
        """Combine and validate every active primary view of ``model_names`` (after an
        install or upgrade, so a broken extension fails there and not when read), and those
        customized in the client: a customization that no longer fits what the modules define
        is switched off (:meth:`_switch_off`), never an error.

        The views named by the fields of ``modules``' views must exist; a name in a view of
        another module that has gone meanwhile is no error (the default view shows)."""
        customized = self.sudo().search_read([("custom", "=", True)], ["model"])
        broken: list[tuple[ViewRow, str]] = []
        names = {*model_names, *(row["model"] for row in customized)} & set(self.pool.models)
        by_model = self._rows_by_model(names)
        known = self._known_views(by_model, frozenset(modules))
        for model_name, rows in by_model.items():
            for row in rows.values():
                if row.mode == "primary":
                    model = self.pool[model_name]
                    combine(rows, row.id, model, broken=broken, known=known)
        if broken:
            self._switch_off(broken)

    @api.private
    def _known_views(
        self, by_model: dict[str, dict[int, ViewRow]], modules: frozenset[str]
    ) -> dict[str, tuple[str, str, str] | None]:
        """The views that fields may name: the stored ones, and those named by other modules
        than ``modules``, whether they exist or not."""
        known: dict[str, tuple[str, str, str] | None] = {
            name: None
            for rows in by_model.values()
            for row in rows.values()
            if row.custom or row.name.partition(".")[0] not in modules
            for name in named_views(row.arch)
        }
        if not modules:
            return known
        kinds = {
            row["id"]: (row["model"], row["type"], row["mode"])
            for row in self.sudo().search_read([], ["model", "type", "mode"])
        }
        for name, id_ in self._by_external_id().items():
            if id_ in kinds:
                known[name] = kinds[id_]
        return known

    @api.private
    def _switch_off(self, broken: list[tuple[ViewRow, str]]) -> None:
        """Switch off customizations that no longer fit, so the modules' own views show (the
        ``studio`` addon keeps what still fits and tells administrators)."""
        for row, reason in broken:
            _logger.warning("customization %s switched off: %s", row.name, reason)
        self.sudo().browse([row.id for row, _reason in broken]).write({"active": False})
