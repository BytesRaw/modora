# SPDX-License-Identifier: Apache-2.0
"""Products: goods, services and bundles, and their variants (ARCHITECTURE §5.9).

A variant is a product too: ``parent_id`` is the product it is a variant of. What both share
(:data:`SHARED`) is written on the product and copied to its variants, so that a list, a filter
or a price reads one row. Variants are made when they are first used (:meth:`_variants`).
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Sequence
from typing import Any

from modora import _, ui, view
from modora.exceptions import UserError, ValidationError
from modora.orm import Command, api, fields, models
from modora.tools import amounts

KINDS = [("goods", "Goods"), ("service", "Service"), ("bundle", "Bundle")]
SHARED = (
    "kind", "category_id", "unit_id", "currency_id", "sale_tax_ids", "purchase_tax_ids",
    "can_sell", "can_buy", "description", "company_id",
)  # fmt: skip
"""What a variant has from its product."""
PRODUCTS = "catalog.group_products"
VARIANTS = "catalog.group_variants"
PACKAGES = "catalog.group_packages"


def _default_unit(model: Any) -> Any:
    unit = model.env.ref("catalog.unit_piece", raise_if_not_found=False)
    return (unit or model.env["catalog.unit"].search([], limit=1)).id or False


def _default_currency(model: Any) -> Any:
    return model.env.company.currency_id.id or False


def _default_taxes(field: str) -> Any:
    def default(model: Any) -> Any:
        tax = model.env.company[field]
        return [Command.set(tax.ids)]

    return default


class CatalogProduct(models.Model):
    _name = "catalog.product"
    _description = "Product"
    _custom_fields = True
    _order = "name, id"
    _search_fields = ("name", "code", "barcode")

    name = fields.Char(required=True, index=True)
    kind = fields.Selection(KINDS, default="goods", required=True)
    code = fields.Char(string="Reference", index=True, copy=False,
                       help="Your own number of the product.")  # fmt: skip
    barcode = fields.Char(copy=False)
    active = fields.Boolean(default=True)
    category_id = fields.Many2one("catalog.category", string="Category", ondelete="restrict",
                                  index=True)  # fmt: skip
    unit_id = fields.Many2one("catalog.unit", string="Unit", required=True, default=_default_unit,
                              ondelete="restrict")  # fmt: skip
    company_id = fields.Many2one("org.company", string="Company", ondelete="restrict",
                                 help="Empty: for all companies.")  # fmt: skip
    can_sell = fields.Boolean(string="Can be sold", default=True)
    can_buy = fields.Boolean(string="Can be bought", default=True)
    description = fields.Text(help="Printed on quotations, orders and invoices.")
    image = fields.Binary(string="Picture", attachment=True)

    currency_id = fields.Many2one("locale.currency", string="Currency", required=True,
                                  default=_default_currency, ondelete="restrict")  # fmt: skip
    price = fields.Monetary(string="Price", help="For one unit, before any price list.")
    cost = fields.Monetary(groups=PRODUCTS, help="What one unit costs you.")
    sale_tax_ids = fields.Many2many(
        "catalog.tax", string="Taxes when sold", relation="catalog_product_sale_tax_rel",
        default=_default_taxes("sale_tax_id"),
    )  # fmt: skip
    purchase_tax_ids = fields.Many2many(
        "catalog.tax", string="Taxes when bought", relation="catalog_product_purchase_tax_rel",
        default=_default_taxes("purchase_tax_id"),
    )  # fmt: skip

    parent_id = fields.Many2one("catalog.product", string="Variant of", ondelete="cascade",
                                index=True, copy=False)  # fmt: skip
    variant_ids = fields.One2many("catalog.product", "parent_id", string="Variants")
    variant_count = fields.Integer(string="Variants used", compute="_compute_variant_count")
    value_ids = fields.Many2many("catalog.attribute.value", string="Variant options",
                                 readonly=True, copy=False)  # fmt: skip
    options = fields.Char(copy=False, help="Of a variant, as files have them: "
                                           "“Colour: Red, Size: L”.")  # fmt: skip
    variant_key = fields.Char(readonly=True, copy=False)
    attribute_ids = fields.One2many("catalog.product.attribute", "product_id", copy=True,
                                    string="Comes in", groups=VARIANTS)  # fmt: skip
    extra_ids = fields.One2many("catalog.product.extra", "product_id", copy=True,
                                string="Extra prices", groups=VARIANTS)  # fmt: skip
    has_options = fields.Boolean(string="Has variants", compute="_compute_has_options", store=True,
                                 help="A variant of it is sold, not the product itself.")  # fmt: skip

    item_ids = fields.One2many("catalog.bundle.item", "bundle_id", string="Parts", copy=True)
    parts_price = fields.Monetary(string="Price of the parts", compute="_compute_parts_price")
    package_ids = fields.One2many("catalog.package", "product_id", string="Packages",
                                  groups=PACKAGES)  # fmt: skip
    supplier_ids = fields.One2many("catalog.supplier", "product_id", string="Suppliers",
                                   groups=PRODUCTS)  # fmt: skip

    _barcode_unique = models.UniqueIndex("barcode", message="Another product has this barcode.")
    _variant_unique = models.UniqueIndex(
        "parent_id", "variant_key", message="A product has one variant for the same options."
    )
    _price_positive = models.Constraint("price >= 0", "A price is not less than zero.")

    # ------------------------------------------------------------ computes
    @api.depends("name", "code")
    def _compute_display_name(self) -> None:
        for product in self:
            product.display_name = (
                f"[{product.code}] {product.name}" if product.code else product.name or ""
            )

    @api.depends("attribute_ids")
    def _compute_has_options(self) -> None:
        for product in self:
            product.has_options = bool(product.attribute_ids)

    @api.depends("variant_ids")
    def _compute_variant_count(self) -> None:
        for product in self:
            product.variant_count = len(product.variant_ids)

    @api.depends("item_ids.quantity", "item_ids.product_id.price",
                 "item_ids.product_id.currency_id", "currency_id")  # fmt: skip
    def _compute_parts_price(self) -> None:
        for product in self:
            product.parts_price = amounts.add(
                item.product_id.currency_id.convert(item.product_id.price * item.quantity,
                                                    product.currency_id)
                for item in product.item_ids if item.product_id and product.currency_id
            )  # fmt: skip

    # ------------------------------------------------------------ rules
    @api.constrains("parent_id")
    def _check_parent(self) -> None:
        for product in self:
            if product.parent_id.parent_id or product.parent_id == product:
                raise ValidationError(_("%s is a variant itself.", product.parent_id.name))

    @api.constrains("barcode")
    def _check_barcode(self) -> None:
        codes = [product.barcode for product in self if product.barcode]
        packages = self.env["catalog.package"].sudo()
        used = packages.search([("barcode", "in", codes)], limit=1) if codes else packages
        if used:
            raise ValidationError(
                _("The barcode {code} is that of a package of {product}.",
                  code=used.barcode, product=used.product_id.name)
            )  # fmt: skip

    # ------------------------------------------------------------ writing
    def create(self, vals_list: Any) -> Any:
        rows = [_clean(vals) for vals in vals_list]
        self._read_options(rows)
        return super().create(self._from_parents(rows))

    def write(self, vals: dict[str, Any]) -> bool:
        vals = _clean(vals)
        variants = self.filtered("parent_id")
        if variants:
            own = [name for name in (*SHARED, "name", "price", "options", "parent_id")
                   if name in vals and any(_differs(v, name, vals[name]) for v in variants)]  # fmt: skip
            if own:
                raise UserError(
                    _("{fields} of {variant}: change the product it is a variant of.",
                      fields=", ".join(self._fields[name].string for name in own),
                      variant=variants[:1].name)
                )  # fmt: skip
        result = super().write(vals)
        products = self - variants
        shared = {name: vals[name] for name in SHARED if name in vals}
        if products and (shared or not vals.keys().isdisjoint(("name", "price", "active"))):
            every = products.sudo().with_context(active_test=False).mapped("variant_ids")
            if every and shared:
                every._write_each([shared] * len(every))
            if every and "name" in vals:
                every._name_variants()
            if every and "price" in vals:
                products._price_variants()
            if every and vals.get("active") is False:
                every._write_each([{"active": False}] * len(every))
        return result

    @api.private
    def _from_parents(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The values of new products, those of variants with what they share."""
        ids = {vals["parent_id"] for vals in rows if vals.get("parent_id")}
        for vals in rows:
            if vals.get("options") and not vals.get("parent_id"):
                raise UserError(
                    _("%s has options, but no product it is a variant of.",
                      vals.get("name") or vals["options"])
                )  # fmt: skip
        if not ids:
            return rows
        parents = {parent.id: parent for parent in self.sudo().browse(sorted(ids))}
        shared = {id_: parent._shared_values() for id_, parent in parents.items()}
        chosen: dict[int, list[int]] = {
            index: [i for command in vals["value_ids"] if command[0] == "set" for i in command[2]]
            for index, vals in enumerate(rows) if vals.get("parent_id") and vals.get("value_ids")
        }  # fmt: skip
        Value = self.env["catalog.attribute.value"].sudo()
        values = {v.id: v for v in Value.browse(sorted(set().union(*chosen.values())))}
        result = []
        for index, vals in enumerate(rows):
            parent_id = vals.get("parent_id")
            if parent_id:
                if not chosen.get(index):
                    raise UserError(_("Give the options of the variant of %s.",
                                      parents[parent_id].name))  # fmt: skip
                found = Value.browse([values[i].id for i in chosen[index]])
                vals = {**vals, **shared[parent_id], "variant_key": _key(found.ids),
                        "price": parents[parent_id]._price_with(found),
                        **parents[parent_id]._called_with(found)}  # fmt: skip
            result.append(vals)
        return result

    @api.private
    def _shared_values(self) -> dict[str, Any]:
        self.ensure_one()
        values: dict[str, Any] = {}
        for name in SHARED:
            value = self[name]
            kind = self._fields[name].type
            if kind == "many2many":
                values[name] = [Command.set(value.ids)]
            else:
                values[name] = value.id if kind == "many2one" else value
        return values

    # ------------------------------------------------------------ variants
    @api.private
    def _read_options(self, rows: list[dict[str, Any]]) -> None:
        """Turn the ``options`` of new variants (``Colour: Red, Size: L``) into their values, in
        place: attributes and values that do not exist yet are made, and added to what their
        product comes in."""
        parsed: dict[int, list[tuple[str, str]]] = {}
        for index, vals in enumerate(rows):
            if vals.get("options") and vals.get("parent_id") and not vals.get("value_ids"):
                pairs = [part.partition(":") for part in re.split("[,،]", str(vals["options"]))]
                parsed[index] = [(a.strip(), v.strip()) for a, _colon, v in pairs]
                if not all(a and v for a, v in parsed[index]):
                    raise UserError(_("Options are written “Colour: Red, Size: L”, not “%s”.",
                                      vals["options"]))  # fmt: skip
        if not parsed:
            return
        wanted: dict[str, dict[str, str]] = defaultdict(dict)  # lower case: as written first
        names: dict[str, str] = {}
        for pairs in parsed.values():
            for attribute, value in pairs:
                names.setdefault(attribute.lower(), attribute)
                wanted[attribute.lower()].setdefault(value.lower(), value)
        attributes = self.env["catalog.attribute"]
        known = {a.name.lower(): a for a in attributes.search([])}
        new = [name for key, name in names.items() if key not in known]
        if new:
            known.update({a.name.lower(): a
                          for a in attributes.create([{"name": name} for name in new])})  # fmt: skip
        Value = self.env["catalog.attribute.value"]
        ids = [known[key].id for key in wanted]
        values = {(v.attribute_id.id, v.name.lower()): v.id
                  for v in Value.search([("attribute_id", "in", ids)])}  # fmt: skip
        new_values = [
            {"attribute_id": known[key].id, "name": name}
            for key, found in wanted.items() for low, name in found.items()
            if (known[key].id, low) not in values
        ]  # fmt: skip
        if new_values:
            values.update({(v.attribute_id.id, v.name.lower()): v.id
                           for v in Value.create(new_values)})  # fmt: skip
        comes_in: dict[int, set[int]] = defaultdict(set)
        for index, pairs in parsed.items():
            found = [values[known[a.lower()].id, v.lower()] for a, v in pairs]
            rows[index]["value_ids"] = [Command.set(found)]
            comes_in[rows[index]["parent_id"]].update(found)
        self.sudo().browse(sorted(comes_in))._come_in(comes_in)

    @api.private
    def _come_in(self, wanted: dict[int, set[int]]) -> None:
        """Add values to what products come in: ``{product id: value ids}``."""
        lines = {
            (line.product_id.id, line.attribute_id.id): line
            for line in self.mapped("attribute_ids")
        }
        values = self.env["catalog.attribute.value"].browse(sorted(set().union(*wanted.values())))
        by_attribute = {value.id: value.attribute_id.id for value in values}
        new: dict[tuple[int, int], list[int]] = defaultdict(list)
        for product_id, ids in wanted.items():
            for id_ in sorted(ids):
                key = product_id, by_attribute[id_]
                if key not in lines or id_ not in lines[key].value_ids.ids:
                    new[key].append(id_)
        for key in new.keys() & lines.keys():
            lines[key].write({"value_ids": [Command.link(id_) for id_ in new[key]]})
        self.env["catalog.product.attribute"].create([
            {"product_id": product_id, "attribute_id": attribute_id,
             "value_ids": [Command.set(ids)]}
            for (product_id, attribute_id), ids in new.items()
            if (product_id, attribute_id) not in lines
        ])  # fmt: skip

    @api.private
    def _called_with(self, values: Any) -> dict[str, str]:
        """The name of the variant of this product with the options ``values``."""
        values = values.sorted(lambda v: (v.attribute_id.sequence, v.attribute_id.id))
        text = ", ".join(value.name for value in values)
        return {"name": f"{self.name} ({text})",
                "options": ", ".join(value.display_name for value in values)}  # fmt: skip

    @api.private
    def _name_variants(self) -> None:
        """Variants are called after their product and their options."""
        variants = self.sudo().filtered("parent_id")
        variants._write_each([v.parent_id._called_with(v.value_ids) for v in variants])

    @api.private
    def _price_variants(self) -> None:
        """A variant costs what its product does and the extras of its options."""
        variants = self.sudo().with_context(active_test=False).mapped("variant_ids")
        variants._write_each([{"price": v.parent_id._price_with(v.value_ids)} for v in variants])

    @api.private
    def _price_with(self, values: Any) -> float:
        """The price of this product with the options ``values``."""
        extras = [extra.amount for extra in self.sudo().extra_ids if extra.value_id in values]
        return max(amounts.add([self.price, *extras]), 0.0)

    @api.private
    def _missing_options(self, values: Any) -> list[str]:
        """The attributes of the product without one of ``values``."""
        chosen = values.mapped("attribute_id")
        return [line.attribute_id.name for line in self.sudo().attribute_ids
                if line.attribute_id not in chosen]  # fmt: skip

    @api.private
    def _variants(self, choices: Sequence[tuple[Any, Any]]) -> list[Any]:
        """The variants for ``choices``, pairs of a product and its options, in order. Those
        used for the first time are made, all in one go."""
        wanted: list[tuple[int, str]] = []
        ids = dict.fromkeys(id_ for _product, values in choices for id_ in values.ids)
        self.env["catalog.attribute.value"].browse(ids).mapped("attribute_id.name")  # at once
        for product, values in choices:
            product = product.parent_id or product
            allowed = product.sudo().mapped("attribute_ids.value_ids")
            missing = product._missing_options(values)
            if missing:
                raise UserError(_("Choose {options} of {product}.",
                                  options=", ".join(missing), product=product.name))  # fmt: skip
            if not values <= allowed or len(values.mapped("attribute_id")) != len(values):
                raise UserError(_("{product} does not come in {options}.", product=product.name,
                                  options=", ".join(values.mapped("name"))))  # fmt: skip
            wanted.append((product.id, _key(values.ids)))
        every = self.sudo().with_context(active_test=False)
        found = {
            (variant.parent_id.id, variant.variant_key): variant
            for variant in every.search([("parent_id", "in", sorted({p for p, _k in wanted})),
                                         ("variant_key", "in", sorted({k for _p, k in wanted}))])
        }  # fmt: skip
        new = [key for key in dict.fromkeys(wanted) if key not in found]
        if new:
            # whoever may use a product may use any of its variants
            made = every.create([
                {"parent_id": parent_id,
                 "value_ids": [Command.set([int(i) for i in key.split("-")])]}
                for parent_id, key in new
            ])  # fmt: skip
            found.update(zip(new, made, strict=True))
        archived = every.browse([found[key].id for key in wanted if not found[key].active])
        if archived:
            raise UserError(_("%s is archived.", archived[:1].name))
        return [self.browse(found[key].id) for key in wanted]

    def action_variant_form(self) -> dict[str, Any]:
        """Choose a variant to set its reference, barcode or picture before it is used."""
        self.ensure_one()
        action = self.env["sys.action"].load_action("catalog.action_choose_variant")
        return {**action, "context": {"default_product_id": self.id}}

    # ------------------------------------------------------------ copies and archiving
    def copy_data(self, default: Any = None) -> Any:
        if any(product.parent_id for product in self):
            raise UserError(_("A variant exists once: copy the product."))
        return super().copy_data(default)

    # ------------------------------------------------------------ views
    @view(id="product_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("image", widget="image", optional="hide", options={"size": 32}),
            ui.field("name"), ui.field("code"), ui.field("barcode", optional="hide"),
            ui.field("category_id"), ui.field("kind", optional="hide"),
            ui.field("price"), ui.field("cost", optional="hide"),
            ui.field("currency_id", optional="hide"), ui.field("unit_id"),
            ui.field("company_id", optional="hide"), ui.custom_fields(),
        )  # fmt: skip

    @view(id="product_kanban", type="kanban")
    def _view_kanban(self) -> Any:
        return ui.kanban(
            ui.div(
                ui.field("image", widget="image", options={"size": 56}),
                ui.div(
                    ui.div(ui.field("name"), class_="md-card-title"),
                    ui.field("code", invisible="not code"),
                    ui.field("category_id", invisible="not category_id"),
                    ui.field("price"),
                    class_="md-card-body",
                ),
                class_="md-card-row",
            ),
            quick_create=False,
        )

    @view(id="product_form", type="form")
    def _view_form(self) -> Any:
        variant = "parent_id"
        return ui.form(
            ui.header(
                ui.button("action_variant_form", string="Choose a variant",
                          invisible="not has_options"),
            ),
            ui.sheet(
                ui.stat_buttons(
                    ui.stat_button("catalog.action_variants", type="action", string="Variants",
                                   icon="box", count="variant_count", invisible="not has_options"),
                ),
                ui.group(
                    ui.group(
                        ui.field("name", placeholder="Name", readonly=variant),
                        ui.field("parent_id", invisible="not parent_id", readonly=True),
                        ui.field("options", invisible="not parent_id", readonly=True),
                        ui.field("kind", readonly=variant),
                        ui.field("category_id", readonly=variant),
                        ui.field("code"),
                        ui.field("barcode"),
                        ui.field("can_sell", readonly=variant),
                        ui.field("can_buy", readonly=variant),
                        name="main",
                    ),
                    ui.group(
                        ui.field("image", widget="image"),
                        ui.field("price", readonly=variant),
                        ui.field("parts_price", invisible="kind != 'bundle'"),
                        ui.field("cost"),
                        ui.field("currency_id", readonly=variant),
                        ui.field("unit_id", readonly=variant),
                        ui.field("sale_tax_ids", widget="many2many_tags", readonly=variant,
                                 domain="[('use', '!=', 'purchase')]",
                                 invisible="not can_sell"),
                        ui.field("purchase_tax_ids", widget="many2many_tags", readonly=variant,
                                 domain="[('use', '!=', 'sale')]",
                                 invisible="not can_buy"),
                        ui.custom_fields(),
                        name="price",
                    ),
                ),
                ui.notebook(
                    ui.page("Description",
                            ui.field("description", nolabel=True, readonly=variant,
                                     placeholder="Printed on quotations, orders and invoices."),
                            name="description"),
                    ui.page("Parts",
                            ui.field("item_ids", ui.list(
                                ui.field("sequence", widget="handle"),
                                ui.field("product_id", domain="[('kind', '!=', 'bundle'), "
                                         "('has_options', '=', False)]"),
                                ui.field("quantity"), ui.field("unit_id"), editable="bottom",
                            ), nolabel=True),
                            name="parts", invisible="kind != 'bundle'"),
                    ui.page("Variants",
                            ui.field("attribute_ids", ui.list(
                                ui.field("sequence", widget="handle"), ui.field("attribute_id"),
                                ui.field("value_ids", widget="many2many_tags",
                                         domain="[('attribute_id', '=', attribute_id)]"),
                                editable="bottom",
                            )),
                            ui.field("extra_ids", ui.list(
                                ui.field("value_id"), ui.field("amount"), editable="bottom",
                            ), invisible="not attribute_ids"),
                            name="variants", invisible="parent_id or kind == 'bundle'"),
                    ui.page("Packages",
                            ui.field("package_ids", ui.list(
                                ui.field("name"), ui.field("quantity"), ui.field("barcode"),
                                ui.custom_fields(), editable="bottom",
                            ), nolabel=True),
                            name="packages", invisible="has_options or kind == 'service'"),
                    ui.page("Suppliers",
                            ui.field("supplier_ids", ui.list(
                                ui.field("sequence", widget="handle"), ui.field("contact_id"),
                                ui.field("code"), ui.field("price"), ui.field("currency_id"),
                                ui.field("min_quantity"), ui.field("days"), ui.custom_fields(),
                                editable="bottom",
                            ), nolabel=True),
                            name="suppliers", invisible="not can_buy"),
                    ui.page("Other", ui.group(ui.field("company_id", readonly=variant),
                                              ui.field("active"), name="other"), name="other"),
                ),
            ),
        )  # fmt: skip

    @view(id="product_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("name", string="Product", filter_domain="['|', '|', ('name', 'ilike', self), "
                     "('code', 'ilike', self), ('barcode', '=', self)]"),
            ui.field("category_id", filter_domain="[('category_id', 'child_of', self)]"),
            ui.field("supplier_ids", string="Supplier", filter_domain="['|', "
                     "('supplier_ids.contact_id', 'ilike', self), "
                     "('supplier_ids.code', 'ilike', self)]"),
            ui.field("parent_id"), ui.custom_fields(),
            ui.filter("products", "Products", domain=[("parent_id", "=", False)]),
            ui.filter("variants", "Variants", domain=[("parent_id", "!=", False)]),
            ui.separator(),
            ui.filter("sold", "Can be sold", domain=[("can_sell", "=", True)]),
            ui.filter("bought", "Can be bought", domain=[("can_buy", "=", True)]),
            ui.separator(),
            ui.filter("goods", "Goods", domain=[("kind", "=", "goods")]),
            ui.filter("services", "Services", domain=[("kind", "=", "service")]),
            ui.filter("bundles", "Bundles", domain=[("kind", "=", "bundle")]),
            ui.separator(),
            ui.filter("no_barcode", "Without barcode",
                      domain=[("barcode", "=", False), ("kind", "!=", "service")]),
            ui.filter("no_price", "Without price", domain=[("price", "=", 0)]),
            ui.filter("archived", "Archived", domain=[("active", "=", False)]),
            ui.group_by("category_id"), ui.group_by("kind"), ui.group_by("parent_id", "Product"),
        )  # fmt: skip

    @view(id="product_pivot", type="pivot")
    def _view_pivot(self) -> Any:
        return ui.pivot(ui.field("category_id"), ui.field("kind", role="column"))

    @view(id="product_graph", type="graph")
    def _view_graph(self) -> Any:
        return ui.graph(ui.field("category_id"))

    @view(id="product_dashboard", type="dashboard")
    def _view_dashboard(self) -> Any:
        own = [("parent_id", "=", False)]
        return ui.dashboard(
            ui.kpi("Products", name="products", domain=own),
            ui.kpi("New this month", name="new", domain=own, date="create_date"),
            ui.kpi("Without price", name="no_price", good="down",
                   domain=[*own, ("price", "=", 0), ("can_sell", "=", True)]),
            ui.kpi("Without barcode", name="no_barcode", good="down",
                   domain=[("barcode", "=", False), ("kind", "=", "goods"),
                           ("has_options", "=", False)]),
            ui.tile("Products by category",
                    ui.graph(ui.field("category_id")), domain=own, width=2, name="by_category"),
            ui.tile("Goods, services and bundles",
                    ui.pivot(ui.field("category_id", role="row"),
                             ui.field("kind", role="column")),
                    domain=own, width=2, name="by_kind"),
            ui.tile("Added last",
                    ui.list(ui.field("name"), ui.field("category_id"), ui.field("price"),
                            limit=5, default_order="create_date desc, id desc"),
                    domain=own, width=2, name="latest"),
        )  # fmt: skip


def _key(ids: Iterable[int]) -> str:
    return "-".join(map(str, sorted(ids)))


def _clean(vals: dict[str, Any]) -> dict[str, Any]:
    """Codes have no spaces around them, and a barcode none at all; an empty one is none."""
    vals = dict(vals)
    if vals.get("barcode"):
        vals["barcode"] = "".join(str(vals["barcode"]).split())
    if vals.get("code"):
        vals["code"] = str(vals["code"]).strip()
    for name in ("barcode", "code"):
        if name in vals and not vals[name]:
            vals[name] = False
    return vals


def _differs(record: Any, name: str, value: Any) -> bool:
    current = record[name]
    kind = record._fields[name].type
    if kind == "many2many":
        return not (isinstance(value, list) and len(value) == 1
                    and Command.set(current.ids) == tuple(value[0]))  # fmt: skip
    if kind == "many2one":
        return (current.id or False) != (getattr(value, "id", value) or False)
    return (current or False) != (value or False)


class CatalogVariantChoice(models.TransientModel):
    _name = "catalog.variant.choice"
    _description = "Choose a variant"

    product_id = fields.Many2one("catalog.product", string="Product", required=True,
                                 ondelete="cascade")  # fmt: skip
    allowed_ids = fields.Many2many("catalog.attribute.value", compute="_compute_allowed_ids")
    value_ids = fields.Many2many("catalog.attribute.value", string="Options",
                                 relation="catalog_variant_choice_value_rel")  # fmt: skip
    currency_id = fields.Many2one(related="product_id.currency_id")
    price = fields.Monetary(compute="_compute_price")

    @api.depends("product_id")
    def _compute_allowed_ids(self) -> None:
        for choice in self:
            choice.allowed_ids = choice.product_id.sudo().mapped("attribute_ids.value_ids")

    @api.depends("product_id", "value_ids")
    def _compute_price(self) -> None:
        for choice in self:
            product = choice.product_id
            choice.price = product._price_with(choice.value_ids) if product else 0.0

    def _compute_display_name(self) -> None:
        for choice in self:
            choice.display_name = _("Choose a variant")

    def action_open(self) -> dict[str, Any]:
        """Open the variant with these options; it is made if nobody used it yet."""
        self.ensure_one()
        self.check_access("write")
        (variant,) = self.product_id._variants([(self.product_id, self.value_ids)])
        action = self.env["sys.action"].load_action("catalog.action_products")
        return {**action, "res_id": variant.id, "target": "main"}

    @view(id="variant_choice_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(ui.button("action_open", string="Open", class_="md-primary")),
            ui.sheet(ui.group(
                ui.field("product_id", readonly=True),
                ui.field("allowed_ids", invisible=True),
                ui.field("value_ids", widget="many2many_tags",
                         domain="[('id', 'in', allowed_ids)]"),
                ui.field("price"), name="main",
            )),
            string="Choose a variant", create=False, delete=False,
        )  # fmt: skip
