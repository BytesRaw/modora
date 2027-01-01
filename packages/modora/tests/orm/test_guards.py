# SPDX-License-Identifier: Apache-2.0
"""P31.1: changes the database itself refuses, whoever makes them."""

from __future__ import annotations

import pytest
import sqlalchemy as sa

from modora import fields, models
from modora.db import errors
from modora.exceptions import ValidationError
from modora.orm import Command, Environment, Registry
from modora.orm.guards import _present
from modora.orm.schema import drop_columns, sync_schema
from modora.tools.sql import sql


class Paper(models.Model):
    _name = "desk.paper"

    name = fields.Char()
    state = fields.Selection([("draft", "Draft"), ("final", "Final")], default="draft")
    remark = fields.Char()
    title = fields.Char()
    line_ids = fields.One2many("desk.line", "paper_id")

    _sealed = models.Guard(
        "update", "OLD.state = 'final' AND {changed:name,state}", "A final paper stays as it is."
    )
    _kept = models.Guard("delete", "OLD.state = 'final'", "A final paper is kept.")
    _even = models.Guard(
        "update",
        "NEW.state = 'final' AND OLD.state IS DISTINCT FROM 'final' AND"
        " (SELECT COALESCE(SUM(amount), 1) FROM desk_line WHERE paper_id = NEW.id) <> 0",
        "The lines do not add up to nothing.",
    )
    _drafted = models.Guard("insert", "NEW.state = 'final'", "A paper begins as a draft.")


class Line(models.Model):
    _name = "desk.line"

    paper_id = fields.Many2one("desk.paper", ondelete="cascade")
    amount = fields.Integer()

    _closed = models.Guard(
        "insert",
        "(SELECT state FROM desk_paper WHERE id = NEW.paper_id) = 'final'",
        "A final paper takes no lines.",
    )
    _closed_too = models.Guard(
        "delete", "(SELECT state FROM desk_paper WHERE id = OLD.paper_id) = 'final'", "They stay."
    )


class PaperTranslated(models.Model):
    _inherit = "desk.paper"

    title = fields.Char(translate=True)


class PaperLater(models.Model):  # after an upgrade
    _name = "desk.paper"

    name = fields.Char(required=True)  # SQLite makes the table anew for it
    state = fields.Selection([("draft", "Draft"), ("final", "Final")], default="draft")
    remark = fields.Char()
    title = fields.Char(translate=True)
    line_ids = fields.One2many("desk.line", "paper_id")
    pages = fields.Integer(required=True, default=7)  # filled in the rows that are final too

    _sealed = models.Guard("update", "OLD.state = 'final'", "Not even a remark.")


@pytest.fixture
def registry(database):
    registry = Registry(database, [Paper, Line])
    registry.sync_schema()
    return registry


@pytest.fixture
def final(registry):
    """The id of a final paper, committed."""
    with registry.cursor() as cr:
        env = Environment(cr, 1, {}, su=True)
        paper = env["desk.paper"].create({
            "name": "A", "line_ids": [Command.create({"amount": 2}), Command.create({"amount": -2})],
        })  # fmt: skip
        env.flush_all()
        paper.state = "final"
        return paper.id


def refused(registry, statement: str, name: str, **values) -> None:
    """``statement``, which goes around the ORM, is refused by the guard ``name``."""
    with registry.cursor() as cr:
        with pytest.raises(errors.CheckViolation) as caught:
            cr.execute(sql(statement, **values))
        assert caught.value.constraint == name
        cr.rollback()


def test_a_guard_refuses_sql_that_goes_around_the_orm(registry, final):
    refused(
        registry,
        "UPDATE desk_paper SET name = 'B' WHERE id = :id",
        "desk_paper_sealed_guard",
        id=final,
    )
    refused(registry, "UPDATE desk_paper SET state = 'draft'", "desk_paper_sealed_guard")
    refused(registry, "DELETE FROM desk_paper", "desk_paper_kept_guard")
    refused(registry, "INSERT INTO desk_line (paper_id, amount) VALUES (:id, 5)",
            "desk_line_closed_guard", id=final)  # fmt: skip
    refused(
        registry,
        "DELETE FROM desk_line WHERE paper_id = :id",
        "desk_line_closed_too_guard",
        id=final,
    )
    refused(registry, "INSERT INTO desk_paper (name, state) VALUES ('C', 'final')",
            "desk_paper_drafted_guard")  # fmt: skip
    if registry.database.dialect == "postgresql":
        refused(registry, "TRUNCATE desk_paper CASCADE", "desk_paper_kept_guard")


def test_what_a_guard_does_not_name_goes_through(registry, final):
    with registry.cursor() as cr:
        cr.execute(sql("UPDATE desk_paper SET remark = 'read', name = name"))
        cr.execute(sql("INSERT INTO desk_paper (name, state) VALUES ('B', 'draft')"))
        cr.execute(sql("UPDATE desk_paper SET name = 'C' WHERE state = 'draft'"))
        cr.execute(sql("DELETE FROM desk_paper WHERE state = 'draft'"))
        assert cr.execute(sql("SELECT name, remark FROM desk_paper")).all() == [("A", "read")]


def test_the_orm_says_it_in_words(registry, final):
    with registry.cursor() as cr:
        env = Environment(cr, 1, {}, su=True)
        with pytest.raises(ValidationError, match="A final paper stays as it is"), cr.savepoint():
            env["desk.paper"].browse(final).name = "B"
        with pytest.raises(ValidationError, match="A final paper is kept"), cr.savepoint():
            env["desk.paper"].browse(final).unlink()
        uneven = env["desk.paper"].create(
            {"name": "U", "line_ids": [Command.create({"amount": 1})]}
        )
        with pytest.raises(ValidationError, match="do not add up"), cr.savepoint():
            uneven.state = "final"
        cr.rollback()


def test_a_sync_changes_guards_only_when_they_change(registry, final):
    assert registry.sync_schema() == []
    later = Registry(registry.database, [PaperLater, Line])
    assert later.sync_schema()
    assert later.sync_schema() == []
    with later.cursor() as cr:
        pages = cr.execute(sa.text("SELECT pages FROM desk_paper")).scalar()
        assert pages == 7  # the guards stood down for that
    refused(later, "UPDATE desk_paper SET remark = 'x'", "desk_paper_sealed_guard")
    refused(later, "INSERT INTO desk_line (paper_id, amount) VALUES (:id, 5)",
            "desk_line_closed_guard", id=final)  # fmt: skip
    with later.cursor() as cr:  # this guard is gone with its declaration
        cr.execute(sql("INSERT INTO desk_paper (name, state, pages) VALUES ('C', 'final', 1)"))


def test_texts_become_translated_once(registry, final, monkeypatch):
    """The guards stand down for that, and are left alone by every later sync."""
    with registry.cursor() as cr:
        cr.execute(sql("UPDATE desk_paper SET title = 'Letter'"))
    later = Registry(registry.database, [Paper, PaperTranslated, Line])
    later.sync_schema()
    with later.cursor() as cr:
        paper = Environment(cr, 1, {}, su=True)["desk.paper"].search([])
        assert paper.title == "Letter"
    refused(later, "UPDATE desk_paper SET name = 'C'", "desk_paper_sealed_guard")
    lifted = []
    monkeypatch.setattr("modora.orm.schema.lift_guards", lifted.append)
    monkeypatch.setattr("modora.orm.guards._drop", lambda cr, name: lifted.append(name))
    assert later.sync_schema() == []
    assert lifted == []


def test_a_column_a_guard_names_can_be_dropped(registry, final):
    later = Registry(registry.database, [PaperLater, Line])
    with registry.cursor() as cr:
        drop_columns(cr, "desk_paper", ["remark"])
        sync_schema(later, cr)
        assert any("sealed" in name for name in _present(cr))


def test_mistakes_in_a_declaration():
    with pytest.raises(TypeError, match="insert, update, delete"):
        models.Guard("upsert", "true", "No.")


def test_an_unknown_column_in_a_declaration(database):
    class Wrong(models.Model):
        _name = "desk.wrong"
        name = fields.Char()
        _bad = models.Guard("update", "{changed:title}", "No.")

    with pytest.raises(TypeError, match="'title' is not a stored column"):
        Registry(database, [Wrong])
