# SPDX-License-Identifier: Apache-2.0
"""A small chart of accounts, three journals, and people who read, keep and manage the books."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from modora.orm import Command, Environment

ACCOUNTS = {
    "bank": ("1200", "Bank", "bank"), "customers": ("1400", "Customers", "receivable"),
    "suppliers": ("2000", "Suppliers", "payable"), "capital": ("3000", "Capital", "equity"),
    "sales": ("4000", "Sales", "income"), "rent": ("6100", "Rent", "expense"),
}  # fmt: skip


@pytest.fixture(scope="session")
def accounting_registry(install_modules):
    with install_modules("accounting", with_demo=False) as registry:
        yield registry


@pytest.fixture
def env(accounting_registry):
    cr = accounting_registry.cursor()
    try:
        yield Environment(cr, 1, {"lang": "en_US"}, su=True)
    finally:
        cr.close()


@pytest.fixture
def books(env):
    return make_books(env)


def make_books(env):
    accounts = env["accounting.account"].create([
        {"code": code, "name": name, "kind": kind} for code, name, kind in ACCOUNTS.values()
    ])  # fmt: skip
    journals = env["accounting.journal"].create([
        {"code": "GEN", "name": "General", "kind": "general"},
        {"code": "BNK", "name": "Bank", "kind": "bank", "account_id": accounts[0].id},
    ])  # fmt: skip
    contact = env["contact.contact"].create({"name": "Nadia Blum"})
    other = env["contact.contact"].create({"name": "Nadia Blum (old)"})
    return SimpleNamespace(**dict(zip(ACCOUNTS, accounts, strict=True)), general=journals[0],
                           bank_journal=journals[1], contact=contact, other=other)  # fmt: skip


@pytest.fixture
def people(env):
    """Somebody of each group."""
    return SimpleNamespace(**{
        name: env["auth.user"].create({
            "name": name.title(), "login": name, "email": f"{name}@example.com",
            "password": "secret-words-9",
            "group_ids": [Command.set([env.ref(f"accounting.group_{name}").id])],
        })
        for name in ("reader", "bookkeeper", "manager")
    })  # fmt: skip


@pytest.fixture
def draft(env, books):
    """``draft(amount, …)``: an entry of the rent, paid by the bank."""

    def make(amount=100, day="2027-05-03", lines=None, **values):
        lines = lines or [(books.rent, amount, 0), (books.bank, 0, amount)]
        return env["accounting.entry"].create({
            "date": day, "journal_id": books.general.id, "memo": "Rent", **values,
            "line_ids": [Command.create({"account_id": account.id, "debit": debit,
                                         "credit": credit}) for account, debit, credit in lines],
        })  # fmt: skip

    return make


@pytest.fixture
def posted(draft):
    def make(*args, **values):
        entry = draft(*args, **values)
        entry.action_post()
        return entry

    return make
