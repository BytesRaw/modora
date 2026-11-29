# SPDX-License-Identifier: Apache-2.0
"""Views of the shop (ARCHITECTURE §6.2)."""

from __future__ import annotations

from typing import Any

from modora import models, ui, view


class ShopOrderViews(models.Model):
    _inherit = "shop.order"

    @view(id="order_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("name"), ui.field("date"), ui.field("customer_id"),
            ui.field("line_count", optional="hide"),
            ui.field("amount_total", sum="Total"),
            ui.field("state", widget="badge"),
        )  # fmt: skip

    @view(id="order_kanban", type="kanban")
    def _view_kanban(self) -> Any:
        return ui.kanban(
            ui.div(ui.field("name"), class_="md-card-title"),
            ui.div(ui.field("customer_id"), ui.field("amount_total"), class_="md-card-meta"),
            default_group_by="state",
        )

    @view(id="order_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(
                ui.button("action_confirm", string="Confirm", class_="md-primary",
                          invisible="state != 'draft'"),
                ui.button("action_done", string="Mark done", invisible="state != 'confirmed'"),
                ui.button("action_print", string="Print", invisible="state == 'draft'"),
                ui.button("action_cancel", string="Cancel", confirm="Cancel this order?",
                          invisible="state in ('done', 'cancelled')"),
                ui.button("action_draft", string="Reset to draft",
                          invisible="state != 'cancelled'"),
                ui.field("state", widget="statusbar"),
            ),
            ui.sheet(
                ui.group(
                    ui.group(ui.field("name", readonly=True),
                             ui.field("customer_id", readonly="state != 'draft'"),
                             name="main"),
                    ui.group(ui.field("date", readonly="state != 'draft'"),
                             ui.field("currency_id", readonly="state != 'draft'"),
                             ui.field("amount_total"), name="totals"),
                ),
                ui.notebook(
                    ui.page("Lines",
                        ui.field("line_ids",
                            ui.list(ui.field("sequence", widget="handle"), ui.field("product"),
                                    ui.field("quantity"), ui.field("price"),
                                    ui.field("subtotal", sum="Total"), editable="bottom"),
                            readonly="state != 'draft'", nolabel=True),
                        name="lines"),
                    ui.page("Notes", ui.field("note", nolabel=True), name="notes"),
                ),
            ),
            ui.chatter(),
        )  # fmt: skip

    @view(id="order_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("name"), ui.field("customer_id"),
            ui.filter("draft", "Draft", domain=[("state", "=", "draft")]),
            ui.filter("confirmed", "Confirmed", domain=[("state", "=", "confirmed")]),
            ui.separator(),
            ui.filter("done", "Done", domain=[("state", "=", "done")]),
            ui.group_by("customer_id"),
            ui.group_by("state"),
        )  # fmt: skip
