# SPDX-License-Identifier: Apache-2.0
"""A small chart of accounts, journals, and the entries of half a year up to the day of the
installation: capital, rent, wages, sales and purchases, an entry taken back and a draft."""

from datetime import date, timedelta
from typing import Any

from modora.data import Command, call, record, ref
from modora.orm import fields

NOUPDATE = True  # an upgrade would move the entries to its own week

TODAY = fields.Datetime.now().date()
BUYER, CEDAR = "contact.company_bluefin", "contact.company_cedar"

ACCOUNTS = [
    ("1000", "Cash", "bank"), ("1200", "Bank", "bank"), ("1400", "Customers", "receivable"),
    ("1500", "Goods in stock", "current_asset"), ("1700", "Tax on purchases", "current_asset"),
    ("1800", "Office equipment", "fixed_asset"), ("2000", "Suppliers", "payable"),
    ("2200", "Tax on sales", "current_debt"), ("2500", "Bank loan", "long_debt"),
    ("3000", "Capital", "equity"), ("3900", "Profit of earlier years", "equity"),
    ("4000", "Sales of goods", "income"), ("4100", "Services", "income"),
    ("4900", "Other income", "other_income"), ("5000", "Goods sold", "cost"),
    ("6000", "Wages", "expense"), ("6100", "Rent", "expense"), ("6300", "Office costs", "expense"),
    ("6400", "Bank fees", "expense"), ("6800", "Depreciation", "depreciation"),
]  # fmt: skip
JOURNALS = [("gen", "GEN", "General", "general"), ("sal", "SAL", "Sales", "sale"),
            ("pur", "PUR", "Purchases", "purchase"), ("bnk", "BNK", "Bank", "bank")]  # fmt: skip


def _ago(days: int) -> date:
    return TODAY - timedelta(days=days)


def _entry(key: str, journal: str, ago: int, memo: str, lines: list[tuple[str, float]],
           contact: str | None = None, reference: str | None = None) -> Any:  # fmt: skip
    """``lines``: account and amount, debit above zero and credit below."""
    return record(
        f"entry_{key}", "accounting.entry", journal_id=ref(f"journal_{journal}"), date=_ago(ago),
        memo=memo, contact_id=ref(contact) if contact else False, reference=reference or False,
        line_ids=[
            Command.create({"account_id": ref(f"account_{code}"), "sequence": 10 * i,
                            "debit": max(amount, 0), "credit": max(-amount, 0)})
            for i, (code, amount) in enumerate(lines, 1)
        ],
    )  # fmt: skip


def _months() -> list[Any]:
    found = []
    for month in range(6):
        ago, goods, service = 165 - 30 * month, 5200 + 640 * month, 900 + 150 * (month % 3)
        sold, bought = goods + service, round(goods * 0.55, 2)
        tax_out, tax_in = round(sold * 0.15, 2), round(bought * 0.15, 2)
        found += [
            _entry(f"rent_{month}", "bnk", ago, "Office rent", [("6100", 1200), ("1200", -1200)]),
            _entry(f"wages_{month}", "gen", ago - 2, "Wages", [("6000", 2600), ("1200", -2600)]),
            _entry(f"buy_{month}", "pur", ago - 5, "Goods from Cedar & Stone",
                   [("5000", bought), ("1700", tax_in), ("2000", -round(bought + tax_in, 2))],
                   CEDAR, f"CS-{4100 + 17 * month}"),
            _entry(f"sell_{month}", "sal", ago - 9, "Goods and services",
                   [("1400", round(sold + tax_out, 2)), ("4000", -goods), ("4100", -service),
                    ("2200", -tax_out)], BUYER),
        ]  # fmt: skip
        if month < 5:
            found += [
                _entry(f"paid_{month}", "bnk", ago - 24, "Payment received",
                       [("1200", round(sold + tax_out, 2)), ("1400", -round(sold + tax_out, 2))], BUYER),
                _entry(f"pay_{month}", "bnk", ago - 25, "Payment sent",
                       [("2000", round(bought + tax_in, 2)), ("1200", -round(bought + tax_in, 2))],
                       CEDAR),
            ]  # fmt: skip
    return found


ENTRIES = [
    _entry("capital", "gen", 176, "Capital paid in", [("1200", 20000), ("3000", -20000)]),
    _entry("desks", "gen", 170, "Desks and computers", [("1800", 7200), ("1200", -7200)]),
    _entry("twice", "gen", 40, "Coffee machine", [("6300", 480), ("1200", -480)]),
    *_months(),
]  # fmt: skip

RECORDS = [
    *[record(f"account_{code}", "accounting.account", code=code, name=name, kind=kind,
             company_id=ref("base.main_company")) for code, name, kind in ACCOUNTS],
    *[record(f"journal_{key}", "accounting.journal", code=code, name=name, kind=kind,
             sequence=10 * i, company_id=ref("base.main_company"),
             **({"account_id": ref("account_1200")} if kind == "bank" else {}))
      for i, (key, code, name, kind) in enumerate(JOURNALS, 1)],
    *ENTRIES,
    *[call(ref(entry.xml_id), "action_post")
      for entry in sorted(ENTRIES, key=lambda entry: entry.values["date"])],
    call(ref("entry_twice"), "_reverse", _ago(38), "Entered twice"),
    _entry("draft", "gen", 1, "Depreciation of the equipment", [("6800", 150), ("1800", -150)]),
]  # fmt: skip
