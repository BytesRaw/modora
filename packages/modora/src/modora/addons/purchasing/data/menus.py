# SPDX-License-Identifier: Apache-2.0
"""The Purchasing app."""

from modora.data import action, menu

ORDERS = ("list", "kanban", "activity", "calendar", "pivot", "graph", "form")
ORDERED = [("ordered", "=", True)]

RECORDS = [
    action("action_dashboard", "Overview", "purchasing.order", views=("dashboard",),
           path="purchasing"),
    action("action_requests", "Requests", "purchasing.request", views=("list", "form"),
           path="purchase-requests", context={"search_defaults": ["open"]}),
    action("action_orders", "Orders", "purchasing.order", views=ORDERS, path="purchase-orders"),
    action("action_contact_orders", "Purchases", "purchasing.order",
           views=("list", "kanban", "form"), path="contact-purchases",
           domain="[('contact_id', '=', active_id)]",
           context="{'default_contact_id': active_id}"),
    action("action_request_orders", "Answers", "purchasing.order", views=("list", "form"),
           path="request-orders", domain="[('request_id', '=', active_id)]"),
    action("action_expected", "Still to come", "purchasing.order.line", views=("list",),
           path="expected", domain=[("waiting", "=", True)]),
    action("action_receipts", "Receipts", "purchasing.receipt", views=("list", "form"),
           path="purchase-receipts"),
    action("action_send", "Send", "purchasing.send", views=("form",), target="new"),
    action("action_receive", "Receive", "purchasing.receive", views=("form",), target="new"),
    action("action_spending", "Spending", "purchasing.order.line",
           views=("pivot", "graph", "list"), path="spending", domain=ORDERED),
    action("action_order_links", "Private links", "mail.link", views=("list",),
           path="purchase-links",
           domain="[('res_model', '=', 'purchasing.order'), ('res_id', '=', active_id)]"),
    menu("menu_purchasing", "Purchasing", sequence=25, icon="purchasing/icons/app.svg",
         groups=["group_own"]),
    menu("menu_dashboard", "Overview", parent="menu_purchasing", action="action_dashboard",
         sequence=5),
    menu("menu_requests", "Requests", parent="menu_purchasing", action="action_requests",
         sequence=10),
    menu("menu_orders", "Orders", parent="menu_purchasing", action="action_orders", sequence=20),
    menu("menu_expected", "Still to come", parent="menu_purchasing", action="action_expected",
         sequence=30),
    menu("menu_reports", "Reports", parent="menu_purchasing", sequence=70),
    menu("menu_spending", "Spending", parent="menu_reports", action="action_spending",
         sequence=10),
    menu("menu_receipts", "Receipts", parent="menu_reports", action="action_receipts",
         sequence=20),
]  # fmt: skip
