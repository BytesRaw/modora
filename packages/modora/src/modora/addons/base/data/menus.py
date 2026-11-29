# SPDX-License-Identifier: Apache-2.0
"""The Settings app: actions and menus of the base models (administrators only)."""

from modora.data import action, menu

ADMIN = ["base.group_admin"]

RECORDS = [
    action("action_users", "Users", "auth.user"),
    action("action_groups", "Groups", "auth.group"),
    action("action_companies", "Companies", "org.company"),
    action("action_modules", "Modules", "sys.module", views=("kanban", "list", "form"),
           context={"search_defaults": ["installed"]}),
    action("action_config", "System parameters", "sys.config"),
    action("action_sequences", "Sequences", "sys.sequence"),
    action("action_languages", "Languages", "sys.lang"),
    action("action_views", "Views", "sys.view"),
    action("action_menus", "Menus", "sys.menu"),
    action("action_actions", "Actions", "sys.action"),
    menu("menu_settings", "Settings", sequence=900, groups=ADMIN, icon="⚙"),
    menu("menu_users_companies", "Users & Companies", parent="menu_settings", sequence=10),
    menu("menu_users", "Users", parent="menu_users_companies", action="action_users", sequence=10),
    menu("menu_groups", "Groups", parent="menu_users_companies", action="action_groups",
         sequence=20),
    menu("menu_companies", "Companies", parent="menu_users_companies",
         action="action_companies", sequence=30),
    menu("menu_modules", "Modules", parent="menu_settings", action="action_modules", sequence=20),
    menu("menu_technical", "Technical", parent="menu_settings", sequence=90),
    menu("menu_config", "System parameters", parent="menu_technical", action="action_config",
         sequence=10),
    menu("menu_sequences", "Sequences", parent="menu_technical", action="action_sequences",
         sequence=20),
    menu("menu_languages", "Languages", parent="menu_technical", action="action_languages",
         sequence=30),
    menu("menu_views", "Views", parent="menu_technical", action="action_views", sequence=40),
    menu("menu_menus", "Menus", parent="menu_technical", action="action_menus", sequence=50),
    menu("menu_actions", "Actions", parent="menu_technical", action="action_actions",
         sequence=60),
]  # fmt: skip
