# SPDX-License-Identifier: Apache-2.0
"""The Shop app."""

from modora.data import action, menu

USERS = ["group_shop_user"]

RECORDS = [
    action("action_dashboard", "Overview", "shop.order", views=("dashboard",),
           path="shop-overview"),
    action("action_orders", "Orders", "shop.order",
           views=("list", "kanban", "pivot", "graph", "calendar", "activity", "form"), path="shop-orders"),
    action("action_orders_to_deliver", "To deliver", "shop.order", views=("list", "form"),
           domain=[("state", "=", "confirmed")], path="orders-to-deliver"),
    # its own action: the address and the sidebar of an action belong to one app
    action("action_customers", "Customers", "contact.contact", views=("list", "kanban", "form"),
           path="shop-customers"),
    # opened from a form's related-record button, with that record as active_id
    action("action_customer_orders", "Orders of the customer", "shop.order",
           views=("list", "kanban", "form"), path="customer-orders",
           domain="[('customer_id', '=', active_id)]",
           context="{'default_customer_id': active_id}"),
    action("action_customer_orders_of_order", "Orders of the customer", "shop.order",
           views=("list", "kanban", "form"), path="same-customer-orders",
           domain="[('customer_id.order_ids', '=', active_id)]"),
    menu("menu_root", "Shop", sequence=15, groups=USERS, icon="shop/icons/app.svg"),
    menu("menu_orders", "Orders", parent="menu_root", action="action_orders", sequence=10),
    menu("menu_dashboard", "Overview", parent="menu_root", action="action_dashboard",
         sequence=40),
    menu("menu_to_deliver", "To deliver", parent="menu_root", action="action_orders_to_deliver",
         sequence=20),
    menu("menu_customers", "Customers", parent="menu_root", action="action_customers",
         sequence=30),
]  # fmt: skip
