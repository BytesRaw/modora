# SPDX-License-Identifier: Apache-2.0
"""Groups of the ``locale`` addon (granted from the Settings page)."""

from modora.data import record

RECORDS = [
    record(
        "group_multi_currency",
        "auth.group",
        name="Multiple currencies",
        category="Technical",
        comment="Sees currencies and exchange rates (Settings > Localization > Currencies).",
    ),
]
