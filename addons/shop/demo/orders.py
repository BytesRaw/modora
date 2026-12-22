# SPDX-License-Identifier: Apache-2.0
"""Demo orders of the demo contacts."""

from modora.data import Command, record, ref

NOUPDATE = True  # an upgrade would add the lines again

RECORDS = [
    record("demo_order_1", "shop.order", customer_id=ref("contact.person_alice"),
           line_ids=[Command.create({"product": "Pen", "quantity": 3, "price": 2.5}),
                     Command.create({"product": "Notebook", "quantity": 2, "price": 4.0})]),
    record("demo_order_2", "shop.order", customer_id=ref("contact.company_dune"),
           line_ids=[Command.create({"product": "Desk lamp", "quantity": 1, "price": 39.0})]),
    record("demo_order_3", "shop.order", customer_id=ref("contact.person_omar"),
           line_ids=[Command.create({"product": "Stapler", "quantity": 5, "price": 7.2})]),
]  # fmt: skip

# demo users sell
RECORDS += [
    record("base.user_demo", "auth.user", group_ids=[Command.link(ref("group_shop_user"))]),  # type: ignore[arg-type]
]
