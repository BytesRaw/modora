# SPDX-License-Identifier: Apache-2.0
"""Half a year of purchases up to the day of the installation, answers to compare, a rule for
approvals and an order that waits for one, and what the other companies buy."""

from datetime import date, timedelta
from typing import Any

from modora.data import Command, call, record, ref
from modora.orm import fields

NOUPDATE = True  # an upgrade would move the orders to its own week

TODAY = fields.Datetime.now().date()
CEDAR, ATLAS, NORDLICHT = "contact.company_cedar", "company_atlas", "company_nordlicht"


def _ago(days: int) -> date:
    return TODAY - timedelta(days=days)


# from whom, who bought, how many days ago, days to deliver, days until it came, what part of it
# came and is billed, the lines: product, quantity, price
ORDERS = [
    (CEDAR, "demo", 171, 14, 12, 1, 1, [("desk", 20, 258), ("lamp", 20, 21)]),
    (NORDLICHT, "admin", 150, 4, 4, 1, 1, [("paper", 900, 2.7), ("pen", 600, 0.55)]),
    (ATLAS, "demo", 128, 21, 26, 1, 1, [("chair", 24, 118)]),
    (NORDLICHT, "demo", 97, 4, 5, 1, 1, [("paper", 700, 2.65), ("coffee", 40, 8.2)]),
    (CEDAR, "admin", 74, 14, 14, 1, 1, [("desk", 16, 255), ("chair", 6, 124)]),
    (ATLAS, "demo", 52, 21, 29, 1, 1, [("chair", 20, 116), ("lamp", 15, 19.5)]),
    (NORDLICHT, "demo", 33, 4, 4, 1, 1, [("paper", 800, 2.7), ("water", 480, 0.42)]),
    (ATLAS, "admin", 27, 21, 20, 0.5, 0, [("chair", 12, 117), ("lamp", 10, 19.5)]),
    (CEDAR, "demo", 9, 14, None, 0, 0, [("desk", 6, 255)]),
    (NORDLICHT, "demo", 2, 4, None, 0, 0, [("coffee", 30, 8.1), ("pen", 400, 0.55)]),
]

OTHER_ORDERS = {
    "north": ("USD", [(CEDAR, "demo", 88, 14, 15, 1, 1, [("desk", 8, 257), ("lamp", 8, 21)])]),
    "harbour": ("EUR", [
        (ATLAS, "admin", 69, 21, 19, 1, 1, [("rope", 80, 49), ("chair", 6, 108)]),
        (ATLAS, "admin", 11, 21, None, 0, 0, [("rope", 60, 48.5)]),
    ]),
    "harbour_jeddah": ("SAR", [(CEDAR, "admin", 46, 14, 17, 1, 1, [("desk", 8, 970)])]),
}  # fmt: skip


def _line(key: str, quantity: float, price: float, **values):  # type: ignore[no-untyped-def]
    return Command.create({"product_id": ref(f"catalog.product_{key}"), "quantity": quantity,
                           "price": price, **values})  # fmt: skip


def _order(number: int | str, supplier: str, user: str, ago: int, days: int, came: int | None,
           received: float, billed: float, lines: list[tuple[str, float, float]],
           taxes: dict[str, Any] | None = None, **values):  # type: ignore[no-untyped-def]  # fmt: skip
    there = {"date_received": _ago(ago - came)} if came is not None else {}
    return record(
        f"order_{number}", "purchasing.order", contact_id=ref(supplier), state="ordered",
        user_id=ref(f"base.user_{user}"), date=_ago(ago), date_ordered=_ago(ago),
        answer_until=False,
        line_ids=[_line(key, quantity, price, days=days, sequence=10 * i, **there,
                        quantity_received=quantity * received, quantity_billed=quantity * billed, **(taxes or {}))
                  for i, (key, quantity, price) in enumerate(lines, 1)], **values,
    )  # fmt: skip


def _answer(key: str, supplier: str, days: int, *prices: float, **values):  # type: ignore[no-untyped-def]
    """What a supplier says to the request for the new meeting rooms."""
    needed = zip(("chair", "desk", "lamp"), (30, 6, 12), prices, strict=True)
    return record(
        f"answer_{key}", "purchasing.order", contact_id=ref(supplier), state="answered",
        user_id=ref("base.user_demo"), date=_ago(6), request_id=ref("request_rooms"),
        line_ids=[_line(name, quantity, price, days=days, no_offer=not price, sequence=10 * i,
                        request_line_id=ref(f"needed_{name}"))
                  for i, (name, quantity, price) in enumerate(needed, 1)], **values,
    )  # fmt: skip


RECORDS = [
    record("company_atlas", "contact.contact", name="Atlas Furniture", is_company=True,
           email="orders@atlasfurniture.example", city="Porto",
           country_id=ref("locale.country_PT"),
           tag_ids=[Command.set([ref("contact.tag_supplier")])]),
    record("company_nordlicht", "contact.contact", name="Nordlicht Papier", is_company=True,
           email="verkauf@nordlicht.example", city="Hamburg", country_id=ref("locale.country_DE"),
           tag_ids=[Command.set([ref("contact.tag_supplier")])]),
    record("base.main_company", "org.company",  # type: ignore[arg-type]
           purchasing_terms="Please put our order number on your delivery note and your invoice. "
                            "We pay within 30 days."),
    *(record(f"price_{key}", "catalog.supplier", product_id=ref(f"catalog.product_{key}"),
             contact_id=ref(supplier), price=price, days=days)
      for key, supplier, price, days in (("chair", ATLAS, 117, 21), ("lamp", ATLAS, 19.5, 21),
                                         ("paper", NORDLICHT, 2.7, 4), ("coffee", NORDLICHT, 8.1, 4),
                                         ("pen", NORDLICHT, 0.55, 4))),
    record("rule_large", "approval.rule", name="Purchases from 5,000", model="purchasing.order",
           amount_from=5000, company_id=ref("base.main_company"),
           user_ids=[Command.set([ref("base.user_admin")])]),
    *[_order(number, *order) for number, order in enumerate(ORDERS, 1)],
    *[_order(f"{company}_{number}", *order, company_id=ref(f"base.company_{company}"),
             currency_id=ref(f"locale.currency_{currency}"),
             taxes={"tax_ids": [Command.set([ref("catalog.tax_harbour")])]}
             if company == "harbour" else None)
      for company, (currency, orders) in OTHER_ORDERS.items()
      for number, order in enumerate(orders, 1)],
    # above 5,000: the administrator finds it in the notifications
    record("order_waiting", "purchasing.order", contact_id=ref(CEDAR),
           user_id=ref("base.user_demo"), date=_ago(1), answer_until=False,
           line_ids=[_line("desk", 24, 255, days=14)]),
    call(ref("order_waiting"), "action_order", as_user=ref("base.user_demo")),
    record("request_rooms", "purchasing.request", subject="New meeting rooms",
           user_id=ref("base.user_demo"), answer_until=_ago(-3)),
    *(record(f"needed_{name}", "purchasing.request.line", request_id=ref("request_rooms"),
             product_id=ref(f"catalog.product_{name}"), quantity=quantity, sequence=10 * i)
      for i, (name, quantity) in enumerate((("chair", 30), ("desk", 6), ("lamp", 12)), 1)),
    _answer("cedar", CEDAR, 14, 124, 255, 21),
    _answer("atlas", ATLAS, 21, 112, 269, 19),
    _answer("nordlicht", NORDLICHT, 5, 0, 0, 17.8, supplier_reference="A-2291"),
    record("request_rooms", "purchasing.request", state="asked",
           supplier_ids=[Command.set([ref(CEDAR), ref(ATLAS), ref(NORDLICHT)])]),
]  # fmt: skip
