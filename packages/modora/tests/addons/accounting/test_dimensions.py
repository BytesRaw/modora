# SPDX-License-Identifier: Apache-2.0
"""Projects and departments: lines shared out to the last cent."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from modora.exceptions import UserError, ValidationError
from modora.orm import Command


@pytest.fixture
def projects(env):
    project, department = env["accounting.dimension"].create([
        {"name": "Project", "value_ids": [Command.create({"name": name})
                                          for name in ("Bridge", "Harbour", "Tower")]},
        {"name": "Department", "value_ids": [Command.create({"name": "Sales"})]},
    ])  # fmt: skip
    return project, department


def test_shares_add_up(env, draft, projects):
    """A third is 33.33 or 33.34 percent, and the cents are all there."""
    entry = draft(100)
    line: Any = entry.line_ids[0]
    line.value_ids = projects[0].value_ids | projects[1].value_ids
    assert line.share_ids.mapped("percent") == [33.34, 33.33, 33.33, 100]
    assert sorted(line.share_ids.mapped("amount")) == [33.33, 33.33, 33.34, 100]
    line.debit, entry.line_ids[1].credit = 0.02, 0.02
    assert sorted(line.share_ids.mapped("amount")) == [0, 0.01, 0.01, 0.02]


def test_own_shares_stay(env, draft, projects):
    line: Any = draft(100).line_ids[0]
    bridge, harbour, tower = projects[0].value_ids
    line.share_ids = [Command.create({"value_id": bridge.id, "percent": 80}),
                      Command.create({"value_id": harbour.id, "percent": 20})]  # fmt: skip
    line.value_ids = bridge | harbour | projects[1].value_ids  # one more of the other
    shares = env["accounting.dimension.share"]
    assert shares.search([]).mapped("percent") == [80, 20, 100]
    line.value_ids = bridge | tower
    assert shares.search([]).mapped("percent") == [50, 50]


def test_shares_are_whole_when_posted(env, draft, projects, books):
    entry = draft(100)
    entry.line_ids[0].share_ids = [
        Command.create({"value_id": projects[0].value_ids[0].id, "percent": 60})
    ]
    with pytest.raises(UserError, match="shares of Project are 60 %"):
        entry.action_post()
    share = env["accounting.dimension.share"].search([])
    share.percent = 100
    entry.action_post()
    assert (share.state, share.date, share.amount) == ("posted", date(2027, 5, 3), 100)


def test_a_dimension_that_is_needed(env, draft, projects, books):
    projects[0].need = "result"
    entry = draft(100)
    with pytest.raises(UserError, match="Rent: choose a Project"):
        entry.action_post()
    entry.line_ids[0].value_ids = projects[0].value_ids[0]
    entry.action_post()  # the bank needs none


def test_whose_it_is_can_be_corrected(env, draft, projects, people):
    """Shares are not sealed: nothing of what was booked changes, and the chain still fits."""
    entry = draft(100)
    entry.line_ids[0].value_ids = projects[0].value_ids[0]
    entry.action_post()
    line = entry.line_ids[0].with_user(people.bookkeeper)
    line.value_ids = projects[0].value_ids[1]
    assert line.share_ids.value_id.name == "Harbour"
    with pytest.raises(UserError, match="are 90 %"):
        line.write({"share_ids": [Command.update(line.share_ids.id, {"percent": 90})]})
    check = env["accounting.check"].create({"journal_id": entry.journal_id.id})
    assert check._problems()["problems"] == []


def test_an_opposite_entry_has_the_same_shares(env, draft, projects):
    entry = draft(100)
    entry.line_ids[0].value_ids = projects[0].value_ids
    entry.action_post()
    entry._reverse(date(2027, 6, 1))
    shares = env["accounting.dimension.share"].search([("dimension_id", "=", projects[0].id)])
    assert sum(shares.mapped("amount")) == pytest.approx(0) and len(shares) == 6
    copied = entry.copy()
    assert copied.line_ids[0].value_ids == projects[0].value_ids


def test_what_cannot_be(env, draft, projects):
    line = draft(100).line_ids[0]
    with pytest.raises(ValidationError, match="up to 100"):
        line.share_ids = [Command.create({"value_id": projects[0].value_ids[0].id, "percent": 0})]
        env.flush_all()


def test_columns_are_there_when_used(env, draft, projects):
    entry = draft(100)
    assert (entry.uses_dimensions, entry.uses_currencies) == (True, False)


def test_shares_of_a_posted_line_written_directly(env, draft, projects, people):
    """Over the API a share is a record like others: the line still gets all of its parts."""
    entry = draft(100)
    entry.line_ids[0].value_ids = projects[0].value_ids[:2]
    entry.action_post()
    shares = env["accounting.dimension.share"].with_user(people.bookkeeper).search([])
    for change in (
        lambda: shares[0].write({"percent": 10}),
        lambda: shares[0].unlink(),
        lambda: shares.create(
            {"line_id": shares[0].line_id.id, "value_id": projects[0].value_ids[2].id}
        ),
    ):
        with pytest.raises(UserError, match="have to be 100 %"), env.cr.savepoint():
            change()
            env.flush_all()
        env.invalidate_all(flush=False)
    shares[0].value_id = projects[0].value_ids[2]  # whose it is may be corrected
    shares.unlink()
    assert not entry.line_ids.mapped("share_ids")


def test_projects_of_another_company(env, draft):
    other = env["org.company"].create({"name": "Elsewhere"})
    dimension = env["accounting.dimension"].create({
        "name": "Project", "company_id": other.id, "value_ids": [Command.create({"name": "Far"})],
    })  # fmt: skip
    line: Any = draft(100).line_ids[0]
    with pytest.raises(ValidationError, match="another company"):
        line.value_ids = dimension.value_ids
        env.flush_all()


def test_shares_change_together(env, draft, projects, people):
    """50 and 50 become 30 and 70 in one save, though neither is 100 in between."""
    entry = draft(100)
    entry.line_ids[0].value_ids = projects[0].value_ids[:2]
    entry.action_post()
    line = entry.line_ids[0].with_user(people.bookkeeper)
    first, second = line.share_ids.ids
    line.write({"share_ids": [Command.update(first, {"percent": 30}),
                              Command.update(second, {"percent": 70})]})  # fmt: skip
    assert env["accounting.dimension.share"].search([], order="id").mapped("amount") == [30, 70]
