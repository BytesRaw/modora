# SPDX-License-Identifier: Apache-2.0
"""Email screens in Settings > Technical."""

from modora.data import action, menu

RECORDS = [
    action("action_messages", "Messages", "mail.message", path="messages"),
    action("action_templates", "Email templates", "mail.template", path="email-templates"),
    action("action_activities", "Activities", "mail.activity", path="activities"),
    menu("menu_email", "Email", parent="base.menu_technical", sequence=85),
    menu("menu_messages", "Messages", parent="menu_email", action="action_messages", sequence=10),
    menu("menu_templates", "Templates", parent="menu_email", action="action_templates",
         sequence=20),
    menu("menu_activities", "Activities", parent="menu_email", action="action_activities",
         sequence=30),
]  # fmt: skip
