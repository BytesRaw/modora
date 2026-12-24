# SPDX-License-Identifier: Apache-2.0
"""The channels most links name (their key is what ``utm_medium`` holds)."""

from modora.data import record

NOUPDATE = True  # administrators rename or archive them

RECORDS = [
    record("channel_email", "attribution.channel", name="Email", key="email"),
    record("channel_social", "attribution.channel", name="Social media", key="social"),
    record("channel_search", "attribution.channel", name="Search", key="organic"),
    record("channel_paid", "attribution.channel", name="Paid search", key="cpc"),
    record("channel_display", "attribution.channel", name="Display advertising", key="display"),
    record("channel_referral", "attribution.channel", name="Link on another site", key="referral"),
    record("channel_phone", "attribution.channel", name="Phone", key="phone"),
    record("channel_event", "attribution.channel", name="Event", key="event"),
]
