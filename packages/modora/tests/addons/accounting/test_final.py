# SPDX-License-Identifier: Apache-2.0
"""A posted entry stays as it is (P31.1): every way in is tried, and after each of them the rows
in the database are the same as before."""

from __future__ import annotations

import contextlib
from datetime import date

import pytest
import sqlalchemy as sa

from modora.addons.base.models.sys_merge import merge_records
from modora.addons.base.models.sys_script import collect_output
from modora.exceptions import UserError
from modora.orm import Command


def rows_of(env):
    """Everything of the posted entries, their lines and the ends of the chains, as the database
    has it."""
    env.flush_all()
    found = []
    for model, where in (("accounting.entry", "state"), ("accounting.entry.line", "state"),
                         ("accounting.journal", None)):  # fmt: skip
        table = env[model]._sa_table
        stmt = sa.select(table).order_by(table.c.id)
        if where:
            stmt = stmt.where(table.c[where] == "posted")
        found.append([tuple(row) for row in env.cr.execute(stmt)])
    return found


@contextlib.contextmanager
def unchanged(env, *errors, match=None):
    """The body is refused, and nothing posted is different afterwards."""
    before = rows_of(env)
    with pytest.raises(errors or UserError, match=match), env.cr.savepoint():
        yield
        env.flush_all()
    env.invalidate_all(flush=False)
    assert rows_of(env) == before


@pytest.fixture
def entry(posted, books):
    return posted(100, contact_id=books.contact.id, reference="R-1")


SEALED = {
    "date": "2027-06-01", "memo": "Other", "reference": "R-2", "contact_id": False,
    "state": "draft", "number": "GEN/2027/00009", "position": 7, "fiscal_year": "2026",
    "number_in_year": 9, "hash": "1:0", "posted_by": False, "posted_on": "2020-01-01 00:00:00",
}  # fmt: skip


@pytest.mark.parametrize("name", SEALED)
def test_fields_of_the_entry(env, entry, name):
    with unchanged(env):
        entry.write({name: SEALED[name]})
    with unchanged(env, match="does not change"):  # past the methods: the database refuses
        entry._write_each([{name: SEALED[name]}])


def test_journal_and_reversed_entry(env, entry, posted, books):
    with unchanged(env):
        entry.journal_id = books.bank_journal
    with unchanged(env):
        entry.reverses_id = posted()


@pytest.mark.parametrize(("name", "value"), [
    ("debit", 101), ("credit", 1), ("text", "Other"), ("contact_id", False), ("foreign_amount", 5),
])  # fmt: skip
def test_fields_of_a_line(env, entry, name, value):
    line = entry.line_ids[0]
    with unchanged(env):
        line.write({name: value})
    with unchanged(env, match="lines of a posted entry|debit or a credit"):
        line._write_each([{name: value}])


def test_a_line_keeps_its_account_and_its_entry(env, entry, draft, books):
    line, other = entry.line_ids[0], draft()
    with unchanged(env):
        line.account_id = books.capital
    with unchanged(env):
        line.entry_id = other
    with unchanged(env):  # and no other line joins it
        other.line_ids[0].entry_id = entry
    with unchanged(env):
        other.line_ids[0]._write_each([{"entry_id": entry.id}])
    with unchanged(env):
        line._write_each([{"entry_id": other.id}])


def test_lines_through_the_entry(env, entry, draft, books):
    line, loose = entry.line_ids[0], draft().line_ids[0]
    new = {"account_id": books.rent.id, "debit": 5}
    for commands in (
        [Command.create(new)], [Command.update(line.id, {"debit": 5})], [Command.delete(line.id)],
        [Command.unlink(line.id)], [Command.clear()], [Command.set([])], [Command.link(loose.id)],
    ):  # fmt: skip
        with unchanged(env):
            entry.write({"line_ids": commands})
    with unchanged(env):
        env["accounting.entry.line"].create({**new, "entry_id": entry.id})


def test_what_a_line_repeats_is_not_written(env, entry):
    """The copies follow the entry: writing them is without effect, as for everybody."""
    before = rows_of(env)
    entry.line_ids[0].write({"state": "draft", "date": "2020-01-01", "balance": 5})
    assert rows_of(env) == before
    with unchanged(env):
        entry.line_ids[0]._write_each([{"state": "draft"}])


def test_deleting(env, entry, draft):
    with unchanged(env):
        entry.unlink()
    with unchanged(env):
        (draft() + entry).unlink()
    with unchanged(env):
        entry.line_ids.unlink()
    with unchanged(env):
        entry.line_ids[0].unlink()


def test_what_entries_name_is_kept(env, entry, books):
    for record in (books.rent, books.general, books.contact, entry.line_ids[0].account_id):
        with unchanged(env, Exception):
            record.unlink()
    with unchanged(env, match="its code and its company stay"):
        books.general.code = "XYZ"
    other = env["org.company"].create({"name": "Other"})
    with unchanged(env):
        books.general.company_id = other
    with unchanged(env, match="stays with its company"):
        books.rent.company_id = other
    euro = env["locale.currency"].with_context(active_test=False).search([("name", "=", "EUR")])
    with unchanged(env, match="its currency stays"):
        env.company.currency_id = euro
    before = rows_of(env)
    books.general.write({"last_position": 0, "last_hash": "1:0"})
    assert rows_of(env) == before


def test_entries_do_not_begin_as_posted(env, draft, books):
    values = {"journal_id": books.general.id, "date": "2027-05-03"}
    with unchanged(env, match="begins as a draft"):
        env["accounting.entry"].create({**values, "state": "posted"})
    with unchanged(env, match="filled when an entry is posted"):
        env["accounting.entry"].create({**values, "number": "GEN/2027/00001"})
    with unchanged(env):
        draft().state = "posted"


def test_the_database_refuses_what_is_not_balanced(env, draft, books):
    """Also from a method that forgets to look."""
    sealed = {"state": "posted", "number": "X", "position": 1, "hash": "1:0"}
    for lines in ([(books.rent, 100, 0)], [(books.rent, 100, 0), (books.bank, 0, 99)]):
        entry = draft(lines=lines)
        with unchanged(env, match="debit and credit are equal"):
            entry._write_each([sealed])
    empty = env["accounting.entry"].create({"journal_id": books.general.id})
    with unchanged(env, match="debit and credit are equal"):
        empty._write_each([sealed])
    with unchanged(env, match="with a number"):
        draft()._write_each([{**sealed, "number": False}])


def test_importing(env, entry, books):
    entries, lines = env["accounting.entry"], env["accounting.entry.line"]
    before = rows_of(env)
    for model, names, row in (
        (entries, [".id", "memo"], [entry.id, "Other"]),
        (entries, [".id", "state"], [entry.id, "draft"]),
        (entries, ["date", "journal_id/.id", "state"], ["2027-05-05", books.general.id, "posted"]),
        (entries, [".id", "line_ids/account_id/.id", "line_ids/debit"], [entry.id, books.rent.id, 5]),
        (lines, [".id", "debit"], [entry.line_ids[0].id, 5]),
        (lines, ["entry_id/.id", "account_id/.id", "debit"], [entry.id, books.rent.id, 5]),
    ):  # fmt: skip
        try:  # an update that is refused ends the import, a new row is reported
            refused = model.load(names, [row])["messages"]
        except UserError as error:
            refused = str(error)
        assert refused, names
        env.invalidate_all(flush=False)
        assert rows_of(env) == before


@pytest.mark.parametrize("code", [
    "records.write({'memo': 'Other'})", "records.line_ids.write({'debit': 5})",
    "records.unlink()", "records.sudo().write({'state': 'draft'})",
    "records.line_ids[0].unlink()", "records.write({'line_ids': [('clear', 0, 0)]})",
])  # fmt: skip
def test_scripts(env, entry, code, monkeypatch):
    monkeypatch.setattr(env.registry, "allow_scripts", True)
    with unchanged(env, Exception), collect_output():
        env["sys.script"]._execute(compile(code, "script", "exec"), entry, 5)


def test_merging(env, entry, posted, draft, books):
    """Contacts, accounts, journals and entries: none that something posted names goes."""
    other = posted(lines=[(books.capital, 5, 0), (books.bank, 0, 5)])
    with unchanged(env, match="Posted entries name Nadia Blum"):
        merge_records(books.other, books.contact)
    with unchanged(env):
        merge_records(books.capital, books.rent)
    with unchanged(env):
        merge_records(books.bank_journal, books.general)
    with unchanged(env):
        merge_records(other, entry)
    with unchanged(env):
        merge_records(draft(), entry)
    with unchanged(env):
        merge_records(entry, draft())
    wizard = env["contact.merge"].create({
        "contact_ids": [Command.set((books.contact + books.other).ids)],
        "target_id": books.other.id,
    })  # fmt: skip
    with unchanged(env):
        wizard.action_merge()
    # the other way round nothing posted changes
    before = rows_of(env)
    merge_records(books.contact, books.other)
    assert rows_of(env) == before


@pytest.mark.parametrize("statement", [
    "UPDATE accounting_entry SET memo = 'Other'",
    "UPDATE accounting_entry SET state = 'draft'",
    "UPDATE accounting_entry_line SET debit = debit + 1",
    "UPDATE accounting_entry_line SET state = 'draft'",
    "UPDATE accounting_entry_line SET entry_id = (SELECT max(id) FROM accounting_entry)",
    "DELETE FROM accounting_entry_line", "DELETE FROM accounting_entry",
    "INSERT INTO accounting_entry_line (entry_id, account_id, debit, credit)"
    " SELECT entry_id, account_id, debit, credit FROM accounting_entry_line",
])  # fmt: skip
def test_statements_typed_into_the_database(env, entry, draft, statement):
    draft()
    with unchanged(env, Exception):
        env.cr.execute(sa.text(statement))


@pytest.mark.pg
def test_truncate(env, entry):
    if env.cr.dialect != "postgresql":
        pytest.skip("only PostgreSQL has it")
    with unchanged(env, Exception):
        env.cr.execute(sa.text("TRUNCATE accounting_entry CASCADE"))


def test_what_may_still_be_done(env, entry, draft, books):
    """Notes, drafts, and what is not booked."""
    entry.message_post(body="Paid by Omar")
    entry.write({"state": "posted"})
    other = draft()
    other.write({"memo": "Other", "line_ids": [Command.clear()]})
    other.unlink()
    books.rent.write({"name": "Office rent", "note": "Since May"})
    books.general.name = "Everything else"
    copy = entry.copy()
    assert (copy.state, copy.number, copy.hash, copy.reference) == ("draft", None, None, None)
    assert len(copy.line_ids) == 2
    assert entry._reverse(date(2027, 5, 3)).state == "posted"
