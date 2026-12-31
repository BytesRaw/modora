# SPDX-License-Identifier: Apache-2.0
"""Numbers of purchase orders (P00001 …) and requests (R00001 …)."""

from modora.data import record

NOUPDATE = True  # administrators may change the prefix or the next number

RECORDS = [
    record("seq_order", "sys.sequence", name="Purchase orders", code="purchasing.order",
           prefix="P", padding=5),
    record("seq_request", "sys.sequence", name="Purchase requests", code="purchasing.request",
           prefix="R", padding=5),
]  # fmt: skip
