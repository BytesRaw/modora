# SPDX-License-Identifier: Apache-2.0
"""The Shop app."""

from modora.data import action, menu

USERS = ["group_shop_user"]

RECORDS = [
    action("action_orders", "Orders", "shop.order", views=("list", "kanban", "form"),
           path="orders"),
    action("action_orders_to_deliver", "To deliver", "shop.order", views=("list", "form"),
           domain=[("state", "=", "confirmed")], path="orders-to-deliver"),
    menu("menu_root", "Shop", sequence=15, groups=USERS, icon="shop/icons/app.svg"),
    menu("menu_orders", "Orders", parent="menu_root", action="action_orders", sequence=10),
    menu("menu_to_deliver", "To deliver", parent="menu_root", action="action_orders_to_deliver",
         sequence=20),
    menu("menu_customers", "Customers", parent="menu_root", action="contact.action_contacts",
         sequence=30),
]  # fmt: skip
