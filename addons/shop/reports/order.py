# SPDX-License-Identifier: Apache-2.0
"""The printed order (ARCHITECTURE §9.2)."""

from __future__ import annotations

from typing import Any

from modora import report as r


@r.report(id="report_order", model="shop.order", name="Order",
          filename=lambda orders: f"Order-{orders.name}.pdf")  # fmt: skip
def report_order(docs: Any) -> Any:
    return r.document(
        r.header(r.columns(r.company_logo(), r.address(docs.env.company))),
        r.footer(r.page_number()),
        r.for_each(docs, lambda order: r.page(
            r.columns(
                r.address(order.customer_id),
                r.fields(order, ["name", "date", "state"]),
            ),
            r.spacer(6),
            r.title(f"Order {order.name}"),
            r.table(order.line_ids, cols=["product", "quantity", "price", "subtotal"]),
            r.totals(order, order._report_totals()),
            r.text(order.note) if order.note else None,
        )),
    )  # fmt: skip
