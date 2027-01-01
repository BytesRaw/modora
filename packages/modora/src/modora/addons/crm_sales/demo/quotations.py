# SPDX-License-Identifier: Apache-2.0
"""Quotations of the deals of the CRM: one the customer has in hand, one that won the deal of a
branch, and one that was declined."""

from datetime import date, timedelta
from typing import Any

from modora.data import Command, record, ref
from modora.orm import fields

NOUPDATE = True

TODAY = fields.Datetime.now().date()


def _ago(days: int) -> date:
    return TODAY - timedelta(days=days)


def _quotation(key: str, deal: str, contact: str, state: str, days: int, *lines: Any,
               **values: Any) -> Any:  # fmt: skip
    return record(
        f"order_{key}", "sales.order", deal_id=ref(f"crm.deal_{deal}"), contact_id=ref(contact),
        state=state, user_id=ref("base.user_demo"), date=_ago(days), valid_until=_ago(days - 30),
        line_ids=[Command.create({"product_id": ref(f"catalog.product_{product}"),
                                  "quantity": quantity, "sequence": 10 * i})
                  for i, (product, quantity) in enumerate(lines, 1)], **values,
    )  # fmt: skip


RECORDS = [
    _quotation("meeting_room", "23", "contact.person_jonas", "sent", 1,
               ("desk", 3), ("chair", 8), ("lamp", 2), ("setup", 4),
               intro="As we discussed: a table for eight and light to work by."),
    _quotation("sample_room", "south_1", "contact.company_cedar", "confirmed", 37,
               ("workplace", 6), ("chair", 6), ("setup", 5),
               company_id=ref("base.company_south"), currency_id=ref("locale.currency_USD")),
    _quotation("office_move", "3", "contact.company_cedar", "declined", 143,
               ("workplace", 11), ("setup", 9), decline_reason="No budget before next year."),
]  # fmt: skip
