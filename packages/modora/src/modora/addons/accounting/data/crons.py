# SPDX-License-Identifier: Apache-2.0
"""What accounting does by itself."""

from modora.data import record

NOUPDATE = True  # administrators choose how often

RECORDS = [
    record("cron_check", "sys.cron", name="Check that posted entries are unchanged",
           model="accounting.check", method="_cron_check", interval_number=1,
           interval_type="weeks"),
]  # fmt: skip
