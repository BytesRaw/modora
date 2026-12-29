# SPDX-License-Identifier: Apache-2.0
"""P11.10: custom fields in a JSON column, without DDL or registry rebuild."""

from __future__ import annotations

from datetime import date

import pytest
import sqlalchemy as sa

from modora.exceptions import UserError, ValidationError
from modora.modules import Loader
from modora.orm import Environment
from modora.orm import custom_fields as cf
from modora.tests import assert_query_count

FIELDS = [
    {"string": "Tier", "field_type": "selection", "selection": "gold: Gold\nsilver: Silver"},
    {"string": "Score", "field_type": "number", "indexed": True},
    {"string": "Since", "field_type": "date"},
    {"string": "Partner", "field_type": "boolean"},
    {"string": "Nickname", "field_type": "char"},
    {"string": "Account manager", "field_type": "many2one", "relation": "auth.user"},
]


@pytest.fixture(scope="module")
def registry(install_modules):
    with install_modules("contact", with_demo=True) as registry:
        yield registry


@pytest.fixture
def env(registry):
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {}, su=True)
    finally:
        cr.close()
        with registry.cursor() as own:  # drop what a test left in the registry
            registry.custom_stamp = None
            cf.sync(registry, own)


def _define(env, *specs):
    rows = env["sys.custom_field"].create(
        [{"model": "contact.contact", **spec} for spec in (specs or FIELDS)]
    )
    return {row.string: row for row in rows}


def test_fields_appear_without_ddl_and_read_write(env):
    contacts = env["contact.contact"]
    columns = {c["name"] for c in sa.inspect(env.cr.connection).get_columns("contact_contact")}
    defined = _define(env)
    assert defined["Tier"].name == "custom_tier"
    assert {"custom_tier", "custom_score", "custom_account_manager"} <= set(contacts._fields)
    assert columns == {c["name"] for c in sa.inspect(env.cr.connection).get_columns(
        "contact_contact")}  # fmt: skip
    admin = env.ref("base.user_admin")
    record = contacts.create({
        "name": "Custom Co", "custom_tier": "gold", "custom_score": 4.5,
        "custom_since": "2025-03-01", "custom_partner": True, "custom_nickname": "CC",
        "custom_account_manager": admin.id,
    })  # fmt: skip
    record.invalidate_recordset()
    assert record.custom_tier == "gold" and record.custom_score == 4.5
    assert record.custom_since == date(2025, 3, 1) and record.custom_partner is True
    assert record.custom_account_manager == admin
    assert record.custom["custom_tier"] == "gold"
    record.write({"custom_tier": "silver", "custom_nickname": False})
    record.invalidate_recordset()
    assert record.custom_tier == "silver" and not record.custom_nickname
    assert "custom_nickname" not in record.custom  # an empty value removes the key
    description = contacts.fields_get(["custom_tier", "custom_score"])
    assert description["custom_tier"]["selection"] == [["gold", "Gold"], ["silver", "Silver"]]
    assert description["custom_score"]["sortable"] and description["custom_score"]["groupable"]
    assert description["custom_score"]["custom"] is True


def test_search_sort_and_group(env):
    _define(env)
    contacts = env["contact.contact"]
    admin, demo = env.ref("base.user_admin"), env.ref("base.user_demo")
    rows = contacts.create([
        {"name": f"C{i}", "custom_tier": "gold" if i % 3 == 0 else "silver",
         "custom_score": float(i), "custom_since": f"2025-0{1 + i % 3}-1{i % 9}",
         "custom_partner": i % 2 == 0, "custom_account_manager": admin.id if i % 2 else demo.id}
        for i in range(12)
    ])  # fmt: skip
    mine = [("id", "in", rows.ids)]
    env.flush_all()
    with assert_query_count(env, 1):
        gold = contacts.search([*mine, ("custom_tier", "=", "gold")])
    assert len(gold) == 4
    assert len(contacts.search([*mine, ("custom_score", ">=", 6)])) == 6
    assert len(contacts.search([*mine, ("custom_since", "<", date(2025, 2, 1))])) == 4
    assert len(contacts.search([*mine, ("custom_partner", "=", True)])) == 6
    assert len(contacts.search([*mine, ("custom_partner", "=", False)])) == 6
    assert len(contacts.search([*mine, ("custom_tier", "in", ["gold", False])])) == 4
    assert len(contacts.search([*mine, ("custom_account_manager", "=", admin.id)])) == 6
    assert len(contacts.search([*mine, ("custom_account_manager.login", "=", "demo")])) == 6
    assert len(contacts.search([*mine, ("custom_account_manager", "ilike", "admin")])) == 6
    ordered = contacts.search(mine, order="custom_score desc")
    assert ordered[0].custom_score == 11.0
    with assert_query_count(env, 1):
        groups = contacts.read_group(mine, ["custom_tier"], ["__count", "custom_score:sum"])
    assert {g["custom_tier"]: (g["__count"], g["custom_score:sum"]) for g in groups} == {
        "gold": (4, 18.0), "silver": (8, 48.0),
    }  # fmt: skip
    by_month = contacts.read_group(mine, ["custom_since:month"], ["__count"])
    assert [(g["custom_since:month"], g["__count"]) for g in by_month] == [
        (date(2025, 1, 1), 4), (date(2025, 2, 1), 4), (date(2025, 3, 1), 4),
    ]  # fmt: skip
    by_user = contacts.read_group(mine, ["custom_account_manager"], ["__count"])
    assert {g["custom_account_manager"]: g["__count"] for g in by_user} == {
        admin.id: 6, demo.id: 6,
    }  # fmt: skip
    by_partner = contacts.read_group(mine, ["custom_partner"], ["__count"])
    assert {g["custom_partner"]: g["__count"] for g in by_partner} == {True: 6, False: 6}


def test_reading_many_records_is_constant(env):
    _define(env)
    contacts = env["contact.contact"]
    admin = env.ref("base.user_admin")
    rows = contacts.create([{"name": f"R{i}", "custom_tier": "gold",
                             "custom_account_manager": admin.id} for i in range(50)])  # fmt: skip
    env.flush_all()
    env.invalidate_all()
    rows = contacts.browse(rows.ids)
    with assert_query_count(env, 2):  # the rows (with custom), the managers that exist
        values = rows.mapped("custom_tier"), rows.mapped("custom_account_manager")
    assert set(values[0]) == {"gold"}


def test_import_export_and_views(env):
    _define(env)
    contacts = env["contact.contact"]
    names = {f["name"] for f in contacts.importable_fields()}
    assert {"custom_tier", "custom_score", "custom_account_manager"} <= names
    result = contacts.load(
        ["name", "custom_tier", "custom_score", "custom_since", "custom_account_manager"],
        [["Imported", "Gold", "7", "2025-05-04", "Administrator"]],
    )
    assert not result["messages"], result["messages"]
    imported = contacts.browse(result["ids"])
    assert imported.custom_tier == "gold" and imported.custom_score == 7.0
    assert imported.custom_since == date(2025, 5, 4)
    rows = imported.export_data(["name", "custom_tier", "custom_score", "custom_account_manager"])
    assert rows == [["Imported", "Gold", 7.0, "Administrator"]]
    views = contacts.get_views([[None, "list"], [None, "search"], [None, "form"]])["views"]
    columns = [n["attrs"]["name"] for n in views["list"]["arch"]["children"] if n["tag"] == "field"]
    assert columns[-6:] == ["custom_tier", "custom_score", "custom_since", "custom_partner",
                            "custom_nickname", "custom_account_manager"]  # fmt: skip
    search = views["search"]["arch"]["children"]
    assert {"tag": "group_by", "attrs": {"name": "group_by_custom_tier", "field": "custom_tier"},
            "children": []} in search  # fmt: skip
    assert not any(n["tag"] == "custom_fields" for n in search)


def test_definitions_are_checked_and_fixed(env):
    with pytest.raises(ValidationError, match="options"):
        _define(env, {"string": "Empty", "field_type": "selection"})
    with pytest.raises(ValidationError, match="name"):
        _define(env, {"string": "Bad", "name": "Bad Name"})
    row = _define(env, {"string": "Nickname", "field_type": "char"})["Nickname"]
    with pytest.raises(ValidationError, match="one custom field of each name"), env.cr.savepoint():
        _define(env, {"string": "Nickname", "field_type": "char"})
    with pytest.raises(ValidationError, match="cannot change"):
        row.write({"field_type": "number"})
    row.write({"string": "Alias"})  # the label may change
    assert env["contact.contact"]._fields["custom_nickname"].string == "Alias"


def test_other_processes_sync_and_deletion_strips_values(registry):
    other = registry.loader.registry()  # another process's registry
    assert "custom_codename" not in other["contact.contact"]._fields
    with registry.cursor() as cr:
        env = Environment(cr, 1, {}, su=True)
        row = env["sys.custom_field"].create(
            {"model": "contact.contact", "string": "Codename", "field_type": "char"}
        )
        env["contact.contact"].create({"name": "Agent", "custom_codename": "Falcon"})
    with other.cursor() as cr:
        cf.sync(other, cr)
        env = Environment(cr, 1, {}, su=True)
        agent = env["contact.contact"].search([("custom_codename", "=", "Falcon")])
        assert agent.name == "Agent"
        with assert_query_count(env, 1):  # the stamp only: nothing changed since
            cf.sync(other, cr)
    with registry.cursor() as cr:
        env = Environment(cr, 1, {}, su=True)
        env["sys.custom_field"].browse(row.id).unlink()
        assert "custom_codename" not in env["contact.contact"]._fields
        agent = env["contact.contact"].search([("name", "=", "Agent")])
        assert "custom_codename" not in (agent.custom or {})
        agent.unlink()
    with other.cursor() as cr:
        cf.sync(other, cr)
        assert "custom_codename" not in other["contact.contact"]._fields


@pytest.mark.pg
def test_indexed_fields_get_an_expression_index(env):
    if env.cr.dialect != "postgresql":
        pytest.skip("PostgreSQL only")
    row = _define(env, {"string": "Score", "field_type": "number", "indexed": True})["Score"]
    indexes = {i["name"] for i in sa.inspect(env.cr.connection).get_indexes("contact_contact")}
    assert "contact_contact__custom_score_cindex" in indexes
    row.write({"indexed": False})
    indexes = {i["name"] for i in sa.inspect(env.cr.connection).get_indexes("contact_contact")}
    assert "contact_contact__custom_score_cindex" not in indexes


@pytest.mark.slow
def test_filter_and_group_100000_records(env):
    """The *Done when* of P11.10: filter and group 100,000 records by a custom field."""
    _define(env, {"string": "Region", "field_type": "selection",
                  "selection": "north: North\nsouth: South\neast: East\nwest: West",
                  "indexed": True},
             {"string": "Score", "field_type": "number", "indexed": True})  # fmt: skip
    table = env["contact.contact"]._sa_table
    regions = ["north", "south", "east", "west"]
    count = 100_000
    rows = [{"name": f"Bulk {i}", "active": True,
             "custom": {"custom_region": regions[i % 4], "custom_score": float(i % 100)}}
            for i in range(count)]  # fmt: skip
    for start in range(0, count, 10_000):
        env.cr.execute(sa.insert(table), rows[start : start + 10_000])
    if env.cr.dialect == "postgresql":
        env.cr.execute(sa.text("ANALYZE contact_contact"))
    contacts = env["contact.contact"]
    bulk = [("name", "=like", "Bulk %")]
    with assert_query_count(env, 1):
        assert contacts.search_count([*bulk, ("custom_region", "=", "east")]) == count // 4
    with assert_query_count(env, 1):
        groups = contacts.read_group(bulk, ["custom_region"], ["__count", "custom_score:avg"])
    assert {g["custom_region"]: g["__count"] for g in groups} == dict.fromkeys(regions, count // 4)
    page = contacts.search_read([*bulk, ("custom_score", ">=", 99)], ["custom_region"], limit=80,
                                order="custom_score desc, id")  # fmt: skip
    assert len(page) == 80 and {row["custom_region"] for row in page} <= set(regions)


def test_the_model_is_a_link_with_its_name_beside_it(env):
    contacts = env["sys.model"].search([("name", "=", "contact.contact")])
    fields = env["sys.custom_field"]
    linked = fields.create({"model_id": contacts.id, "string": "By link"})
    named = fields.create({"model": "contact.contact", "string": "By name"})
    assert (linked | named).mapped("model") == ["contact.contact"] * 2
    assert (linked | named).mapped("model_id") == contacts
    # a form asks for what depends on the name while the link is chosen
    assert fields.onchange({"model_id": contacts.id}, ["model_id"], ["model_id", "model"])[
        "value"
    ] == {"model": "contact.contact"}
    # what it is a field of never changes; saying the same again does no harm
    named.write({"model_id": contacts.id, "model": "contact.contact"})
    other = env["sys.model"].search([("name", "=", "org.team")])
    for vals in ({"model_id": other.id}, {"model": "org.team"}, {"model_id": False}):
        with pytest.raises(ValidationError, match="cannot change"):
            named.write(vals)
    for model in ("auth.user", "no.model"):  # one that takes no fields, and none
        with pytest.raises((UserError, ValidationError)), env.cr.savepoint():
            fields.create({"model": model, "string": "Nowhere"})
    [group] = fields.read_group([("id", "in", [linked.id, named.id])], ["model_id"], ["__count"])
    assert (group["model_id"], group["__count"]) == (contacts.id, 2)
    added = fields.with_context(field_of_model=contacts.id).create({"string": "From the model"})
    assert (added.model, added.model_id) == ("contact.contact", contacts)


def test_a_field_outlives_its_module(new_database, tmp_path):
    with new_database() as db:
        loader = Loader(db, addons_path=(), data_dir=tmp_path)
        with loader.init(["contact"]).environment() as env:
            made = _define(env, {"string": "Nickname"})["Nickname"].id

        def link():
            with loader.registry().environment() as env:
                row = env["sys.custom_field"].browse(made)
                return row.model, row.model_id.name

        assert link() == ("contact.contact", "contact.contact")
        loader.uninstall(["contact"])
        assert link() == ("contact.contact", None)
        loader.install(["contact"])
        assert link() == ("contact.contact", "contact.contact")
        with db.cursor() as cr:  # a database of before there was a link
            cr.execute(sa.text("UPDATE sys_custom_field SET model_id = NULL"))
            cr.commit()
        loader.upgrade(["base"])
        assert link() == ("contact.contact", "contact.contact")
