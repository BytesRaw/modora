# SPDX-License-Identifier: Apache-2.0
"""The orders of a deal."""

from modora.data import action

RECORDS = [
    action("action_deal_orders", "Orders of the deal", "shop.order",
           views=("list", "kanban", "form"), path="deal-orders",
           domain="[('deal_id', '=', active_id)]", context="{'default_deal_id': active_id}"),
    action("action_new_order", "New quotation", "shop.order", views=("form",),
           path="new-quotation", context="{'default_deal_id': active_id}"),
]  # fmt: skip
