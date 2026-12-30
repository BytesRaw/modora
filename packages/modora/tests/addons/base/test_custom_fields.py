# SPDX-License-Identifier: Apache-2.0
"""P11.10: custom fields in a JSON column, without DDL or registry rebuild."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

import pytest
import sqlalchemy as sa

from modora.exceptions import UserError, ValidationError
from modora.modules import Loader
from modora.orm import Environment, fields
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
        _define(env, {"string": "Bad", "name": "custom_Bad Name"})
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


def test_other_requests_leave_a_field_that_is_being_made(registry):
    """They share the registry: one that came while a formula was computed took the new field
    away, and making it failed."""
    contacts = registry["contact.contact"]

    def another_request():
        with registry.cursor() as cr:
            cf.sync(registry, cr)

    another_request()
    cr = registry.cursor()
    try:
        env = Environment(cr, 1, {}, su=True)
        values = {"model": "contact.contact", "string": "Halfway", "field_type": "char"}
        env["sys.custom_field"].create({**values, "formula": "upper(name)"})
        another_request()
        assert "custom_halfway" in contacts._fields
        assert env["contact.contact"].create({"name": "Ada"}).custom_halfway == "ADA"
        cr.rollback()
        another_request()
        assert "custom_halfway" not in contacts._fields  # it was not made after all
        row = env["sys.custom_field"].create(values)
        cr.commit()
        another_request()
        assert "custom_halfway" in contacts._fields
        row.unlink()
        another_request()
        assert "custom_halfway" not in contacts._fields
        cr.commit()
        another_request()
        assert "custom_halfway" not in contacts._fields
        env["sys.custom_field"].create(values)
    finally:
        cr.close()
    another_request()
    assert "custom_halfway" not in contacts._fields  # closed, and never committed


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


def test_the_linked_model_is_a_link_too(env):
    """Found and opened like the model of the field; its technical name works in code."""
    custom, models = env["sys.custom_field"], env["sys.model"]
    user = models.search([("name", "=", "auth.user")])
    link = {"model": "contact.contact", "field_type": "many2one"}
    by_name = custom.create({**link, "string": "Manager", "relation": "auth.user"})
    by_link = custom.create({**link, "string": "Deputy", "relation_id": user.id})
    assert by_name.relation_id == by_link.relation_id == user
    assert by_name.relation == by_link.relation == "auth.user"
    assert env["contact.contact"]._fields["custom_deputy"].comodel_name == "auth.user"
    offered = models.search([("takes_links", "=", True)]).mapped("name")
    assert "auth.user" in offered and "contact.contact" in offered
    assert not {"sys.model", "auth.group"} & set(offered)
    with pytest.raises(UserError, match="cannot link"):
        custom.create({**link, "string": "Rights", "relation": "auth.group"})
    with pytest.raises(ValidationError, match="cannot change"):
        by_link.write({"relation_id": models.search([("name", "=", "contact.contact")]).id})
    text = custom.create({"model": "contact.contact", "string": "Text", "relation_id": user.id})
    assert not text.relation_id and not text.relation  # a text links to nothing
    # what a database from before has: the name only
    env.flush_all()
    env.cr.execute(sa.update(custom._sa_table).values(relation_id=None))
    env.invalidate_all()
    custom._link_models()
    assert by_name.relation_id == by_link.relation_id == user and not text.relation_id
    draft = custom.onchange({"relation_id": user.id}, ["relation_id"], ["relation"])
    assert draft["value"]["relation"] == "auth.user"


@pytest.mark.parametrize(
    ("typed", "name"),
    [("test1", "custom_test1"), ("Count Test", "custom_count_test"), ("x_size", "custom_x_size"),
     ("custom_ready", "custom_ready"), ("", "custom_my_label"), ("2nd", "custom_field_2nd")],
)  # fmt: skip
def test_the_prefix_of_a_name_need_not_be_typed(env, typed, name):
    values = {"model": "contact.contact", "string": "My label", "name": typed}
    assert env["sys.custom_field"].create(values).name == name


def test_people_say_that_a_field_has_a_formula(env):
    custom = env["sys.custom_field"]
    values = {"model": "contact.contact", "field_type": "char"}
    loud = custom.create({**values, "string": "Loud", "by_formula": True, "formula": "upper(name)"})
    assert loud.by_formula and loud.may_compute
    plain = custom.create({**values, "string": "Plain", "by_formula": False, "formula": "name"})
    assert not plain.formula and not plain.by_formula
    assert not plain.may_compute  # it holds what people enter
    with pytest.raises(ValidationError, match="Write the formula"):
        custom.create({**values, "string": "Nothing", "by_formula": True})
    # switched on, and then another type was chosen
    photo = {"string": "Photo", "field_type": "image", "by_formula": True}
    assert not custom.create({**values, **photo}).by_formula
    start = custom.onchange({}, [], ["by_formula", "may_compute"])["value"]
    assert start["may_compute"] and not start["by_formula"]
    # what was written is no reason to say it for them, nor to take it back
    asked = custom.onchange({"by_formula": True, "formula": False}, ["formula"], ["by_formula"])
    assert asked["value"].get("by_formula", True)
    loud.write({"by_formula": False})
    assert not loud.formula and loud.may_compute  # what it computed stays, so it may again
    loud.write({"by_formula": True, "formula": "lower(name)"})
    assert loud.formula == "lower(name)"


def _new_value(env, kind, default, **more):
    """The value a new contact gets for a field of ``kind`` with this default."""
    row = env["sys.custom_field"].create(
        {"model": "contact.contact", "string": "Given", "field_type": kind,
         "default_value": default, **more}
    )  # fmt: skip
    try:
        value = env["contact.contact"].default_get([row.name]).get(row.name)
        assert env["contact.contact"].create({"name": "New"})[row.name] == value
        return value
    finally:
        row.unlink()


def test_defaults_are_values_or_formulas(env):
    env = env(context={**env.context, "tz": "Asia/Riyadh"})  # UTC+3, all year
    today = fields.Date.today(env)
    now = fields.Datetime.now()
    midnight = datetime.combine(today, time()) - timedelta(hours=3)
    for text in ("now", "now()", "today", "today()", " Now "):
        assert timedelta() <= _new_value(env, "datetime", text) - now < timedelta(seconds=30)
    assert _new_value(env, "datetime", "today + 1") == midnight + timedelta(days=1)
    in_an_hour = _new_value(env, "datetime", "now() + 1/24") - now
    assert timedelta(minutes=59) < in_an_hour < timedelta(minutes=61)
    assert _new_value(env, "datetime", "2026-12-31 08:30") == datetime(2026, 12, 31, 8, 30)
    for text in ("today", "today()", "now()"):
        assert _new_value(env, "date", text) == today
    assert _new_value(env, "date", "today() + 30") == today + timedelta(days=30)
    assert _new_value(env, "date", "date(year(today), 12, 31)") == date(today.year, 12, 31)
    assert _new_value(env, "number", "1+3") == 4
    assert _new_value(env, "integer", "year(today)") == today.year
    assert _new_value(env, "boolean", "yes") is True
    assert _new_value(env, "boolean", "month(today) > 12") is False
    # a text is what it says, and a formula after =
    assert _new_value(env, "char", "now() + 1") == "now() + 1"
    assert _new_value(env, "char", "= 'Y' + text(year(today))") == f"Y{today.year}"
    options = {"selection": "high: High\nlow: Low"}
    assert _new_value(env, "selection", "low", **options) == "low"
    assert _new_value(env, "selection", "= 'high' if 1 < 2 else 'low'", **options) == "high"


@pytest.mark.parametrize(
    ("kind", "text", "why"),
    [("number", "today()", "a date"), ("integer", "name", "“name”"), ("date", "tomorrow", "“tom"),
     ("date", "today(1)", "is written today"), ("char", "= 5", "a number"),
     ("number", "2 +", "cannot be read")],
)  # fmt: skip
def test_a_wrong_default_says_why(env, kind, text, why):
    with pytest.raises(ValidationError, match="is no default value for this kind") as caught:
        _new_value(env, kind, text)
    assert why in str(caught.value)


def test_a_required_field_nobody_can_see_does_not_stop_them(env):
    secret = env["auth.group"].create({"name": "Few"})
    user = env["auth.user"].create({"name": "Uma", "login": "uma-req", "password": "uma-req-pw-1",
        "group_ids": [("link", env.ref("base.group_user").id, 0)]})  # fmt: skip
    row = env["sys.custom_field"].create(
        {"model": "contact.contact", "string": "Rank", "required": True}
    )
    contacts = env(user=user.id, su=False)["contact.contact"]
    with pytest.raises(ValidationError, match="Rank"):
        contacts.create({"name": "Without"})
    row.write({"group_ids": [("link", secret.id, 0)]})
    assert contacts.create({"name": "Without"})
