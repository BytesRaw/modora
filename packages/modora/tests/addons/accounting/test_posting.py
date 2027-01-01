# SPDX-License-Identifier: Apache-2.0
"""Posting: what it asks, the numbers it gives, and what it costs."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pytest

from modora.addons.accounting.models.entry import fiscal_year
from modora.db.errors import DatabaseError, is_retryable
from modora.exceptions import UserError
from modora.orm import Command
from modora.tests import assert_query_count

from .conftest import make_books


def test_an_entry_is_numbered_when_posted(env, draft, books):
    entry = draft(120)
    assert (entry.state, entry.number, entry.display_name) == ("draft", None, "Draft: Rent")
    assert (entry.amount, entry.difference) == (120, 0)
    entry.action_post()
    assert (entry.state, entry.number, entry.fiscal_year) == ("posted", "GEN/2027/00001", "2027")
    assert (entry.position, entry.posted_by.id, len(entry.hash)) == (1, 1, 66)
    assert set(entry.line_ids.mapped("state")) == {"posted"}
    assert (books.general.last_position, books.general.last_hash) == (1, entry.hash)
    assert books.rent.balance == 120


@pytest.mark.parametrize(("day", "first", "name"), [
    (date(2027, 1, 1), 1, "2027"), (date(2027, 12, 31), 1, "2027"),
    (date(2027, 3, 31), 4, "2026-27"), (date(2027, 4, 1), 4, "2027-28"),
    (date(2099, 12, 1), 7, "2099-00"),
])  # fmt: skip
def test_the_name_of_a_fiscal_year(day, first, name):
    assert fiscal_year(day, first) == name


def test_numbers_begin_anew_each_year_and_journal_without_gaps(env, draft, books):
    entries = (draft(day="2027-02-01") + draft(day="2026-12-31") + draft(day="2027-01-05")
               + draft(day="2027-01-05", journal_id=books.bank_journal.id))  # fmt: skip
    thrown_away = draft()
    thrown_away.unlink()
    entries.action_post()
    assert entries.mapped("number") == [
        "GEN/2027/00002", "GEN/2026/00001", "GEN/2027/00001", "BNK/2027/00001"]  # fmt: skip
    assert entries.mapped("position") == [3, 1, 2, 1]  # by date
    later = draft(day="2027-06-01")
    later.action_post()
    assert later.number == "GEN/2027/00003"


def test_the_fiscal_year_of_the_company(env, draft):
    env.company.fiscal_month = "4"
    entry = draft(day="2027-03-31")
    entry.action_post()
    assert entry.number == "GEN/2026-27/00001"


def test_what_posting_asks_for(env, draft, books):
    with pytest.raises(UserError, match="has no lines"):
        env["accounting.entry"].create({"journal_id": books.general.id}).action_post()
    with pytest.raises(UserError, match=r"differ by .*0\.01"):
        draft(lines=[(books.rent, 100, 0), (books.bank, 0, 99.99)]).action_post()
    owed = draft(lines=[(books.customers, 100, 0), (books.sales, 0, 100)])
    with pytest.raises(UserError, match="say whose it is"):
        owed.action_post()
    owed.contact_id = books.contact
    owed.action_post()
    assert owed.line_ids[0].contact_id == books.contact
    entry = draft()
    books.rent.active = False
    with pytest.raises(UserError, match=r"account .*Rent.* is archived"):
        entry.action_post()


def test_tenths_add_up(env, draft, books):
    lines = [(books.rent, 0.1, 0), (books.rent, 0.2, 0), (books.bank, 0, 0.3)]
    draft(lines=lines).action_post()


def test_a_reversal_is_the_opposite(env, posted, books):
    entry = posted(80)
    back = entry._reverse(date(2027, 5, 9), "Wrong month")
    assert (back.number, back.reverses_id, back.memo) == (
        "GEN/2027/00002", entry, "Reversal of GEN/2027/00001: Wrong month")  # fmt: skip
    assert [(line.account_id, line.debit, line.credit) for line in back.line_ids] == [
        (books.rent, 0, 80), (books.bank, 80, 0)]  # fmt: skip
    assert entry.reversed_by_ids == back and entry.state == "posted"
    env.invalidate_all()
    assert books.rent.balance == 0
    with pytest.raises(UserError, match="reversed already"):
        entry._reverse(date(2027, 5, 9))
    with pytest.raises(UserError, match="cannot be taken back before"):
        back._reverse(date(2027, 5, 1))
    with pytest.raises(UserError, match="is a draft"):
        entry.copy()._reverse(date(2027, 5, 9))


def test_the_wizard_reverses(env, posted):
    entries = posted(80) + posted(90)
    action = entries.action_reverse()
    wizard = env["accounting.reverse"].with_context(**action["context"]).create({
        "date": "2027-06-01", "reason": "Twice"})  # fmt: skip
    wizard.action_reverse()
    assert [entry.reversed_by_ids.state for entry in entries] == ["posted", "posted"]


def test_posting_many_costs_as_much_as_posting_one(env, draft):
    few, many = [draft() for _ in range(2)], [draft() for _ in range(40)]
    counts = []
    for group in (few, many):
        entries = env["accounting.entry"].browse([entry.id for entry in group])
        env.flush_all()
        env.invalidate_all()
        before = env.cr.query_count
        entries.action_post()
        counts.append(env.cr.query_count - before)
    assert counts[0] == counts[1], counts


def test_reading_a_list_of_entries(env, posted):
    for _ in range(5):
        posted()
    env.invalidate_all()
    spec = {"number": {}, "amount": {}, "journal_id": {"fields": {"display_name": {}}}}
    with assert_query_count(env.cr, 2):
        env["accounting.entry"].search_read_spec(spec, [])


@pytest.mark.pg
def test_two_people_post_at_once(install_modules, request):
    """The second waits for the first, is run again, and takes the next number."""
    if request.config.getoption("--db") != "pg":
        pytest.skip("SQLite has one writer at a time")
    with install_modules("accounting", with_demo=False) as registry:
        with registry.environment() as env:
            books = make_books(env)
            ids = [
                env["accounting.entry"].create({
                    "date": "2027-05-03", "journal_id": books.general.id,
                    "line_ids": [Command.create({"account_id": books.rent.id, "debit": 5}),
                                 Command.create({"account_id": books.bank.id, "credit": 5})],
                }).id
                for _ in range(8)
            ]  # fmt: skip
        retried = []

        def post(entry_id):
            while True:
                try:
                    with registry.environment() as env:
                        env["accounting.entry"].browse(entry_id).action_post()
                    return
                except DatabaseError as error:
                    if not is_retryable(error):
                        raise
                    retried.append(entry_id)

        with ThreadPoolExecutor(4) as pool:
            list(pool.map(post, ids))
        with registry.environment() as env:
            entries = env["accounting.entry"].browse(ids)
            assert sorted(entries.mapped("number_in_year")) == list(range(1, 9)), retried
            check = env["accounting.check"]._order_check(entries.mapped("journal_id"))
            assert (check.state, check.entries) == ("fine", 8), check.problems
