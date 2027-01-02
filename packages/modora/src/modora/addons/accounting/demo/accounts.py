# SPDX-License-Identifier: Apache-2.0
"""A small chart of accounts, journals, and projects to share costs out to."""

from modora.data import record, ref

NOUPDATE = True

ACCOUNTS = [
    ("1000", "Cash", "bank"), ("1200", "Bank", "bank"), ("1400", "Customers", "receivable"),
    ("1500", "Goods in stock", "current_asset"), ("1700", "Tax on purchases", "current_asset"),
    ("1800", "Office equipment", "fixed_asset"), ("2000", "Suppliers", "payable"),
    ("2200", "Tax on sales", "current_debt"), ("2500", "Bank loan", "long_debt"),
    ("3000", "Capital", "equity"), ("3900", "Profit of earlier years", "equity"),
    ("4000", "Sales of goods", "income"), ("4100", "Services", "income"),
    ("4900", "Other income", "other_income"), ("5000", "Goods sold", "cost"),
    ("6000", "Wages", "expense"), ("6100", "Rent", "expense"), ("6300", "Office costs", "expense"),
    ("4950", "Exchange gains", "other_income"),
    ("6400", "Bank fees", "expense"), ("6800", "Depreciation", "depreciation"),
    ("6950", "Exchange losses", "expense"),
]  # fmt: skip
JOURNALS = [("gen", "GEN", "General", "general"), ("sal", "SAL", "Sales", "sale"),
            ("pur", "PUR", "Purchases", "purchase"), ("bnk", "BNK", "Bank", "bank")]  # fmt: skip

RECORDS = [
    *[record(f"account_{code}", "accounting.account", code=code, name=name, kind=kind,
             company_id=ref("base.main_company")) for code, name, kind in ACCOUNTS],
    *[record(f"journal_{key}", "accounting.journal", code=code, name=name, kind=kind,
             sequence=10 * i, company_id=ref("base.main_company"),
             **({"account_id": ref("account_1200")} if kind == "bank" else {}))
      for i, (key, code, name, kind) in enumerate(JOURNALS, 1)],
    record("dimension_project", "accounting.dimension", name="Project",
           company_id=ref("base.main_company")),
    *[record(f"project_{key}", "accounting.dimension.value", code=code, name=name,
             dimension_id=ref("dimension_project"))
      for key, code, name in (("harbour", "P-01", "Harbour office"),
                              ("rooftop", "P-02", "Rooftop garden"))],
]  # fmt: skip
