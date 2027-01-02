# SPDX-License-Identifier: Apache-2.0
"""Other currencies: the rate of the day, what settles what, and what the exchange made of it."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from modora.exceptions import UserError, ValidationError
from modora.orm import Command
from modora.tools import amounts


@pytest.fixture
def money(env, books):
    """A company that counts in euros. A euro is 1.25 dollars in May and 1.20 from June on,
    and 0.80 pounds."""
    currencies = {
        name: env["locale.currency"].with_context(active_test=False).search([("name", "=", name)])
        for name in ("EUR", "USD", "GBP", "JPY")
    }
    for currency in currencies.values():
        currency.active = True
    env.company.currency_id = currencies["EUR"]
    env["locale.currency.rate"].search([]).unlink()
    env["locale.currency.rate"].create([
        {"currency_id": currencies[name].id, "date": day, "rate": rate}
        for name, day, rate in (
            ("EUR", "2027-01-01", 1), ("USD", "2027-05-01", 1.25), ("USD", "2027-06-01", 1.2),
            ("GBP", "2027-01-01", 0.8),
        )
    ])  # fmt: skip
    gain, loss = env["accounting.account"].create([
        {"code": "4950", "name": "Exchange gains", "kind": "other_income"},
        {"code": "6950", "name": "Exchange losses", "kind": "expense"},
    ])  # fmt: skip
    env.company.write({"exchange_gain_account_id": gain.id, "exchange_loss_account_id": loss.id})
    return SimpleNamespace(**currencies, gain=gain, loss=loss)


@pytest.fixture
def owed(env, books, money):
    """``owed(1000, "USD", "2027-05-10")``: a posted line of the customer, below zero what they
    paid, with the amounts in euros when ``home`` says them."""

    def make(own, currency="EUR", day="2027-05-10", home=None, account=None, contact=None):
        foreign = money.__dict__[currency]
        line = {"foreign_currency_id": foreign.id, "foreign_amount": own}
        sides = {"debit": max(home, 0), "credit": max(-home, 0)} if home else {}
        back = {"foreign_currency_id": foreign.id, "foreign_amount": -own}
        entry = env["accounting.entry"].create({
            "date": day, "journal_id": books.general.id, "memo": "Invoice" if own > 0 else "Paid",
            "contact_id": (contact or books.contact).id,
            "line_ids": [
                Command.create({"account_id": (account or books.customers).id, **line, **sides}),
                Command.create({"account_id": (books.sales if own > 0 else books.bank).id, **back,
                                **({"debit": sides["credit"], "credit": sides["debit"]}
                                   if sides else {})}),
            ],
        })  # fmt: skip
        entry.action_post()
        return entry.line_ids[0]

    return make


def nothing_open(env, *lines):
    for line in lines:
        assert (line.open_amount, line.open_foreign, line.is_open) == (0, 0, False)
    return not env["accounting.entry.line"].search([("is_open", "=", True)])


def test_the_rate_of_the_day(env, owed, money):
    line = owed(1000, "USD", "2027-05-31")
    assert (line.debit, line.credit, line.foreign_amount) == (800, 0, 1000)
    assert owed(-1000, "USD", "2027-06-01").credit == 833.33
    assert (line.open_amount, line.open_foreign, line.is_open) == (800, 1000, True)
    own = owed(70, "EUR")  # the company's own currency is no other one
    assert (own.debit, own.foreign_currency_id, own.foreign_amount) == (
        70,
        env["locale.currency"],
        0,
    )
    assert owed(1000, "USD", home=812.5).debit == 812.5  # what the bank really took


def test_the_same_as_the_currency_says(env, money):
    from modora.addons.accounting.models.rates import Rates

    rates = Rates(env.company, [money.USD.id, money.GBP.id], date(2027, 7, 1))
    for day in (date(2027, 5, 1), date(2027, 5, 31), date(2027, 6, 1)):
        for source, target in ((money.USD, money.EUR), (money.USD, money.GBP)):
            assert rates.convert(123.45, source.id, target.id, day) == source.convert(
                123.45, target, env.company, day
            )


def test_a_rate_that_is_missing_is_not_one(env, owed):
    with pytest.raises(UserError, match="no exchange rate of USD for 2027-04-30"):
        owed(1000, "USD", "2027-04-30")
    with pytest.raises(UserError, match="no exchange rate of JPY"):
        owed(1000, "JPY")


def test_an_invoice_in_one_currency_paid_in_another(env, owed, money, books):
    """P31.2 is done when this leaves nothing open."""
    invoice = owed(1000, "USD", "2027-05-10")  # 800 euros
    payment = owed(-833.33, "EUR", "2027-06-10")  # what 1,000 dollars are then
    match = env["accounting.match"]._make([invoice | payment])
    assert nothing_open(env, invoice, payment)
    assert books.customers.balance == 0
    assert money.gain.balance == -33.33
    assert match.entry_id.date == date(2027, 6, 10)
    assert amounts.add(match.part_ids.mapped("amount")) == 0
    assert (match.amount, match.date) == (833.33, date(2027, 6, 10))


@pytest.mark.parametrize(("own", "currency", "result"), [
    (-960, "USD", "open"), (-1000, "USD", "settled"), (-666.67, "GBP", "settled"),
])  # fmt: skip
def test_other_ways_to_pay(env, owed, own, currency, result):
    """1,000 dollars are 666.67 pounds in June."""
    invoice = owed(1000, "USD")
    payment = owed(own, currency, "2027-06-10")
    env["accounting.match"]._make([invoice | payment])
    assert not payment.is_open
    if result == "open":
        assert (invoice.open_foreign, invoice.open_amount) == (40, 32)
        env["accounting.match"]._make([invoice | owed(-40, "USD", "2027-06-20")])
    assert nothing_open(env, invoice, payment)


def test_invoices_of_a_supplier(env, owed, money, books):
    bill = owed(-1000, "USD", account=books.suppliers)
    paid = owed(833.33, "EUR", "2027-06-10", account=books.suppliers)
    env["accounting.match"]._make([bill | paid])
    assert nothing_open(env, bill, paid) and books.suppliers.balance == 0
    assert money.loss.balance == 33.33


def test_one_payment_for_several_invoices(env, owed):
    first, second = owed(300, "USD", "2027-05-10"), owed(500, "GBP", "2027-05-20")
    third = owed(100, "EUR", "2027-05-25")
    paid = owed(-900, "EUR", "2027-06-10")  # 250 + 625 + 25
    match = env["accounting.match"]._make([first | second | third | paid])
    assert nothing_open(env, first, second, paid) is False
    assert (third.open_amount, match.entry_id.amount) == (75, 10)


def test_paid_at_another_rate(env, owed, money, people):
    """The bank took its own rate: what is left over is the exchange's, when somebody says so."""
    invoice, paid = owed(1000, "USD"), owed(-820, "EUR", "2027-06-10")
    lines = (invoice | paid).with_user(people.bookkeeper)
    action = lines.action_settle()
    wizard = env["accounting.settle"].with_user(people.bookkeeper).with_context(
        **action["context"]).create({})  # fmt: skip
    assert "16.00 stays open" in wizard.preview.replace("\N{NO-BREAK SPACE}", " ")
    wizard.rest = "exchange"
    assert "stays open" not in wizard.preview and "Gain of the exchange" in wizard.preview
    opened = wizard.action_settle()
    assert opened["res_id"] == invoice.part_ids.match_id.id
    assert nothing_open(env, invoice, paid) and money.gain.balance == -20


def test_what_is_not_paid_is_no_exchange_difference(env, owed, books):
    wizard = env["accounting.settle"].create(
        {"line_ids": [Command.set((owed(100) | owed(-90)).ids)], "rest": "exchange"}
    )
    with pytest.raises(UserError, match="no exchange difference"):
        wizard.action_settle()


def test_lines_that_do_not_settle_each_other(env, owed, books, draft):
    make = env["accounting.match"]._make
    invoice, paid = owed(100), owed(-100)
    with pytest.raises(UserError, match="one contact"):
        make([invoice | owed(-100, contact=books.other)])
    with pytest.raises(UserError, match="one account"):
        make([invoice | owed(-100, account=books.suppliers)])
    with pytest.raises(UserError, match="a debit and a credit"):
        make([invoice | owed(50)])
    with pytest.raises(UserError, match="are not settled"):
        make([draft(lines=[(books.bank, 5, 0), (books.bank, 0, 5)]).line_ids])
    make([invoice | paid])
    with pytest.raises(UserError, match="settled already"):
        make([invoice | owed(-5)])


def test_undoing(env, owed, money, books):
    invoice, paid = owed(1000, "USD"), owed(-833.33, "EUR", "2027-06-10")
    env["accounting.match"]._make([invoice | paid]).action_undo()
    assert (invoice.open_foreign, paid.open_amount) == (1000, -833.33)
    assert money.gain.balance == 0
    still = env["accounting.entry.line"].search([("is_open", "=", True)])
    assert still == invoice | paid  # the difference and its opposite settle each other
    env["accounting.match"]._make([invoice | paid])
    assert nothing_open(env, invoice, paid)


@pytest.mark.parametrize("paid", [-1000, -400])
def test_undoing_later(env, owed, people, paid):
    """In another request, which has read nothing yet, by a bookkeeper."""
    invoice, payment = owed(1000, "EUR"), owed(paid, "EUR", "2027-06-10")
    match = env["accounting.match"]._make([invoice | payment])
    env.flush_all()
    env.invalidate_all()
    match.with_user(people.bookkeeper).action_undo()
    env.flush_all()
    env.invalidate_all()
    assert (invoice.open_amount, payment.open_amount) == (1000, paid)
    assert invoice.is_open and payment.is_open


def test_settled_entries_are_not_taken_back(env, owed):
    invoice, paid = owed(1000, "USD"), owed(-1000, "USD", "2027-06-10")
    match = env["accounting.match"]._make([invoice | paid])
    for entry in (invoice.entry_id, match.entry_id):
        with pytest.raises(UserError, match="Undo that first"):
            entry._reverse(date(2027, 7, 1))
    match.action_undo()
    invoice.entry_id._reverse(date(2027, 7, 1))
    assert nothing_open(env, invoice) is False and paid.is_open


def test_the_end_of_a_period(env, owed, money, books):
    """What is open in June is valued at its rate, once, and taken back in July."""
    invoice = owed(1000, "USD")  # 800 euros, and 833.33 in June
    bank = owed(-600, "USD", contact=books.contact).entry_id.line_ids[1]  # 480, then 500
    assert bank.balance == 480
    wizard = env["accounting.valuation"].create({"date": "2027-06-30"})
    assert wizard.preview.count("in the books") == 2
    action = wizard.action_book()
    made = env["accounting.entry"].search(action["domain"])
    assert [entry.date for entry in made.sorted("date")] == [date(2027, 6, 30), date(2027, 7, 1)]
    june = books.customers._sums(end=date(2027, 6, 30))[0]
    assert june["debit"] - june["credit"] == pytest.approx(333.33)  # 400 dollars
    assert money.gain._sums(end=date(2027, 6, 30))[0]["credit"] == pytest.approx(33.33)
    assert money.gain.balance == 0 and books.customers.balance == 320
    again = env["accounting.valuation"].create({"date": "2027-06-30"})
    assert again.preview == "Everything is worth what the books say."
    with pytest.raises(UserError, match="nothing to book"):
        again.action_book()
    paid = owed(-333.33, "EUR", "2027-07-05")
    credit = env["accounting.entry.line"].search([("is_open", "=", True), ("credit", ">", 0)])
    env["accounting.match"]._make([invoice | credit | paid])
    assert nothing_open(env, invoice, paid)


def test_changing_a_draft(env, money, books, draft):
    entry = draft()
    line = entry.line_ids[0]
    line.write({"foreign_currency_id": money.USD.id, "foreign_amount": 500})
    assert (line.debit, line.credit) == (400, 0)
    line.write({"foreign_amount": -500})
    assert (line.debit, line.credit) == (0, 400)
    line.write({"foreign_currency_id": money.GBP.id})
    assert (line.debit, line.credit) == (0, 625)
    with pytest.raises(ValidationError, match="above zero for a debit"):
        line.write({"foreign_amount": 500, "debit": 0, "credit": 400})
        env.flush_all()


def test_typing_in_the_form(env, money, books):
    """The amount fills debit or credit, and follows another day."""
    form = env["accounting.entry"].new({
        "date": "2027-05-10", "journal_id": books.general.id,
        "line_ids": [Command.create({"account_id": books.rent.id,
                                     "foreign_currency_id": money.USD.id,
                                     "foreign_amount": 100})],
    })  # fmt: skip
    line = form.line_ids[0]
    line._onchange_foreign()
    assert line.debit == 80
    form.date = date(2027, 6, 10)
    form._onchange_date()
    assert line.debit == 83.33


def test_the_currency_is_sealed(env, owed, money):
    line = owed(1000, "USD")
    with pytest.raises(UserError, match="is posted and does not change"):
        line.foreign_amount = 900
    with pytest.raises(UserError, match="is posted and does not change"):
        line.foreign_currency_id = money.GBP


def test_settling_many_costs_as_much_as_settling_one(env, owed):
    def groups(count):
        return [owed(1000, "USD") | owed(-833.33, "EUR", "2027-06-10") for _ in range(count)]

    counts = []
    for made in (groups(2), groups(12)):
        env.flush_all()
        before = env.cr.query_count
        env["accounting.match"]._make(made)
        env.flush_all()
        counts.append(env.cr.query_count - before)
    assert counts[0] == counts[1], counts


def test_what_ora_finds(env, owed, books, people):
    owed(1000, "USD")
    owed(50, "EUR", "2027-05-02")
    owed(-20, account=books.suppliers)
    found = env["accounting.entry.line"].with_user(people.reader).open_items()
    assert [(row["open"], row.get("open_in")) for row in found] == [
        (800, {"USD": 1000}), (50, None), (-20, None)]  # fmt: skip
    assert found[1]["since"] == "2027-05-02" and found[0]["contact"] == "Nadia Blum"
    assert not env["accounting.entry.line"].open_items("Somebody")


def test_another_company_is_not_valued(env, owed, people):
    """The dialog shows nothing of the books of a company the user does not work for."""
    owed(1000, "USD")
    other = env["org.company"].create({"name": "Elsewhere"})
    people.bookkeeper.write({"company_ids": [Command.set(other.ids)], "company_id": other.id})
    env.flush_all()
    ours = env.company
    wizard = (
        env["accounting.valuation"]
        .with_user(people.bookkeeper)
        .create({"date": "2027-06-30", "company_id": ours.id})
    )
    assert wizard.preview == "Choose a company you work for."
    with pytest.raises(UserError, match="a company you work for"):
        wizard.action_book()
