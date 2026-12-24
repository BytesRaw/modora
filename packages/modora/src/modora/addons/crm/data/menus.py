# SPDX-License-Identifier: Apache-2.0
"""The CRM app. Each pipeline adds its own board under Pipelines."""

from modora.data import action, menu

DEALS = ("list", "kanban", "activity", "calendar", "pivot", "graph", "form")

RECORDS = [
    action("action_deals", "Deals", "crm.deal", views=DEALS, path="deals",
           context={"search_defaults": ["open"]}),
    action("action_my_deals", "My deals", "crm.deal",
           views=("kanban", "list", "activity", "calendar", "form"), path="my-deals",
           context={"search_defaults": ["mine", "open"]}),
    action("action_contact_deals", "Deals", "crm.deal", views=("list", "kanban", "form"),
           path="contact-deals",
           domain="['|', ('contact_id', '=', active_id), ('organization_id', '=', active_id)]"),
    action("action_close", "Close deals", "crm.deal.close", views=("form",), target="new"),
    action("action_changes", "Stage changes", "crm.deal.stage_change", views=("list",),
           path="stage-changes"),
    action("action_pipelines", "Pipelines", "crm.pipeline", path="pipelines"),
    action("action_labels", "Deal labels", "crm.deal.label", views=("list",), path="deal-labels"),
    action("action_close_reasons", "Close reasons", "crm.close_reason", views=("list",),
           path="close-reasons"),
    menu("menu_crm", "CRM", sequence=15, icon="crm/icons/crm.svg", groups=["group_own"]),
    menu("menu_my_deals", "My deals", parent="menu_crm", action="action_my_deals", sequence=10),
    menu("menu_pipelines", "Pipelines", parent="menu_crm", sequence=20),
    menu("menu_deals", "All deals", parent="menu_crm", action="action_deals", sequence=30),
    menu("menu_reports", "Reports", parent="menu_crm", sequence=70),
    menu("menu_changes", "Stage changes", parent="menu_reports", action="action_changes",
         sequence=90),
    menu("menu_configuration", "Configuration", parent="menu_crm", sequence=90,
         groups=["group_manager"]),
    menu("menu_pipeline_settings", "Pipelines", parent="menu_configuration",
         action="action_pipelines", sequence=10),
    menu("menu_labels", "Labels", parent="menu_configuration", action="action_labels",
         sequence=20),
    menu("menu_close_reasons", "Close reasons", parent="menu_configuration",
         action="action_close_reasons", sequence=30),
    menu("menu_campaigns", "Campaigns", parent="menu_configuration",
         action="attribution.action_campaigns", sequence=70),
    menu("menu_sources", "Sources", parent="menu_configuration",
         action="attribution.action_sources", sequence=72),
    menu("menu_channels", "Channels", parent="menu_configuration",
         action="attribution.action_channels", sequence=74),
]  # fmt: skip
