# SPDX-License-Identifier: Apache-2.0
"""Actions other apps put in their menus."""

from modora.data import action

RECORDS = [
    action("action_campaigns", "Campaigns", "attribution.campaign", path="campaigns"),
    action("action_sources", "Sources", "attribution.source", path="sources"),
    action("action_channels", "Channels", "attribution.channel", path="channels"),
]
