# SPDX-License-Identifier: Apache-2.0
"""Who may read, keep and manage the books, and of which company."""

from __future__ import annotations

from datetime import date

import pytest

from modora.exceptions import AccessError
from modora.orm import Command


def test_readers_read(env, posted, people, books):
    entry = posted()
    own = env(user=people.reader.id, su=False)
    mine = entry.with_env(own)
    assert mine.line_ids[0].account_id.display_name == "6100 Rent"
    assert own["accounting.account"].balances()[0]["code"] == "1200"
    for attempt in (
        lambda: mine.copy(), lambda: mine.action_post(), lambda: mine.action_reverse(),
        lambda: mine._reverse(date(2027, 6, 1)), lambda: books.rent.with_env(own).write({"name": "X"}),
        lambda: books.general.with_env(own).action_check(),
    ):  # fmt: skip
        with pytest.raises(AccessError):
            attempt()


def test_bookkeepers_post_and_reverse(env, draft, people, books):
    own = env(user=people.bookkeeper.id, su=False)
    entry = draft().with_env(own)
    entry.action_post()
    assert entry.posted_by == people.bookkeeper
    wizard = own["accounting.reverse"].with_context(active_ids=entry.ids).create({
        "date": "2027-06-01", "correct": True})  # fmt: skip
    action = wizard.action_reverse()
    assert own["accounting.entry"].browse(action["res_id"]).state == "draft"
    assert entry.reversed_by_ids.state == "posted"
    for attempt in (
        lambda: own["accounting.account"].create({"code": "1", "name": "X"}),
        lambda: own["accounting.journal"].create({"code": "X", "name": "X"}),
        lambda: books.general.with_env(own).action_check(),
    ):
        with pytest.raises(AccessError):
            attempt()


def test_other_companies_keep_their_books(env, posted, people):
    entry = posted()
    other = env["org.company"].create({"name": "Other"})
    people.manager.write({"company_ids": [Command.set([other.id])], "company_id": other.id})
    own = env(user=people.manager.id, su=False)
    assert not own["accounting.entry"].search([])
    assert not own["accounting.entry.line"].search([])
    assert own["accounting.account"].balances() == []
    with pytest.raises(AccessError):
        entry.with_env(own).read(["memo"])


def test_nobody_else(env, posted):
    entry = posted()
    user = env["auth.user"].create({"name": "Sam", "login": "sam", "email": "sam@example.com"})
    own = env(user=user.id, su=False)
    for model in ("accounting.entry", "accounting.entry.line", "accounting.account"):
        with pytest.raises(AccessError):
            own[model].search_read([], ["display_name"])
    with pytest.raises(AccessError):
        entry.with_env(own).action_post()


def test_accounts_are_found_by_code_and_name(env, books):
    search = env["accounting.account"].name_search
    names = lambda text: [name for _id, name in search(text)]  # noqa: E731
    assert names("12") == ["1200 Bank"] and names("bank") == ["1200 Bank"]
    assert names("1200 Ba") == ["1200 Bank"] and names("6100 Rent") == ["6100 Rent"]


def test_a_new_line_proposes_what_is_missing(env, draft, books):
    entry = draft(lines=[(books.rent, 75, 0), (books.rent, 0.1, 0)])
    line = env["accounting.entry.line"].new({"entry_id": entry.id, "account_id": books.bank.id})
    line._onchange_account()
    assert (line.debit, line.credit) == (0, 75.1)
