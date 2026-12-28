# SPDX-License-Identifier: Apache-2.0
"""Order numbers: SO00001, SO00002 …"""

from modora.data import record

NOUPDATE = True  # administrators may change the prefix or the next number

RECORDS = [
    record("seq_shop_order", "sys.sequence", name="Shop order", code="shop.order", prefix="SO",
           padding=5),
]  # fmt: skip
