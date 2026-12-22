# SPDX-License-Identifier: Apache-2.0
"""One room to begin with, that everybody may join."""

from modora.data import record

NOUPDATE = True

RECORDS = [
    record("room_general", "discuss.room", name="General", kind="open",
           description="News and questions for everyone"),
]  # fmt: skip
