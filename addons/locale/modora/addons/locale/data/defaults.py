# SPDX-License-Identifier: Apache-2.0
"""Currencies active in a new database (users activate the others they need)."""

from modora.data import record

NOUPDATE = True

RECORDS = [
    record("currency_USD", "locale.currency", active=True),
    record("currency_EUR", "locale.currency", active=True),
]
