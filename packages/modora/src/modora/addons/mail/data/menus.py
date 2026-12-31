# SPDX-License-Identifier: Apache-2.0
"""Email screens in Settings > Technical."""

from modora.data import action, menu, record

RECORDS = [
    # contacts have a thread, so their app gets the activity view
    record("contact.action_contacts", "sys.action", view_mode="kanban,list,activity,form"),
    action("action_messages", "Messages", "mail.message", path="messages"),
    action("action_templates", "Email templates", "mail.template", path="email-templates"),
    action("action_activities", "Activities", "mail.activity",
           views=("list", "calendar", "form"), path="activities"),
    action("action_activity_kinds", "Activity kinds", "mail.activity.kind",
           path="activity-kinds"),
    action("action_cadences", "Cadences", "mail.cadence", path="cadences"),
    action("action_routes", "Email routes", "mail.route", path="email-routes"),
    action("action_links", "Private links", "mail.link", views=("list",), path="private-links"),
    menu("menu_email", "Email", parent="base.menu_technical", sequence=85),
    menu("menu_messages", "Messages", parent="menu_email", action="action_messages", sequence=10),
    menu("menu_templates", "Templates", parent="menu_email", action="action_templates",
         sequence=20),
    menu("menu_activities", "Activities", parent="menu_email", action="action_activities",
         sequence=30),
    menu("menu_activity_kinds", "Activity kinds", parent="menu_email",
         action="action_activity_kinds", sequence=40),
    menu("menu_cadences", "Cadences", parent="menu_email", action="action_cadences",
         sequence=50),
    menu("menu_routes", "Routes", parent="menu_email", action="action_routes", sequence=60),
    menu("menu_links", "Private links", parent="menu_email", action="action_links", sequence=70),
]  # fmt: skip
