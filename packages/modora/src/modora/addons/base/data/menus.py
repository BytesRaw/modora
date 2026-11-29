# SPDX-License-Identifier: Apache-2.0
"""The Settings app: actions and menus of the base models (administrators only)."""

from modora.data import action, menu

ADMIN = ["base.group_admin"]

RECORDS = [
    action("action_users", "Users", "auth.user", path="users"),
    action("action_groups", "Groups", "auth.group", path="groups"),
    action("action_companies", "Companies", "org.company", path="companies"),
    action("action_modules", "Modules", "sys.module", views=("kanban", "list", "form"),
           context={"search_defaults": ["installed"]}, path="modules"),
    action("action_config", "System parameters", "sys.config", path="system-parameters"),
    action("action_sequences", "Sequences", "sys.sequence", path="sequences"),
    action("action_languages", "Languages", "sys.lang", path="languages"),
    action("action_views", "Views", "sys.view", path="views"),
    action("action_menus", "Menus", "sys.menu", path="menus"),
    action("action_actions", "Actions", "sys.action", path="actions"),
    action("action_jobs", "Jobs", "sys.job", path="jobs"),
    action("action_crons", "Scheduled actions", "sys.cron", path="scheduled-actions"),
    menu("menu_settings", "Settings", sequence=900, groups=ADMIN, icon="base/icons/settings.svg"),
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
    menu("menu_jobs", "Jobs", parent="menu_technical", action="action_jobs", sequence=70),
    menu("menu_crons", "Scheduled actions", parent="menu_technical", action="action_crons",
         sequence=80),
]  # fmt: skip
