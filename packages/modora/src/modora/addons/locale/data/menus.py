# SPDX-License-Identifier: Apache-2.0
"""Countries and currencies in the Settings app."""

from modora.data import action, menu

RECORDS = [
    action("action_countries", "Countries", "locale.country", path="countries"),
    action("action_currencies", "Currencies", "locale.currency",
           context={"search_defaults": ["active"]}, path="currencies"),
    menu("menu_localization", "Localization", parent="base.menu_settings", sequence=30),
    menu("menu_countries", "Countries", parent="menu_localization", action="action_countries",
         sequence=10),
    menu("menu_currencies", "Currencies", parent="menu_localization",
         action="action_currencies", sequence=20, groups=["group_multi_currency"]),
]  # fmt: skip
