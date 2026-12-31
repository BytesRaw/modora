# SPDX-License-Identifier: Apache-2.0
"""P2.10: schema synchronisation (create, alter, drop), idempotent on both databases."""

import pytest
import sqlalchemy as sa

from modora import fields, models
from modora.orm import Environment, Registry
from modora.orm.duplicates import _sql_key, records_by_key
from modora.orm.schema import _index_names, drop_columns, drop_tables, missing_schema


class Owner(models.Model):
    _name = "inv.owner"

    name = fields.Char()


class ItemV1(models.Model):
    _name = "inv.item"

    name = fields.Char(required=True)
    qty = fields.Integer()
    owner_id = fields.Many2one("inv.owner")


class ItemV2(models.Model):  # the same model after a module upgrade
    _name = "inv.item"

    name = fields.Char()  # no longer required
    qty = fields.Integer(index=True)  # indexed now
    weight = fields.Float(digits=(10, 3), required=True, default=0)  # new column
    note = fields.Text()  # new column
    label = fields.Char(required=True, translate=True, default="Item")  # new, translated
    active = fields.Boolean(default=True)  # new: nobody archived what was there before
    owner_id = fields.Many2one("inv.owner", ondelete="cascade")  # ondelete changed
    tag_ids = fields.Many2many(
        "inv.owner", relation="inv_item_owner_tag_rel", column1="item_id", column2="owner_id"
    )

    _qty_positive = models.Constraint("qty >= 0", "Quantity must be positive.")


def inspect(registry: Registry):
    with registry.database.engine.connect() as conn:
        insp = sa.inspect(conn)
        return {
            "tables": set(insp.get_table_names()),
            "columns": {c["name"]: c for c in insp.get_columns("inv_item")},
            "indexes": {i["name"] for i in insp.get_indexes("inv_item")},
            "fks": {fk["constrained_columns"][0]: fk for fk in insp.get_foreign_keys("inv_item")},
            "checks": {c["name"] for c in insp.get_check_constraints("inv_item")},
        }


def test_create_is_idempotent(database):
    registry = Registry(database, [Owner, ItemV1])
    first = registry.sync_schema()
    assert any(statement.startswith("CREATE TABLE") for statement in first)
    assert registry.sync_schema() == []  # nothing left to do
    state = inspect(registry)
    assert {"inv_owner", "inv_item"} <= state["tables"]
    assert not state["columns"]["name"]["nullable"]
    assert state["fks"]["owner_id"]["referred_table"] == "inv_owner"


def test_upgrade_applies_changes_and_keeps_data(database):
    v1 = Registry(database, [Owner, ItemV1])
    v1.sync_schema()
    with v1.cursor() as cr:
        env = Environment(cr, 1, {}, su=True)
        owner = env["inv.owner"].create({"name": "O"})
        env["inv.item"].create(
            [{"name": "a", "qty": 1, "owner_id": owner.id}, {"name": "b", "qty": 2}]
        )

    v2 = Registry(database, [Owner, ItemV2])
    ddl = v2.sync_schema()
    assert ddl
    assert v2.sync_schema() == []  # idempotent after the upgrade too
    state = inspect(v2)
    assert {"weight", "note", "label"} <= set(state["columns"])
    assert state["columns"]["name"]["nullable"]
    assert "inv_item__qty_index" in state["indexes"]
    assert (state["fks"]["owner_id"].get("options", {}).get("ondelete") or "").upper() == "CASCADE"
    assert "inv_item_qty_positive" in state["checks"]
    assert "inv_item_owner_tag_rel" in state["tables"]

    with v2.cursor() as cr:
        env = Environment(cr, 1, {}, su=True)
        items = env["inv.item"].search([], order="name")
        assert items.mapped("name") == ["a", "b"]  # data survived (SQLite rebuilt the table)
        assert items.mapped("qty") == [1, 2]
        assert items.mapped("label") == ["Item", "Item"]  # the default of the new column
        assert items.mapped("active") == [True, True]
        env["inv.item"].create({"qty": 3})  # name is optional now
        owner = items[0].owner_id
        items[0].tag_ids = owner
        owner.unlink()  # cascades now
        assert not items[0].exists()

    # going back removes the check constraint and the field index again
    back = Registry(database, [Owner, ItemV1])
    back.sync_schema()
    state = inspect(back)
    assert "inv_item_qty_positive" not in state["checks"]
    assert "inv_item__qty_index" not in state["indexes"]


class ItemV3(models.Model):
    _name = "inv.item"

    name = fields.Char(required=True)
    qty = fields.Integer()
    owner_id = fields.Many2one("inv.owner")
    kind = fields.Selection([("a", "A"), ("b", "B")], required=True, default="a")
    code = fields.Char(required=True)  # nothing to fill existing rows with


def test_new_required_columns(database):
    """An upgraded database refuses what a new one refuses (SQLite adds columns nullable)."""
    v1 = Registry(database, [Owner, ItemV1])
    v1.sync_schema()
    with v1.cursor() as cr:
        Environment(cr, 1, {}, su=True)["inv.item"].create({"name": "a"})
    v3 = Registry(database, [Owner, ItemV3])
    with v3.cursor() as cr:
        assert missing_schema(v3, cr) == ["inv_item.code", "inv_item.kind"]
    v3.sync_schema()
    columns = inspect(v3)["columns"]
    assert not columns["kind"]["nullable"]
    assert columns["code"]["nullable"]  # until the existing rows have a value
    with v3.cursor() as cr:
        assert missing_schema(v3, cr) == []
        env = Environment(cr, 1, {}, su=True)
        assert env["inv.item"].search([]).kind == "a"
    assert v3.sync_schema() == [] or database.dialect == "postgresql"


def test_an_added_reference_is_not_rebuilt_at_each_upgrade(database):
    """SQLAlchemy does not see the ON DELETE of a column SQLite added: every later upgrade
    rebuilt the table."""

    class Linked(ItemV1):
        _inherit = "inv.item"

        first_owner_id = fields.Many2one("inv.owner", ondelete="cascade", index=True)

    Registry(database, [Owner, ItemV1]).sync_schema()
    linked = Registry(database, [Owner, ItemV1, Linked])
    assert any("first_owner_id" in statement for statement in linked.sync_schema())
    assert linked.sync_schema() == []


def test_missing_tables(database):
    registry = Registry(database, [Owner, ItemV2])
    with registry.cursor() as cr:
        assert missing_schema(registry, cr) == ["inv_item", "inv_item_owner_tag_rel", "inv_owner"]


def test_drop_columns_and_tables(database):
    v2 = Registry(database, [Owner, ItemV2])
    v2.sync_schema()
    with v2.cursor() as cr:
        env = Environment(cr, 1, {}, su=True)
        owner = env["inv.owner"].create({"name": "O"})
        env["inv.item"].create({"name": "kept", "owner_id": owner.id, "note": "x"})
    with v2.cursor() as cr:
        drop_columns(cr, "inv_item", ["note", "owner_id", "missing"])
    columns = set(inspect(v2)["columns"])
    assert "note" not in columns and "owner_id" not in columns and "name" in columns
    with v2.cursor() as cr:
        assert cr.execute(sa.text("SELECT name FROM inv_item")).scalar_one() == "kept"
        drop_tables(cr, ["inv_item_owner_tag_rel", "inv_item", "inv_owner", "not_there"])
    with database.engine.connect() as conn:
        remaining = set(sa.inspect(conn).get_table_names())
    assert not remaining & {"inv_item", "inv_owner", "inv_item_owner_tag_rel"}


@pytest.mark.sqlite_only
def test_sqlite_rebuild_keeps_foreign_keys_enforced(database):
    Registry(database, [Owner, ItemV1]).sync_schema()
    v2 = Registry(database, [Owner, ItemV2])
    v2.sync_schema()
    with database.engine.connect() as conn:
        assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
        assert not conn.exec_driver_sql("PRAGMA foreign_key_check").fetchall()


class Person(models.Model):
    _name = "inv.person"
    _duplicate_keys = {"email": "email", "phone": "phone", "name": "name"}  # noqa: RUF012

    name = fields.Char()
    email = fields.Char()
    phone = fields.Char()
    active = fields.Boolean(default=True)


def index_names(registry: Registry) -> set[str]:
    with registry.cursor() as cr:
        return _index_names(cr, sa.inspect(cr.connection), "inv_person")


def plan(env: Environment, statement: sa.Select) -> str:
    """How the database answers ``statement`` when scanning the table is no option."""
    sqlite = env.cr.dialect == "sqlite"
    if not sqlite:
        env.cr.execute(sa.text("SET LOCAL enable_seqscan = off"))
    text = statement.compile(env.cr.connection, compile_kwargs={"literal_binds": True})
    explain = "EXPLAIN QUERY PLAN " if sqlite else "EXPLAIN "
    return "\n".join(str(row) for row in env.cr.execute(sa.text(f"{explain}{text}")).all())


def test_keys_of_duplicates_are_indexed(database):
    registry = Registry(database, [Person])
    registry.sync_schema()
    keys = {"inv_person__email_key_index", "inv_person__phone_key_index"}
    assert keys <= index_names(registry)
    assert registry.sync_schema() == []  # found again, though they are on expressions
    with registry.cursor() as cr:
        env = Environment(cr, 1, {}, su=True)
        people = env["inv.person"]
        old = people.create({"email": "ada@x.example", "active": False})
        ada = people.create({"email": " Ada@X.example "})
        bob = people.create({"phone": "+1 (202) 555-0100"})
        assert records_by_key(people, "email", ["ADA@x.example", "no@x.example", None]) == {
            "ada@x.example": [ada.id, old.id]  # active ones first
        }
        assert records_by_key(people, "phone", ["+12025550100"]) == {"+12025550100": [bob.id]}
        assert records_by_key(people, "email", [""]) == {}
        table = people._sa_table
        for kind, value in (("email", "ada@x.example"), ("phone", "+12025550100")):
            found = sa.select(table.c.id).where(_sql_key(kind, table.c[kind]).in_([value]))
            assert f"inv_person__{kind}_key_index" in plan(env, found)
    with registry.cursor() as cr:  # the index goes with its column
        drop_columns(cr, "inv_person", ["phone"])
    assert index_names(registry) & keys == {"inv_person__email_key_index"}
