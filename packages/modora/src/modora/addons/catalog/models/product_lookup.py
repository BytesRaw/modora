# SPDX-License-Identifier: Apache-2.0
"""Finding a product by its name, its reference or a barcode, and what Ora asks about products."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from modora import _
from modora.exceptions import UserError
from modora.orm import api, models
from modora.orm.domains import And, Matches, parse
from modora.orm.search_index import MIN_WORD

RANKED = 200
"""So many matches are read and ranked; with an order, the database would sort all of them."""


class CatalogProductLookup(models.Model):
    _inherit = "catalog.product"

    def name_search(
        self, name: str = "", domain: Any = None, operator: str = "ilike", limit: int | None = 100
    ) -> list[list[Any]]:
        """By any words of the name, the reference or the barcode. What has exactly this code
        comes first (also the code of a supplier or of a package), then what starts with it."""
        text = " ".join(name.split())
        if not text or operator != "ilike":
            return super().name_search(name, domain, operator, limit)
        within = list(domain or [])
        exact = self.search([*within, ("id", "in", self._by_code(text))])
        low, words = text.lower(), tuple(dict.fromkeys(text.lower().split()))[:8]
        short = max(map(len, words)) < MIN_WORD  # then only how words begin is found fast
        matching: Any = And((Matches(words, begins=short), parse(within)))
        allowed = self.search_fetch(matching, ["name", "code"], limit=RANKED, order=False)
        rows = []
        for product in allowed - exact:
            called, code = (product.name or "").lower(), (product.code or "").lower()
            begins = called.startswith(low) or code.startswith(low)
            rows.append(((code != low, not begins, len(called), called, product.id), product))
        rows.sort(key=lambda row: row[0])
        found = [*exact, *(product for _rank, product in rows)]
        return [[product.id, product.display_name] for product in found[:limit]]

    def _search_display_name(self, operator: str, value: Any) -> list[Any]:
        if operator in ("ilike", "like") and isinstance(value, str):
            return ["|", "|", ("name", operator, value), ("code", operator, value),
                    ("barcode", "=", value)]  # fmt: skip
        return super()._search_display_name(operator, value)

    @api.private
    def _records_named(self, names: Sequence[str]) -> dict[str, list[int]]:
        """An import may write a product as it is shown, ``[CODE] Name``, or as its reference."""
        found = super()._records_named(names)
        codes = {name: name[1:].partition("] ")[0] if name.startswith("[") else name
                 for name in names if name not in found}  # fmt: skip
        if codes:
            by_code: dict[str, list[int]] = {}
            for product in self.search([("code", "in", sorted(set(codes.values())))]):
                by_code.setdefault(product.code, []).append(product.id)
            found.update({name: by_code[code] for name, code in codes.items() if code in by_code})
        return found

    @api.private
    def _by_code(self, code: str) -> list[int]:
        """The products with exactly this reference or barcode, their own, that of a package or
        that of a supplier."""
        own = self.search(["|", ("barcode", "=", code), ("code", "in", _cases(code))])
        packages = self.env["catalog.package"].sudo().search([("barcode", "=", code)])
        suppliers = self.env["catalog.supplier"].sudo().search([("code", "=", code)], limit=RANKED)
        return list(
            dict.fromkeys(
                [*own.ids, *packages.mapped("product_id").ids, *suppliers.mapped("product_id").ids]
            )
        )

    @api.readonly
    def find_by_code(self, code: str) -> dict[str, Any] | None:
        """What a scanned barcode (else a reference) stands for: ``{"id", "name", "quantity",
        "package"}``, the quantity being that of the package scanned; ``None`` when unknown."""
        reference = " ".join(str(code).split())
        code = reference.replace(" ", "")
        if not code:
            return None
        product, quantity, package = self.search([("barcode", "=", code)], limit=1), 1.0, None
        if not product:
            box = self.env["catalog.package"].search([("barcode", "=", code)], limit=1)
            product = self.search([("id", "=", box.product_id.id)]) if box else product
            if product:
                quantity, package = box.quantity, box.name
        if not product:
            found = self.search([("code", "in", _cases(reference))], limit=2)
            if not found:  # in whatever case it was typed, through the index
                words = tuple(reference.lower().split())
                same = parse([("code", "=ilike", _escaped(reference))])
                found = self.search(And((Matches(words, begins=True), same)), limit=2)
            product = found if len(found) == 1 else product
        if not product:
            return None
        return {"id": product.id, "name": product.display_name, "quantity": quantity,
                "package": package}  # fmt: skip

    # ------------------------------------------------------------ Ora
    @api.tool()
    @api.readonly
    def find_products(self, text: str, limit: int = 10) -> list[dict[str, Any]]:
        """Products by words of their name, their reference or a barcode, with price, unit,
        category and, of a product with variants, the options it comes in."""
        self.check_access("read")
        ids = [row[0] for row in self.name_search(text, limit=max(1, min(limit, 50)))]
        return [
            {"id": p.id, "name": p.name, "reference": p.code or None, "price": p.price,
             "currency": p.currency_id.name, "unit": p.unit_id.name,
             "category": p.category_id.full_name or None, "variant_of": p.parent_id.id or None,
             "options": {line.attribute_id.name: line.value_ids.mapped("name")
                         for line in p.sudo().attribute_ids}}
            for p in self.browse(ids)
        ]  # fmt: skip

    @api.tool()
    @api.readonly
    def quote_price(
        self, quantity: float = 1.0, contact_id: int | None = None
    ) -> list[dict[str, Any]]:
        """What a customer pays for a quantity of each product: price, discount, taxes and total,
        with the price rule and the tax rule that decided."""
        self.check_access("read")
        if not self:
            raise UserError(_("Choose products."))
        check = self.env["catalog.price_check"].new({
            "contact_id": contact_id or False,
            "line_ids": [("create", 0, {"product_id": p.id, "quantity": quantity}) for p in self],
        })  # fmt: skip
        check._take_pricelist()
        check._fill_lines(check.line_ids)
        return [
            {"product": line.product_id.display_name, "price": line.price,
             "discount": line.discount, "untaxed": line.untaxed, "taxes": line.tax_amount,
             "total": line.total, "currency": check.currency_id.name, "why": line.price_note}
            for line in check.line_ids
        ]  # fmt: skip


def _cases(code: str) -> list[str]:
    """A reference as somebody may type it: what an index finds at once."""
    return list(dict.fromkeys((code, code.upper(), code.lower())))


def _escaped(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
