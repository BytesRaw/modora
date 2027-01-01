# SPDX-License-Identifier: Apache-2.0
"""The chain of hashes: it fits as posted, and shows what was changed past the guards."""

from __future__ import annotations

import pytest
import sqlalchemy as sa

from modora.exceptions import UserError
from modora.orm import guards


def check(env, journal):
    journal.action_check()
    return env["accounting.check"].search([("journal_id", "=", journal.id)], limit=1)


def tamper(env, statement, **values):
    """What somebody with the keys of the database could do."""
    env.flush_all()
    guards.lift_guards(env.cr)
    env.cr.execute(sa.text(statement), values)
    env.invalidate_all(flush=False)


@pytest.fixture
def three(posted):
    return posted(100) + posted(200, memo="Ümlaut — ١٢٣ 🏦") + posted(0.1, reference="R-3")


def test_what_is_posted_fits(env, three, books):
    found = check(env, books.general)
    assert (found.state, found.entries, found.problems) == ("fine", 3, None)
    assert (found.last_number, found.last_hash) == ("GEN/2027/00003", three[2].hash)
    with pytest.raises(UserError, match="stays as it is"):
        found.write({"state": "waiting"})


@pytest.mark.parametrize(("statement", "says"), [
    ("UPDATE accounting_entry SET memo = 'Other' WHERE id = :id", ["GEN/2027/00002: what was"]),
    ("UPDATE accounting_entry_line SET debit = debit * 2, credit = credit * 2"
     " WHERE entry_id = :id", ["GEN/2027/00002: what was"]),
    ("UPDATE accounting_entry_line SET debit = 7 WHERE entry_id = :id AND debit > 0",
     ["GEN/2027/00002: what was", "GEN/2027/00002: debit and credit"]),
    ("UPDATE accounting_entry_line SET date = '2020-01-01' WHERE entry_id = :id",
     ["GEN/2027/00002: a line says another day"]),
    ("UPDATE accounting_entry SET state = 'draft' WHERE id = :id",
     ["GEN/2027/00003: an entry before it is missing", "GEN/2027/00003: what was"]),
])  # fmt: skip
def test_what_was_changed_is_told(env, three, books, statement, says):
    tamper(env, statement, id=three[1].id)
    found = check(env, books.general)
    problems = (found.problems or "").splitlines()
    assert found.state == "broken" and len(problems) == len(says), problems
    for problem, begin in zip(problems, says, strict=True):
        assert problem.startswith(begin)


def test_the_last_entry_taken_away(env, three, books):
    tamper(env, "UPDATE accounting_entry SET state = 'draft' WHERE id = :id", id=three[2].id)
    found = check(env, books.general)
    assert found.problems == "The last entries are missing: 3 were posted."


def test_the_managers_are_told(env, three, books, people):
    env["accounting.check"]._cron_check()
    inbox = env["mail.inbox"]
    told = [("res_model", "=", "accounting.check")]
    assert not inbox.search(told)
    tamper(env, "UPDATE accounting_entry SET memo = 'Other' WHERE id = :id", id=three[0].id)
    env["accounting.check"]._cron_check()
    users = inbox.search(told).mapped("user_id")
    assert people.manager in users and people.bookkeeper not in users
