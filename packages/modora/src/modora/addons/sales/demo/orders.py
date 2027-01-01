# SPDX-License-Identifier: Apache-2.0
"""A year of orders up to the day of the installation, quotations in every state, one that was
signed, one in its second version, one that waits for an approval, and orders of the other
companies in their own currencies."""

from datetime import date, timedelta
from typing import Any

from modora.data import Command, call, record, ref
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


def _taxed(tax: str) -> dict[str, Any]:
    """The taxes of a line, where they are not those of the product."""
    return {"tax_ids": [Command.set([ref(f"catalog.{tax}")])]} if tax else {}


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
    (CEDAR, "demo", 0, SOLD, 0, 0, [("lamp", 12), ("setup", 3)]),  # the first of its month
]

# the same for the other companies, each in its currency and with its own prices
OTHER_ORDERS = {
    "north": ("USD", None, [
        (CEDAR, "demo", 142, SOLD, 1, 1, [("desk", 6), ("lamp", 6)]),
        ("contact.company_bluefin", "admin", 58, SOLD, 1, 1, [("chair", 10), ("setup", 6)]),
        (DUNE, "demo", 6, "sent", 0, 0, [("workplace", 4)]),
    ]),
    "south": ("USD", None, [
        (JONAS, "demo", 83, SOLD, 1, 1, [("paper", 120), ("coffee", 8)]),
        (MEI, "admin", 4, "draft", 0, 0, [("lamp", 6)]),
    ]),
    "harbour": ("EUR", "pricelist_harbour", [
        (CEDAR, "admin", 118, SOLD, 1, 1, [("rope", 24), ("chair", 4)]),
        ("contact.company_bluefin", "admin", 39, SOLD, 1, 0, [("rope", 40)]),
        (DUNE, "admin", 7, "sent", 0, 0, [("rope", 12), ("desk", 2)]),
    ]),
    "harbour_jeddah": ("SAR", None, [
        (DUNE, "admin", 66, SOLD, 1, 1, [("workplace", 6), ("setup", 10)]),
        (DUNE, "admin", 3, "sent", 0, 0, [("water", 600), ("coffee", 20)]),
    ]),
}  # fmt: skip


def _order(number: int | str, contact: str, user: str, days: int, state: str, delivered: float,
           invoiced: float, lines: list[tuple[str, float]], tax: str = "", **values):  # type: ignore[no-untyped-def]  # fmt: skip
    return record(
        f"order_{number}", "sales.order", contact_id=ref(contact), state=state,
        user_id=ref(f"base.user_{user}"), date=_ago(days), valid_until=_ago(days - 30),
        line_ids=[_line(key, quantity, sequence=10 * i, quantity_delivered=quantity * delivered,
                        quantity_invoiced=quantity * invoiced, **_taxed(tax))
                  for i, (key, quantity) in enumerate(lines, 1)], **values,
    )  # fmt: skip


def _company(key: str, currency: str, pricelist: str | None):  # type: ignore[no-untyped-def]
    return {
        "company_id": ref(f"base.company_{key}"), "currency_id": ref(f"locale.currency_{currency}"),
        "pricelist_id": ref(f"catalog.{pricelist}") if pricelist else False,
        "tax": "tax_harbour" if key == "harbour" else "",
    }  # fmt: skip


RECORDS = [
    # a formula, made without code as in Settings > Custom fields
    record("field_deposit", "sys.custom_field", model="sales.order", string="Deposit (30%)",
           name="custom_deposit", field_type="monetary", formula="round(total * 0.3, 2)",
           help="What we ask for when the order is placed."),
    record("rule_discount", "approval.rule", name="Discounts from 15%", model="sales.order",
           discount_from=15, company_id=ref("base.main_company"),
           user_ids=[Command.set([ref("base.user_admin")])]),
    record("base.main_company", "org.company",  # type: ignore[arg-type]
           sales_terms="Delivery within ten working days of the order. Payment within 30 days of "
                       "the invoice."),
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
    *[_order(f"{company}_{number}", *order, **_company(company, currency, pricelist))
      for company, (currency, pricelist, orders) in OTHER_ORDERS.items()
      for number, order in enumerate(orders, 1)],
    # signed online: who, when, and the document as it was
    _order("signed", MEI, "demo", 19, SOLD, 1, 0, [("desk", 1), ("chair", 1)]),
    record("signature_mei", "sales.signature", order_id=ref("order_signed"), version=1,
           name="Mei Lin", contact_id=ref(MEI), date=f"{_ago(19)} 10:20:00", ip="203.0.113.24",
           browser="Mozilla/5.0", currency_id=ref("locale.currency_USD"), total=700.35),
    call(ref("signature_mei"), "_seal"),
    # changed after the customer had it: the first version is kept
    _order("changed", ALICE, "demo", 8, "sent", 0, 0, [("desk", 4), ("chair", 4)]),
    call(ref("order_changed"), "action_revise", as_user=ref("base.user_demo")),
    call(ref("order_changed"), "write",
         {"customer_reference": "Reception", "line_ids": [_line("lamp", 4, sequence=30)]},
         as_user=ref("base.user_demo")),
    call(ref("order_changed"), "action_mark_sent", as_user=ref("base.user_demo")),
    # asked for by the demo user: the administrator finds it in the notifications
    record("order_waiting", "sales.order", contact_id=ref(DUNE), user_id=ref("base.user_demo"),
           date=_ago(1), valid_until=_ago(-29), customer_reference="Training room",
           line_ids=[_line("chair", 24, discount=18), _line("setup", 6, sequence=20)]),
    call(ref("order_waiting"), "action_mark_sent", as_user=ref("base.user_demo")),
    record("template_quotation", "mail.template", name="Quotation, with thanks",
           model="sales.order", subject="{{ object.company_id.name }}: {{ object.name }}",
           recipient_field="contact_id",
           body_html="<p>Dear {{ object.contact_id.name }},</p><p>Thank you for your interest. "
                     "Our quotation is attached, and you can read and sign it online. Call me if "
                     "anything is missing.</p><p>{{ user.name }}</p>"),
    record("activity_offices", "mail.activity", res_model="sales.order",
           res_id=ref("order_offices"), summary="Ask what they think of the quotation",
           date_deadline=f"{_ago(-2)}", kind_id=ref("mail.kind_call"),
           user_id=ref("base.user_demo")),
    *(record(f"target_{who}", "sales.target", user_id=ref(f"base.user_{who}"), period="year",
             date_start=TODAY.replace(month=1, day=1), amount=amount)
      for who, amount in (("admin", 30000), ("demo", 36000))),
    # a call: an upgrade in a later year finds the targets of that year there already
    call("sales.target", "create", [
        {"user_id": ref(f"base.user_{who}"), "period": "year", "amount": amount,
         "date_start": date(TODAY.year - 1, 1, 1)}
        for who, amount in (("admin", 26000), ("demo", 32000))
    ]),
    *(record(f"target_next_{who}", "sales.target", user_id=ref(f"base.user_{who}"),
             period="quarter", date_start=date(TODAY.year + 1, 1, 1), amount=amount)
      for who, amount in (("admin", 8000), ("demo", 10000))),
    record("search_waiting", "sys.saved_search", name="Waiting for the customer",
           model="sales.order", action_id=ref("action_quotations"), user_id=False,
           domain=[["state", "=", "sent"]]),
]  # fmt: skip
