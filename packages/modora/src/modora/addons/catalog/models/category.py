# SPDX-License-Identifier: Apache-2.0
"""Categories of products: a tree, each found by its path (``Drinks / Hot``)."""

from __future__ import annotations

from typing import Any

from modora import _, ui, view
from modora.exceptions import ValidationError
from modora.orm import api, fields, models


class CatalogCategory(models.Model):
    _name = "catalog.category"
    _description = "Product category"
    _custom_fields = True
    _rec_name = "full_name"
    _order = "full_name, id"

    name = fields.Char(required=True)
    parent_id = fields.Many2one("catalog.category", string="Parent category", ondelete="restrict",
                                index=True)  # fmt: skip
    child_ids = fields.One2many("catalog.category", "parent_id", string="Subcategories")
    full_name = fields.Char(string="Category", compute="_compute_full_name", store=True, index=True)
    product_count = fields.Integer(string="Products", compute="_compute_product_count",
                                   help="Those of its subcategories included.")  # fmt: skip

    @api.depends("name", "parent_id.full_name")
    def _compute_full_name(self) -> None:
        for category in self:
            above = category.parent_id.full_name
            category.full_name = f"{above} / {category.name}" if above else category.name

    @api.depends("child_ids")
    def _compute_product_count(self) -> None:
        ids = [i for i in self.ids if i]
        counts = dict.fromkeys(ids, 0)
        groups = self.env["catalog.product"].read_group(
            [("category_id", "child_of", ids), ("parent_id", "=", False)],
            ["category_id"], ["__count"],
        ) if ids else []  # fmt: skip
        found = {row["category_id"]: row["__count"] for row in groups}
        for id_, chain in self.browse(list(found))._ancestors().items():
            for above in chain:
                if above in counts:
                    counts[above] += found[id_]
        for category in self:
            category.product_count = counts.get(category.id, 0)

    @api.private
    def _ancestors(self) -> dict[int, list[int]]:
        """``{id: [its own id, its parent's, …]}``, one query for each level."""
        parents: dict[int, int] = {}
        level = self
        while level:
            parents.update({c.id: c.parent_id.id or 0 for c in level})
            level = level.mapped("parent_id").filtered(lambda c: c.id not in parents)
        result = {}
        for id_ in self.ids:
            chain = [id_]
            while (parent := parents.get(chain[-1])) and parent not in chain:
                chain.append(parent)
            result[id_] = chain
        return result

    @api.constrains("parent_id")
    def _check_parent(self) -> None:
        for category in self:
            seen, parent = {category.id}, category.parent_id
            while parent:
                if parent.id in seen:
                    raise ValidationError(_("%s cannot be in itself.", category.name))
                seen.add(parent.id)
                parent = parent.parent_id

    def name_create(self, name: str) -> list[Any]:
        """A category from its path: those above it that do not exist are made too."""
        parent, parts = self.browse(), [part.strip() for part in name.split("/")]
        for part in filter(None, parts):
            found = self.search([("name", "=ilike", part), ("parent_id", "=", parent.id or False)],
                                limit=1)  # fmt: skip
            parent = found or self.create({"name": part, "parent_id": parent.id or False})
        return [parent.id, parent.display_name]

    @view(id="category_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("full_name"), ui.field("product_count"), ui.custom_fields())

    @view(id="category_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(ui.sheet(
            ui.stat_buttons(
                ui.stat_button("catalog.action_category_products", type="action",
                               string="Products", icon="box", count="product_count"),
            ),
            ui.group(ui.field("name"),
                     ui.field("parent_id", domain="[('id', '!=', id)]"),
                     ui.custom_fields(), name="main"),
        ))  # fmt: skip

    @view(id="category_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(ui.field("full_name"), ui.field("parent_id"), ui.group_by("parent_id"),
                         ui.custom_fields())  # fmt: skip
