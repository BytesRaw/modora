# SPDX-License-Identifier: Apache-2.0
"""A year of orders up to the day of the installation, and quotations in every state."""

from datetime import date, timedelta

from modora.data import Command, record, ref
from modora.orm import fields

NOUPDATE = True  # an upgrade would move the orders to its own week

TODAY = fields.Datetime.now().date()
BLUEFIN = ("contact.company_bluefin", "contact.person_alice")
CEDAR, DUNE = "contact.company_cedar", "contact.company_dune"
JONAS, MEI, ALICE = "contact.person_jonas", "contact.person_mei", "contact.person_alice"
SOLD = "confirmed"


def _ago(days: int) -> date:
    return TODAY - timedelta(days=days)


def _line(key: str, quantity: float = 1, **values):  # type: ignore[no-untyped-def]
    return Command.create(
        {"product_id": ref(f"catalog.product_{key}"), "quantity": quantity, **values}
    )


def _text(kind: str, text: str):  # type: ignore[no-untyped-def]
    return Command.create({"kind": kind, "description": text})


# for whom, whose, how many days ago, the state, delivered and invoiced (parts of all), the lines
ORDERS = [
    (CEDAR, "demo", 352, SOLD, 1, 1, [("desk", 6), ("chair", 6)]),
    (JONAS, "admin", 338, SOLD, 1, 1, [("workplace", 1)]),
    (DUNE, "demo", 317, SOLD, 1, 1, [("chair", 12), ("setup", 4)]),
    ("contact.company_bluefin", "admin", 301, SOLD, 1, 1, [("paper", 200), ("pen", 300)]),
    (CEDAR, "demo", 284, SOLD, 1, 1, [("lamp", 20), ("desk", 4)]),
    (MEI, "admin", 262, "declined", 0, 0, [("workplace", 2)]),
    (DUNE, "admin", 247, SOLD, 1, 1, [("workplace", 8), ("setup", 12)]),
    ("contact.company_bluefin", "demo", 226, SOLD, 1, 1, [("shirt_black_m", 60), ("water", 240)]),
    (JONAS, "demo", 208, SOLD, 1, 1, [("coffee", 12), ("lamp", 2)]),
    (CEDAR, "admin", 187, SOLD, 1, 1, [("desk", 10), ("chair", 10), ("setup", 8)]),
    ("contact.company_bluefin", "demo", 165, SOLD, 1, 1, [("paper", 500), ("pen", 500)]),
    (DUNE, "demo", 149, SOLD, 1, 1, [("chair", 6), ("coffee", 20)]),
    (ALICE, "admin", 131, "cancelled", 0, 0, [("lamp", 3)]),
    (CEDAR, "demo", 112, SOLD, 1, 1, [("workplace", 5)]),
    ("contact.company_bluefin", "admin", 94, SOLD, 1, 1, [("desk", 8), ("lamp", 8)]),
    (DUNE, "demo", 77, SOLD, 1, 1, [("shirt_white_l", 40), ("water", 480)]),
    (MEI, "demo", 61, SOLD, 1, 1, [("chair", 2), ("lamp", 2), ("coffee", 4)]),
    (CEDAR, "admin", 44, SOLD, 1, 0.5, [("desk", 12), ("setup", 10)]),
    ("contact.company_bluefin", "demo", 29, SOLD, 1, 0, [("paper", 400), ("coffee", 30)]),
    (DUNE, "demo", 13, SOLD, 0.5, 0, [("workplace", 10), ("setup", 16)]),
    (JONAS, "admin", 5, SOLD, 0, 0, [("chair", 1), ("lamp", 1)]),
    (CEDAR, "demo", 41, "sent", 0, 0, [("chair", 20)]),  # expired by now
    (DUNE, "admin", 9, "sent", 0, 0, [("desk", 5), ("lamp", 5)]),
    (MEI, "demo", 2, "draft", 0, 0, [("coffee", 10)]),
]


def _order(number: int, contact: str, user: str, days: int, state: str, delivered: float,
           invoiced: float, lines: list[tuple[str, float]]):  # type: ignore[no-untyped-def]  # fmt: skip
    return record(
        f"order_{number}", "sales.order", contact_id=ref(contact), state=state,
        user_id=ref(f"base.user_{user}"), date=_ago(days), valid_until=_ago(days - 30),
        line_ids=[_line(key, quantity, sequence=10 * i, quantity_delivered=quantity * delivered,
                        quantity_invoiced=quantity * invoiced)
                  for i, (key, quantity) in enumerate(lines, 1)],
    )  # fmt: skip


RECORDS = [
    record("base.main_company", "org.company",  # type: ignore[arg-type]
           sales_terms="Prices hold until the day above. Delivery within ten working days of the "
                       "order. Payment within 30 days of the invoice."),
    record("template_workplace", "sales.template", name="New workplaces", valid_days=21,
           intro="Thank you for your visit. This is what we suggest for your new workplaces.",
           line_ids=[
               _text("section", "Furniture"),
               _line("desk"), _line("chair"), _line("lamp", optional=True),
               _text("section", "Service"),
               _line("setup", 2, description="Delivery, assembly and removal of the packaging."),
           ]),
    *[_order(number, *order) for number, order in enumerate(ORDERS, 1)],
    record("order_offices", "sales.order", contact_id=ref(BLUEFIN[0]), state="sent",
           user_id=ref("base.user_demo"), date=_ago(3), valid_until=_ago(-18),
           customer_reference="Second floor",
           intro="Thank you for showing us the second floor. This is what we suggest.",
           line_ids=[
               _text("section", "Furniture"),
               _line("desk", 8), _line("chair", 8, discount=5),
               _line("lamp", 8, optional=True),
               _text("section", "Service"),
               _line("setup", 6, description="Delivery, assembly and removal of the packaging."),
               _line("coffee", 5, optional=True, description="For the first weeks."),
               _text("note", "We can deliver from Monday to Thursday."),
           ]),
    *(record(f"target_{who}", "sales.target", user_id=ref(f"base.user_{who}"), period="year",
             date_start=TODAY.replace(month=1, day=1), amount=amount)
      for who, amount in (("admin", 30000), ("demo", 36000))),
    *(record(f"target_next_{who}", "sales.target", user_id=ref(f"base.user_{who}"),
             period="quarter", date_start=date(TODAY.year + 1, 1, 1), amount=amount)
      for who, amount in (("admin", 8000), ("demo", 10000))),
    record("search_waiting", "sys.saved_search", name="Waiting for the customer",
           model="sales.order", action_id=ref("action_quotations"), user_id=False,
           domain=[["state", "=", "sent"]]),
]  # fmt: skip
