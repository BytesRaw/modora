# SPDX-License-Identifier: Apache-2.0
"""What mail tidies up by itself."""

from modora.data import record

RECORDS = [
    record("cron_link_gc", "sys.cron", name="Delete private links that ended a year ago",
           model="mail.link", method="_gc", interval_number=1, interval_type="days"),
]  # fmt: skip
