# SPDX-License-Identifier: Apache-2.0
"""The payments of the sample entries settle their invoices."""

from modora.data import call, ref

NOUPDATE = True

PAID = [
    *[(f"sell_{month}", f"paid_{month}") for month in range(5)],
    *[(f"buy_{month}", f"pay_{month}") for month in range(5)],
    ("fair", "fair_paid"),
]

RECORDS = [
    call(ref(f"entry_{owed}"), "_settle_with", ref(f"entry_{payment}")) for owed, payment in PAID
]
