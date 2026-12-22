# SPDX-License-Identifier: Apache-2.0
"""P13.8: the search index follows the rows and the declaration, on both databases."""

import pytest
import sqlalchemy as sa

from modora import fields, models
from modora.orm import Environment, Registry
from modora.orm.domains import Matches, Query
from modora.orm.schema import drop_columns, drop_tables


class PersonV1(models.Model):
    _name = "idx.person"
    _search_fields = ("name", "email")

    name = fields.Char(required=True)
    email = fields.Char()
    code = fields.Char()
    note = fields.Char(translate=True)
    active = fields.Boolean(default=True)


class PersonV2(models.Model):
    _name = "idx.person"
    _search_fields = ("name", "code")

    name = fields.Char()  # no longer required: SQLite rebuilds the table
    email = fields.Char()
    code = fields.Char()
    note = fields.Char(translate=True)
    active = fields.Boolean(default=True)


class PersonV3(models.Model):
    _name = "idx.person"

    name = fields.Char()
    code = fields.Char()


def names(env: Environment, *words: str) -> list[str]:
    return sorted(env["idx.person"].search(Matches(words)).mapped("name"))


def plan(env: Environment, *words: str) -> str:
    """How the database finds the words."""
    model = env["idx.person"]
    built = Query(model)
    stmt = built.select([built.table.c.id], Matches(words), order=False)
    text = str(stmt.compile(env.cr.connection, compile_kwargs={"literal_binds": True}))
    prefix = "EXPLAIN" if env.cr.dialect == "postgresql" else "EXPLAIN QUERY PLAN"
    if env.cr.dialect == "postgresql":
        env.cr.execute(sa.text("SET LOCAL enable_seqscan = off"))
    rows = env.cr.connection.exec_driver_sql(f"{prefix} {text}".replace("%", "%%")).all()
    return "\n".join(str(row) for row in rows)


def test_the_index_follows_the_rows(make_registry) -> None:
    registry = make_registry(PersonV1)
    with registry.environment() as env:
        person = env["idx.person"]
        ann, bob = person.create(
            [{"name": "Ann Meyer", "email": "ann.meyer@example.com", "code": "zebra"},
             {"name": "Bob 100% \"Quote\"", "email": None}]
        )  # fmt: skip
        assert names(env, "eyer@exam") == ["Ann Meyer"]  # part of the email
        assert names(env, "ANN", "example") == ["Ann Meyer"]  # every word, whatever the case
        assert names(env, "ann", "bob") == []
        assert names(env, "zebra") == []  # not a search field
        assert names(env, '"quo') == ['Bob 100% "Quote"']
        assert names(env, "00%") == ['Bob 100% "Quote"']
        assert names(env, "0_%") == []  # no wildcards
        assert names(env, "bob", "10") == ['Bob 100% "Quote"']  # a short word narrows
        assert names(env, "an") == ["Ann Meyer"]
        ann.email = "a.schmidt@example.org"  # found right after the change
        assert names(env, "meyer@") == []
        assert names(env, "schmidt@") == ["Ann Meyer"]
        env.cr.execute(
            sa.text("UPDATE idx_person SET name = 'Robert' WHERE id = :i"), {"i": bob.id}
        )
        env.invalidate_all()
        assert names(env, "rober") == ["Robert"]  # also what SQL wrote
        bob.active = False
        assert names(env, "rober") == []
        ann.unlink()
        assert names(env, "schmidt@") == []


def test_the_index_is_used(make_registry) -> None:
    registry = make_registry(PersonV1)
    with registry.environment() as env:
        found = plan(env, "schmidt@")
        assert "idx_person__search" in found, found


def test_the_index_follows_the_declaration(make_registry) -> None:
    registry = make_registry(PersonV1)
    assert registry.sync_schema() == []  # nothing left to do
    with registry.environment() as env:
        env["idx.person"].create({"name": "Ann", "email": "ann@example.com", "code": "zebra"})
    second = make_registry(PersonV2)
    assert second.sync_schema() == []
    with second.environment() as env:
        assert names(env, "example") == []
        assert names(env, "zebra") == ["Ann"]
        env["idx.person"].create({"name": "Bea", "code": "yacht"})
        assert names(env, "yacht") == ["Bea"]
        assert "idx_person__search" in plan(env, "yacht")
    with second.cursor() as cr:  # a module that added the field goes away
        drop_columns(cr, "idx_person", ["email", "note", "active"])
    third = make_registry(PersonV3)
    assert third.sync_schema() == []
    with third.environment() as env:
        env["idx.person"].create({"name": "Cleo"})
        assert "idx_person__search" not in plan_tables(env)
    with third.cursor() as cr:
        drop_tables(cr, ["idx_person"])
        assert not [name for name in sa.inspect(cr.connection).get_table_names() if "idx" in name]


def plan_tables(env: Environment) -> list[str]:
    return sa.inspect(env.cr.connection).get_table_names()


@pytest.mark.parametrize("fields_", [("missing",), ("note",), ("active",)])
def test_only_plain_text_columns(database, fields_) -> None:
    class Wrong(PersonV1):
        _name = "idx.person"
        _search_fields = fields_

    with pytest.raises(TypeError, match="_search_fields"):
        Registry(database, [Wrong])
