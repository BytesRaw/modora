# SPDX-License-Identifier: Apache-2.0
"""Numbers of quotations and orders: S00001, S00002 …"""

from modora.data import record

NOUPDATE = True  # administrators may change the prefix or the next number

RECORDS = [
    record("seq_order", "sys.sequence", name="Quotations and orders", code="sales.order",
           prefix="S", padding=5),
]  # fmt: skip
