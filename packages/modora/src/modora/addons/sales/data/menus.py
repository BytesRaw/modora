# SPDX-License-Identifier: Apache-2.0
"""The Sales app."""

from modora.data import action, menu

ORDERS = ("list", "kanban", "activity", "calendar", "pivot", "graph", "form")

RECORDS = [
    action("action_dashboard", "Overview", "sales.order", views=("dashboard",), path="sales"),
    action("action_quotations", "Quotations", "sales.order", views=ORDERS, path="quotations",
           context={"search_defaults": ["quotations"]}),
    action("action_orders", "Orders", "sales.order", views=ORDERS, path="orders",
           domain=[("state", "=", "confirmed")]),
    action("action_contact_orders", "Orders", "sales.order", views=("list", "kanban", "form"),
           path="contact-orders", domain="[('contact_id', '=', active_id)]",
           context="{'default_contact_id': active_id}"),
    action("action_send", "Send", "sales.send", views=("form",), target="new"),
    action("action_lines", "Products sold", "sales.order.line", views=("pivot", "graph", "list"),
           path="products-sold", domain=[("sold", "=", True)]),
    action("action_performance", "Sales and targets", "sales.performance",
           views=("pivot", "graph"), path="sales-performance"),
    action("action_order_links", "Private links", "mail.link", views=("list",), path="order-links",
           domain="[('res_model', '=', 'sales.order'), ('res_id', '=', active_id)]"),
    action("action_templates", "Templates", "sales.template", path="quotation-templates"),
    action("action_targets", "Targets", "sales.target", path="sales-targets"),
    menu("menu_sales", "Sales", sequence=20, icon="sales/icons/app.svg", groups=["group_own"]),
    menu("menu_dashboard", "Overview", parent="menu_sales", action="action_dashboard", sequence=5),
    menu("menu_quotations", "Quotations", parent="menu_sales", action="action_quotations",
         sequence=10),
    menu("menu_orders", "Orders", parent="menu_sales", action="action_orders", sequence=20),
    menu("menu_reports", "Reports", parent="menu_sales", sequence=70),
    menu("menu_lines", "Products sold", parent="menu_reports", action="action_lines", sequence=10),
    menu("menu_performance", "Sales and targets", parent="menu_reports",
         action="action_performance", sequence=20),
    menu("menu_configuration", "Configuration", parent="menu_sales", sequence=90,
         groups=["group_manager"]),
    menu("menu_templates", "Templates", parent="menu_configuration", action="action_templates",
         sequence=10),
    menu("menu_targets", "Targets", parent="menu_configuration", action="action_targets",
         sequence=20),
    menu("menu_teams", "Teams", parent="menu_configuration", action="base.action_teams",
         sequence=30),
]  # fmt: skip
