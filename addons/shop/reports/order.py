# SPDX-License-Identifier: Apache-2.0
"""The printed order (ARCHITECTURE §9.2)."""

from __future__ import annotations

from typing import Any

from modora import models, report


class ShopOrder(models.Model):
    _inherit = "shop.order"

    @report(id="report_order", name="Order",
            filename=lambda orders: f"Order-{orders.name}.pdf")  # fmt: skip
    def report_order(self) -> Any:
        return report.document(
            report.header(report.columns(report.company_logo(), report.address(self.env.company))),
            report.footer(report.page_number()),
            report.for_each(self, lambda order: report.page(
                report.columns(
                    report.address(order.customer_id),
                    report.fields(order, ["name", "date", "state"]),
                ),
                report.spacer(6),
                report.title(f"Order {order.name}"),
                report.table(order.line_ids, cols=["product", "quantity", "price", "subtotal"]),
                report.totals(order, order._report_totals()),
                report.text(order.note) if order.note else None,
            )),
        )  # fmt: skip
