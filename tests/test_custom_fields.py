# SPDX-License-Identifier: Apache-2.0
"""Fields without code (ARCHITECTURE §6.7) on orders and their lines: every kind, formulas and
the rules of a field."""

from __future__ import annotations

import base64
from datetime import date, datetime, timedelta

import pytest
import sqlalchemy as sa

from modora.exceptions import AccessError, UserError, ValidationError
from modora.orm import Environment, fields
from modora.orm import custom_fields as cf
from modora.tests import assert_query_count, run_jobs

ORDER, LINE, CONTACT = "shop.order", "shop.order.line", "contact.contact"
PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 20).decode()


@pytest.fixture(scope="module")
def registry(install_modules):
    with install_modules("shop", "crm", with_demo=True) as registry:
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


def define(env, model, label, kind="char", **values):
    return env["sys.custom_field"].create(
        {"model": model, "string": label, "field_type": kind, **values}
    )


def customer(env, **values):
    return env[CONTACT].create({"name": "Ada", **values})


def order(env, *lines, **values):
    who = values.pop("customer_id", None) or customer(env).id
    return env[ORDER].create({
        "customer_id": who, **values,
        "line_ids": [("create", 0, {"product": f"P{i}", "quantity": q, "price": p})
                     for i, (q, p) in enumerate(lines)],
    })  # fmt: skip


# ---------------------------------------------------------------- P26.1: kinds
def test_values_of_every_kind(env):
    tags = env["contact.tag"].create([{"name": "Zebra"}, {"name": "Apple"}, {"name": "Lost"}])
    values = {
        "text": ("Two\nlines", "Two\nlines"),
        "html": ("<p>Hi</p>", "<p>Hi</p>"),
        "integer": (7, 7),
        "number": (2.5, 2.5),
        "monetary": (10.005, 10.01),
        "datetime": ("2026-03-01 10:30:00", datetime(2026, 3, 1, 10, 30)),
        "email": ("ada@example.com", "ada@example.com"),
        "phone": ("+966 11 000", "+966 11 000"),
        "url": ("https://example.com", "https://example.com"),
        "binary": (base64.b64encode(b"content").decode(), b"content"),
        "image": (PNG, base64.b64decode(PNG)),
    }
    for kind in values:
        define(env, ORDER, f"Kind {kind}", kind)
    define(env, ORDER, "Labels", "many2many", relation="contact.tag")
    given = {f"custom_kind_{kind}": value for kind, (value, _back) in values.items()}
    record = order(env, custom_labels=[("set", 0, tags.ids)], **given)
    for _round in range(2):
        for kind, (_value, back) in values.items():
            assert record[f"custom_kind_{kind}"] == back, kind
        assert set(record.custom_labels) == set(tags)
        env.invalidate_all()
    assert record.custom_labels.mapped("name") == ["Apple", "Lost", "Zebra"]
    # written, emptied, copied
    record.write({"custom_kind_integer": 8, "custom_labels": [("unlink", tags[0].id, 0)],
                  "custom_kind_binary": False})  # fmt: skip
    env.invalidate_all()
    assert record.custom_kind_integer == 8 and not record.custom_kind_binary
    assert record.custom_labels.mapped("name") == ["Apple", "Lost"]
    tags[2].unlink()
    env.invalidate_all()
    assert record.custom_labels.mapped("name") == ["Apple"]  # no link to what is gone
    copy = record.copy()
    env.invalidate_all()
    assert copy.custom_kind_email == "ada@example.com" and copy.custom_labels == tags[1]
    assert copy.custom_kind_image == base64.b64decode(PNG)
    shown = record.fields_get(["custom_kind_email", "custom_kind_image", "custom_labels"])
    assert shown["custom_kind_email"]["widget"] == "email"
    assert shown["custom_kind_image"]["widget"] == "image"
    assert shown["custom_labels"]["relation"] == "contact.tag"
    assert "custom" not in env[ORDER].with_user(env.ref("base.user_admin")).fields_get()


def test_filters_groups_and_sorting(env):
    define(env, ORDER, "Boxes", "integer")
    define(env, ORDER, "Deposit", "monetary")
    define(env, ORDER, "Delivery", "datetime")
    define(env, ORDER, "Labels", "many2many", relation="contact.tag")
    red, blue = env["contact.tag"].create([{"name": "Red"}, {"name": "Blue"}])
    rows = env[ORDER].browse([
        order(env, custom_boxes=i, custom_deposit=i * 1.5,
              custom_delivery=datetime(2026, 1 + i % 2, 3, 23, 0),
              custom_labels=[red.id] if i % 2 else [blue.id, red.id] if i else []).id
        for i in range(6)
    ])  # fmt: skip
    env.flush_all()
    mine = [("id", "in", rows.ids)]
    orders = env[ORDER]

    def found(*domain):
        with assert_query_count(env, 1):
            return sorted(rows.ids.index(i) for i in orders.search([*mine, *domain]).ids)

    assert found(("custom_boxes", ">", 3)) == [4, 5]
    assert found(("custom_boxes", "in", [0, 1])) == [0, 1]
    assert found(("custom_delivery", ">=", "2026-02-01")) == [1, 3, 5]
    assert found(("custom_labels", "in", [blue.id])) == [2, 4]
    assert found(("custom_labels", "=", False)) == [0]
    assert found(("custom_labels", "ilike", "re")) == [1, 2, 3, 4, 5]
    assert found(("custom_labels.name", "=", "Blue")) == [2, 4]
    assert orders.search(mine, order="custom_boxes desc")[0] == rows[5]
    groups = orders.read_group(mine, ["custom_delivery:month"], ["custom_deposit:sum"])
    assert [(g["custom_delivery:month"], g["custom_deposit:sum"]) for g in groups] == [
        (date(2026, 1, 1), 9.0), (date(2026, 2, 1), 13.5),
    ]  # fmt: skip
    by_boxes = orders.read_group(mine, ["custom_boxes"], ["__count"], limit=2)
    assert [g["custom_boxes"] for g in by_boxes] == [0, 1]


def test_records_that_link_here_through_a_custom_link(env):
    link = define(env, ORDER, "Courier", "many2one", relation=CONTACT)
    define(env, CONTACT, "Deliveries", "one2many", relation=ORDER, inverse_name=link.name)
    define(env, CONTACT, "Orders placed", "one2many", relation=ORDER, inverse_name="customer_id")
    courier = customer(env)
    first, second = order(env, custom_courier=courier.id), order(env)
    assert courier.custom_deliveries == first
    second.custom_courier = courier
    assert courier.custom_deliveries == first | second
    first.custom_courier = False
    assert courier.custom_deliveries == second
    env.invalidate_all()
    assert courier.custom_deliveries == second
    contacts = env[CONTACT]
    assert contacts.search([("custom_deliveries", "in", second.ids)]) == courier
    assert contacts.search([("custom_orders_placed.id", "=", second.id)]) == second.customer_id
    courier.write({"custom_deliveries": [("create", 0, {"customer_id": courier.id})]})
    assert len(courier.custom_deliveries) == 2
    with pytest.raises(ValidationError, match="links to this one"):
        define(env, CONTACT, "Nothing", "one2many", relation=ORDER, inverse_name="company_id")
    with pytest.raises(UserError, match="Deliveries"):
        link.unlink()


def test_a_field_of_a_linked_record(env):
    tag = env["contact.tag"].create({"name": "Gold"})
    define(env, CONTACT, "Tier", "selection", selection="a: First\nb: Second")
    define(env, ORDER, "Customer tier", "related", related="customer_id.custom_tier")
    define(env, ORDER, "Country", "related", related="customer_id.country_id")
    define(env, ORDER, "Their tags", "related", related="customer_id.tag_ids")
    define(env, ORDER, "Portrait", "related", related="customer_id.image")
    who = customer(env, custom_tier="a", tag_ids=[tag.id], image=PNG,
                   country_id=env["locale.country"].search([("code", "=", "SA")]).id)  # fmt: skip
    record = order(env, customer_id=who.id)
    mine = ("id", "in", record.ids)
    env.flush_all()
    env.invalidate_all()
    assert record.custom_customer_tier == "a" and record.custom_country.code == "SA"
    assert record.custom_their_tags == tag and record.custom_portrait == base64.b64decode(PNG)
    assert env[ORDER].search([("custom_customer_tier", "=", "a"), mine]) == record
    assert env[ORDER].search([("custom_country.code", "=", "SA"), mine]) == record
    assert env[ORDER].search([("custom_their_tags", "in", tag.ids), mine]) == record
    shown = record.fields_get(["custom_customer_tier"])["custom_customer_tier"]
    assert shown["selection"] == [["a", "First"], ["b", "Second"]] and shown["readonly"]
    who.custom_tier = "b"  # stored on the order, and follows its source
    assert env[ORDER].search([("custom_customer_tier", "=", "b"), mine]) == record
    for path, said in (("customer_id", "linked record"), ("customer_id.nope", "nope"),
                       ("line_ids.price", "one record")):  # fmt: skip
        with pytest.raises(ValidationError, match=said), env.cr.savepoint():
            define(env, ORDER, "Wrong", "related", related=path)


def test_import_and_export(env):
    define(env, ORDER, "Boxes", "integer")
    define(env, ORDER, "Labels", "many2many", relation="contact.tag")
    define(env, ORDER, "Twice", "integer", formula="custom_boxes * 2")
    env["contact.tag"].create([{"name": "Red"}, {"name": "Blue"}])
    who = customer(env, name="Only one")
    names = {column["name"] for column in env[ORDER].importable_fields()}
    assert {"custom_boxes", "custom_labels"} <= names and "custom_twice" not in names
    result = env[ORDER].load(["customer_id", "custom_boxes", "custom_labels"],
                             [["Only one", "4", "Red, Blue"]])  # fmt: skip
    assert not result["messages"]
    [row] = (
        env[ORDER]
        .browse(result["ids"])
        .export_data(["customer_id", "custom_boxes", "custom_labels", "custom_twice"])
    )
    assert row[0] == who.name and row[1] == 4 and row[3] == 8
    assert sorted(row[2].split(", ") if isinstance(row[2], str) else row[2]) == ["Blue", "Red"]


# ---------------------------------------------------------------- P26.2: formulas
def test_a_formula_over_lines_follows_every_change(env):
    define(env, ORDER, "Pieces", "number", formula="sum(line_ids.quantity) * 2")
    define(env, LINE, "Weight", "number")
    define(env, LINE, "Gross", "number", formula="quantity * custom_weight")
    define(env, ORDER, "Load", "number", formula=(
        "sum(line.custom_gross for line in line_ids if line.quantity > 1)"))  # fmt: skip
    record = order(env, (1, 10), (3, 5))
    assert record.custom_pieces == 8 and record.custom_load == 0
    record.line_ids.write({"custom_weight": 2})
    assert record.custom_load == 6
    record.line_ids[0].quantity = 4
    assert record.custom_pieces == 14 and record.custom_load == 14
    record.line_ids[1].unlink()
    env.flush_all()
    env.invalidate_all()
    assert record.custom_pieces == 8 and record.custom_load == 8
    assert env[ORDER].search([("custom_pieces", "=", 8), ("id", "=", record.id)]) == record
    total = env[LINE].read_group([("order_id", "=", record.id)], [], ["custom_gross:sum"])
    assert total[0]["custom_gross:sum"] == 8
    with pytest.raises(UserError, match="computed"):
        record.custom_pieces = 3


def test_a_form_shows_what_the_server_stores(env):
    define(env, ORDER, "Pieces", "number", formula="sum(line_ids.quantity) * 2")
    define(env, LINE, "Fee", "monetary", formula="subtotal * 0.1")
    define(env, ORDER, "Boxes", "integer")
    define(env, ORDER, "Per box", "number",
           formula="custom_pieces / custom_boxes if custom_boxes else 0")  # fmt: skip
    record = order(env, (1, 10), (3, 5), custom_boxes=2)
    env.flush_all()
    lines = [("update", record.line_ids[0].id, {"quantity": 5}),
             ("create", 0, {"product": "New", "quantity": 2, "price": 1})]  # fmt: skip
    change = {"line_ids": lines, "custom_boxes": 4}
    shown = record.onchange(
        change, ["line_ids", "custom_boxes"], ["custom_pieces", "custom_per_box", "custom_boxes"],
        totals={"line_ids": ["custom_fee:sum"]},
    )  # fmt: skip
    assert shown["value"]["custom_pieces"] == 20 and shown["value"]["custom_per_box"] == 5
    assert shown["totals"]["line_ids"] == {"custom_fee:sum": 6.7}
    record.write(change)
    env.flush_all()
    env.invalidate_all()
    assert record.custom_pieces == 20 and record.custom_per_box == 5
    assert round(sum(record.line_ids.mapped("custom_fee")), 2) == 6.7


FORMULAS = [
    ("number", "round(10 / 4, 1) + abs(-2) + ceil(1.2) + floor(1.8)", 7.5),
    ("number", "10 / 0", 0.0),
    ("number", "7 // 2 + 7 % 4", 6),
    ("number", "max(line_ids.price) - min(line_ids.price) + avg(line_ids.quantity)", 7.0),
    ("number", "count(line_ids) + count(l for l in line_ids if l.price == 5)", 3),
    ("number", "max(1, line_count, 0) + len('abc')", 5),
    ("char", "customer_id.name + ': ' + state", "Ada: draft"),
    ("char", "upper(customer_id.name) + lower('X') + text(2.50) + text(1.005, 2)", "ADAx2.51.01"),
    ("char", "join(line_ids.product, ' / ')", "P0 / P1"),
    ("char", "customer_id.email + 'x'", "x"),
    ("char", "text(date(2026, 1, 31) + 1)", "2026-02-01"),
    ("char", "'big' if amount_total >= 25 else 'small'", "big"),
    ("boolean", "any(l.price > 9 for l in line_ids) and not all(l.price > 9 for l in line_ids)", True),
    ("boolean", "state in ['draft', 'done'] and 'da' in customer_id.name", True),
    ("boolean", "customer_id.country_id == None and customer_id.email == ''", True),
    ("boolean", "date > '2026-01-01' and date < date(2027, 1, 1)", True),
    ("date", "add_months(date(2026, 1, 31), 1)", date(2026, 2, 28)),
    ("date", "date(date) + 7", date(2026, 5, 13)),
    ("number", "date(date) - date(2026, 5, 1)", 5),
    # days between a day and a moment are whole ones, whatever the hour
    ("number", "date(2026, 5, 10) - date", 4),
    ("number", "date - date(2026, 5, 1)", 5),
    ("number", "(date + 1.5) - date", 1.5),
    ("number", "year(date) * 100 + month(date) + weekday(date) / 10", 202605.3),
    ("datetime", "date + 0.5", datetime(2026, 5, 6, 20, 0)),
    ("date", "customer_id.country_id.create_date + 1 if customer_id.country_id else None", None),
    ("integer", "sum(line_ids.price) / 2", 8),
    # a number that is none (infinity minus infinity) gives no result, and saving goes on
    ("number", "floor(1e308 * 10 - 1e308 * 10)", 0.0),
    ("char", "text(1e308 * 10 - 1e308 * 10)", None),
    ("date", "date + (1e308 * 10 - 1e308 * 10)", None),
    ("number", "count(floor(l.price * 1e308 * 10 - 1e308 * 100) for l in line_ids)", 0),
]  # fmt: skip


@pytest.mark.parametrize(("kind", "formula", "expected"), FORMULAS)
def test_the_language_of_formulas(env, kind, formula, expected):
    record = order(env, (1, 10), (3, 5), date=datetime(2026, 5, 6, 8, 0))
    define(env, ORDER, "Result", kind, formula=formula)
    env.invalidate_all()
    assert record.custom_result == expected


REFUSED = [
    ("nope + 1", "nope"),
    ("customer_id.nope", "nope"),
    ("sum(line_ids)", "number"),
    ("note * 2", "does not go with"),
    ("note + 2", r"text\(…\)"),
    ("customer_id", "cannot hold"),
    ("amount_total > 'x'", "alike"),
    ("today - date", "change by themselves"),
    ("now() - create_date", "change by themselves"),
    ("now(1)", "is written now"),
    ("__import__('os')", "function"),
    ("().__class__", "dot"),
    ("customer_id.name.upper()", "function"),
    ("env", "env"),
    ("[l.price for l in line_ids][0]", "brackets"),
    ("sum(l.price for l in line_ids", "read near"),
    ("lambda: 1", "cannot be used"),
    ("2 ** 100", "cannot be used"),
    ("(" * 300 + "1" + ")" * 300, "long|read"),
    ("sum(sum(m.quantity for m in line_ids) for l in line_ids)", "one list"),
]


@pytest.mark.parametrize(("formula", "said"), REFUSED)
def test_a_mistake_is_told_when_the_field_is_saved(env, formula, said):
    with pytest.raises(ValidationError, match=said):
        define(env, ORDER, "Wrong", "number", formula=formula)


def test_secrets_are_not_for_formulas(env):
    with pytest.raises(ValidationError, match="cannot be used"):
        define(env, ORDER, "Leak", "char", formula="create_uid.password_hash")


def test_circles_are_refused_with_their_path(env):
    define(env, ORDER, "Total", "number", formula="amount_total * 2")
    define(env, ORDER, "Margin", "number", formula="custom_total - 1")
    total = env["sys.custom_field"].search([("name", "=", "custom_total")])
    with pytest.raises(ValidationError, match="Total → Margin → Total"), env.cr.savepoint():
        total.formula = "custom_margin + 1"
    define(env, LINE, "Share", "number", formula="subtotal / order_id.custom_margin")
    with pytest.raises(ValidationError, match=r"Share \(.*\) → Margin → Total"):
        total.formula = "sum(line_ids.custom_share)"
    with pytest.raises(ValidationError, match="Depth → Depth"):
        define(env, CONTACT, "Depth", "number", formula="parent_id.custom_depth + 1")


def test_a_live_formula_uses_today_and_is_not_filtered(env):
    define(env, ORDER, "Age", "integer", formula="today - date", live=True)
    day = fields.Date.today(env) - timedelta(days=3)
    record = order(env, date=datetime(day.year, day.month, day.day, 23, 0))
    assert record.custom_age == 3  # at any hour of today
    assert "custom_age" not in (record.sudo().custom or {})
    shown = record.fields_get(["custom_age"])["custom_age"]
    assert not (shown["store"] or shown["sortable"] or shown["groupable"] or shown["searchable"])
    with pytest.raises(ValueError, match="custom_age"):
        env[ORDER].search([("custom_age", "=", 3)])
    row = env["sys.custom_field"].search([("name", "=", "custom_age")])
    row.write({"formula": "line_count * 2", "live": False})
    assert env[ORDER].search([("custom_age", "=", 0), ("id", "=", record.id)])
    row.live = True
    env.flush_all()
    env.invalidate_all()
    assert "custom_age" not in (record.sudo().custom or {})


def test_a_live_formula_uses_now(env):
    define(env, ORDER, "Hours", "number", formula="(now() - date) * 24", live=True)
    record = order(env, date=fields.Datetime.now() - timedelta(hours=5))
    assert 5 <= record.custom_hours < 5.05
    offered = env["sys.custom_field"].formula_help(ORDER, "no", 2)["items"]
    assert "now" in [item["insert"] for item in offered]


def test_formulas_compute_in_batches(env):
    who = customer(env, email="ada@example.com")
    rows = env[ORDER].create([
        {"customer_id": who.id, "line_ids": [
            ("create", 0, {"product": "A", "quantity": i % 3 + 1, "price": 2}) for _n in range(3)]}
        for i in range(60)
    ])  # fmt: skip
    env.flush_all()
    row = define(env, ORDER, "Pieces", "number",
                 formula="sum(line_ids.quantity) + len(customer_id.email)")  # fmt: skip
    env.invalidate_all()
    with assert_query_count(env, 1):
        assert set(env[ORDER].browse(rows.ids).mapped("custom_pieces")) == {18.0, 21.0, 24.0}
    env.invalidate_all()
    # whatever their number: the orders, their lines, their customers and the update
    with assert_query_count(env, 5):
        env["sys.custom_field"].browse(row.id)._calculate_batch(0, 1000)
        env.flush_all()


def test_a_large_table_is_computed_by_jobs(env, monkeypatch):
    from modora.addons.base.models import sys_custom_field as module

    monkeypatch.setattr(module, "AT_ONCE", 10)
    monkeypatch.setattr(module, "BATCH", 25)
    who = customer(env)
    rows = env[ORDER].create([{"customer_id": who.id} for _i in range(60)])
    env.flush_all()
    row = define(env, ORDER, "Name", "char", formula="customer_id.name + '!'")
    assert row.calculating and not rows[-1].custom_name
    run_jobs(env)
    env.invalidate_all()
    assert not row.calculating and set(rows.mapped("custom_name")) == {"Ada!"}
    row.formula = "customer_id.name + '?'"
    row.formula = "customer_id.name + '.'"  # the first run stops: another began
    run_jobs(env)
    env.invalidate_all()
    assert not row.calculating and set(rows.mapped("custom_name")) == {"Ada."}


# ---------------------------------------------------------------- P26.3: rules
def test_required_default_and_read_only(env):
    define(env, ORDER, "Channel", "selection", selection="web: Web\nshop: Shop",
           required=True)  # fmt: skip
    define(env, ORDER, "Boxes", "integer", default_value="3", readonly=True)
    define(env, ORDER, "Since", "date", default_value="today")
    demo = env["auth.user"].search([("login", "=", "demo")])
    who = customer(env)
    orders = env[ORDER].with_user(demo)
    with pytest.raises(ValidationError, match="Channel"):
        orders.create({"customer_id": who.id})
    record = orders.create({"customer_id": who.id, "custom_channel": "web"})
    assert record.custom_boxes == 3 and record.custom_since
    with pytest.raises(ValidationError, match="Channel"):
        record.custom_channel = False
    assert env[ORDER].create({"customer_id": who.id})  # the server for itself: not lost
    shown = orders.fields_get(["custom_channel", "custom_boxes"])
    assert shown["custom_channel"]["required"] and shown["custom_boxes"]["readonly"]
    assert orders.default_get(["custom_boxes"]) == {"custom_boxes": 3}
    with pytest.raises(ValidationError, match="no default value"):
        define(env, ORDER, "Wrong", "integer", default_value="many")


def test_a_default_of_ones_own(env):
    """What a person chose as default in the form wins over the default of the field."""
    define(env, ORDER, "Boxes", "integer", default_value="3")
    define(env, ORDER, "Twice", "integer", formula="custom_boxes * 2")
    demo = env["auth.user"].search([("login", "=", "demo")])
    env["sys.field_default"].create(
        {"model": ORDER, "field_name": "custom_boxes", "value": 5, "user_id": demo.id}
    )
    who = customer(env).id
    assert env[ORDER].with_user(demo).create({"customer_id": who}).custom_boxes == 5
    assert env[ORDER].create({"customer_id": who}).custom_boxes == 3
    with pytest.raises(ValidationError, match="set by the server"):
        env["sys.field_default"].create({"model": ORDER, "field_name": "custom_twice", "value": 5})


def test_unique_values(env):
    first, second = order(env), order(env)
    row = define(env, ORDER, "Ticket", unique=True)
    first.custom_ticket = "A-1"
    env.flush_all()
    with pytest.raises(ValidationError, match="Ticket: another record"), env.cr.savepoint():
        second.custom_ticket = "A-1"
        env.flush_all()
    env.invalidate_all(flush=False)
    copy = first.copy()  # a copy leaves it empty
    env.flush_all()
    assert not copy.custom_ticket
    row.unique = False
    second.custom_ticket = "A-1"
    env.flush_all()
    with pytest.raises(ValidationError, match="more than one record has A-1"):
        row.unique = True


def test_fields_for_some_groups(env):
    group = env["auth.group"].create({"name": "Buyers"})  # made here: no external id
    define(env, ORDER, "Cost", "monetary", group_ids=[group.id])
    demo = env["auth.user"].search([("login", "=", "demo")])
    record = order(env, custom_cost=12)
    env.flush_all()
    theirs = record.with_user(demo)
    assert "custom_cost" not in theirs.fields_get()
    for forbidden in (lambda: theirs.read(["custom_cost"]), lambda: theirs.read(["custom"]),
                      lambda: theirs.write({"custom_cost": 1}),
                      lambda: theirs.search([("custom_cost", ">", 1)])):  # fmt: skip
        with pytest.raises(AccessError):
            forbidden()
    theirs.write({"note": "Seen"})
    group.user_ids = [("link", demo.id, 0)]
    env.invalidate_all()
    assert theirs.read(["custom_cost"]) == [{"id": record.id, "custom_cost": 12}]


def test_merging_and_erasing_know_custom_links(env):
    from modora.addons.base.models.sys_merge import merge_records
    from modora.addons.base.models.sys_privacy import erase_personal_data, personal_data

    define(env, ORDER, "Courier", "many2one", relation=CONTACT)
    define(env, ORDER, "Helpers", "many2many", relation=CONTACT)
    define(env, CONTACT, "Contract", "binary")
    define(env, CONTACT, "Nickname")
    kept, gone = customer(env), customer(env, custom_nickname="Countess")
    record = order(env, custom_courier=gone.id, custom_helpers=[gone.id, kept.id])
    merge_records(kept, gone)
    env.invalidate_all()
    assert record.custom_courier == kept and record.custom_helpers == kept
    assert kept.custom_nickname == "Countess"
    assert personal_data(kept)["values"]["custom_nickname"] == "Countess"
    kept.custom_contract = base64.b64encode(b"secret").decode()
    erase_personal_data(kept)
    env.flush_all()
    env.invalidate_all()
    assert not kept.custom_contract and not kept.custom_nickname


def test_what_needs_a_field_of_a_module_that_changed(env, registry):
    """After an upgrade a formula may read a field that is gone: it keeps its values."""
    row = define(env, ORDER, "Pieces", "number", formula="sum(line_ids.quantity)")
    record = order(env, (2, 1))
    env.flush_all()
    env.cr.execute(sa.text("UPDATE sys_custom_field SET formula = 'gone * 2' WHERE id = :id"),
                   {"id": row.id})  # fmt: skip
    env.invalidate_all()
    cf.reload(registry, env.cr)
    assert "gone" in row.problem
    assert record.custom_pieces == 2
    shown = record.fields_get(["custom_pieces"])["custom_pieces"]
    assert shown["readonly"] and shown["store"]


def test_help_while_a_formula_is_written(env):
    define(env, LINE, "Weight", "number")
    helped = env["sys.custom_field"].formula_help
    order(env, (2, 3))
    source = "sum(line.wei for line in line_ids)"
    found = helped(ORDER, source, 12)
    assert found["start"] == 9 and [i["insert"] for i in found["items"]] == ["custom_weight"]
    names = [i["insert"] for i in helped(ORDER, "customer_id.cou", 15)["items"]]
    assert names[0] == "country_id"
    assert "sum(" in [i["insert"] for i in helped(ORDER, "su", 2)["items"]]
    done = helped(ORDER, "sum(line_ids.quantity) * 2", None, {"field_type": "number"})
    assert done["preview"]["value"] == 4 and done["problem"] is None
    wrong = helped(ORDER, "note", None, {"field_type": "number"})
    assert "cannot hold" in wrong["problem"]
    links = env["sys.custom_field"].fields_for(CONTACT, "inverse", ORDER)
    assert ["customer_id", "Customer"] in links
    demo = env["auth.user"].search([("login", "=", "demo")])
    with pytest.raises(AccessError):
        env["sys.custom_field"].with_user(demo).formula_help(ORDER, "note", None)
    with pytest.raises(AccessError):
        env["sys.custom_field"].with_user(demo).formula_guide(ORDER)


def test_help_while_a_default_is_written(env):
    def helped(source, kind, cursor=None, **options):
        return env["sys.custom_field"].formula_help(
            ORDER, source, cursor, {"default": True, "field_type": kind, **options}
        )

    def offered(*args, **options):
        return [item["insert"] for item in helped(*args, **options)["items"]]

    # what reads no record, and no field of it
    names = offered("", "date", 0)
    assert names[:2] == ["today", "now"] and "add_months(" in names
    assert not {"note", "sum(", "count("} & set(names)
    assert offered("today + da", "date", 10) == ["date(", "day(", "today", "weekday("]
    # a text is what it says until it begins with =
    assert offered("to", "char", 2) == []
    found = helped("= to", "char", 4)
    assert found["start"] == 2 and found["items"][0]["insert"] == "today"
    options = {"selection": "high: Very high\nlow: Low"}
    assert offered("", "selection", 0, **options) == ["high", "low"]
    assert offered("very", "selection", 4, **options) == ["high"]
    assert offered("", "boolean", 0)[:3] == ["yes", "no", "today"]
    assert offered("", "image", 0) == []
    # what new records get, or what is wrong
    today = fields.Date.today(env)
    shown = helped("today + 30", "date")["preview"]
    assert (shown["value"], shown["kind"]) == (today + timedelta(days=30), "date")
    assert helped("now()", "datetime")["preview"]["kind"] == "datetime"
    high = "= 'high' if 1 < 2 else 'low'"
    assert helped(high, "selection", **options)["preview"]["value"] == "Very high"
    plain = helped("20", "number")
    assert plain["preview"] is None and plain["problem"] is None
    assert "“note”" in helped("note", "number")["problem"]


def test_the_guide_tells_all_that_works(env):
    from modora.orm import formulas

    define(env, ORDER, "Fragile", "boolean")
    guide = env["sys.custom_field"].formula_guide
    *sections, last = guide(ORDER)["sections"]
    codes = {row["code"] for section in sections for row in section["rows"]}
    assert {usage for usage, _what in formulas.FUNCTIONS.values()} | {"today", "now"} <= codes
    listed = {row["code"]: row["text"] for row in last["rows"]}
    assert listed["custom_fragile"] == "Fragile (yes or no)"
    assert listed["line_ids"].endswith("(a list)") and "custom" not in listed
    assert [section["title"] for section in guide(ORDER, {"path": True})["sections"]] == ["Fields"]
    # each line for a default value is one
    given = guide(ORDER, {"default": True, "field_type": "date"})
    for section in given["sections"]:
        for row in section["rows"]:
            formulas.compile_formula(row["code"], ORDER, lambda _model: {}, alone=True)
    assert "=" not in given["note"]
    assert "= 'Y'" in guide(ORDER, {"default": True, "field_type": "char"})["note"]
    # a function that is added gets its place in the help
    placed = [name for _title, names in formulas.SECTIONS for name in names]
    assert sorted(placed) == sorted(formulas.FUNCTIONS) == sorted(formulas._FUNCTIONS)
    assert set(formulas.ALONE) <= set(placed)


NOT_CUSTOM = {
    "agenda.": "what an account or a series is kept with",
    "ai.": "settings and history of the assistant",
    "discuss.": "messages",
    "mail.": "messages and their settings",
    "locale.": "reference data",
    "studio.": "what the studio keeps",
    "org.schedule": "working hours",
    "crm.capture": "forms on websites and what they sent",
    "crm.score": "rules, not records",
    "crm.assignment_rule": "rules, not records",
    "crm.forecast_snapshot": "written by a job",
    "crm.deal.stage_change": "written by the server",
    "shop.delivery": "of the tests",
}


def test_every_model_people_fill_in_takes_custom_fields(registry):
    without = [
        name for name, cls in registry.models.items()
        if not cls._abstract and not cls._transient and not cls._virtual
        and not cls._custom_fields and not name.startswith(("sys.", "auth."))
        and not name.startswith(tuple(NOT_CUSTOM))
    ]  # fmt: skip
    assert without == []


@pytest.mark.slow
def test_100000_records_by_jobs(env):
    """The *Done when* of P26.2: 100,000 records in batches by a job."""
    table = env["contact.tag"]._sa_table
    count = 100_000
    for start in range(0, count, 10_000):
        env.cr.execute(sa.insert(table), [{"name": f"T{i}"} for i in range(start, start + 10_000)])
    row = define(env, "contact.tag", "Size", "integer", formula="len(name) * 2")
    assert row.calculating
    assert run_jobs(env) >= 20
    env.invalidate_all()
    assert not row.calculating
    assert (
        env["contact.tag"].search_count([("custom_size", ">=", 4), ("name", "=like", "T%")])
        == count
    )


def test_people_read_the_fields_not_the_column(env):
    """Lists, forms and searches of someone who is not the superuser, in one query a page."""
    define(env, ORDER, "Tier", "char")
    define(env, ORDER, "Loud", "char", formula="upper(custom_tier)")
    who = customer(env).id
    orders = env[ORDER].create([{"customer_id": who, "custom_tier": f"t{i}"} for i in range(5)])
    demo = env["auth.user"].search([("login", "=", "demo")])
    env.flush_all()
    seen = env[ORDER].with_user(demo)
    env.invalidate_all()
    seen.search_count([])  # reads the access rules
    spec = {"date": None, "custom_tier": None, "custom_loud": None}
    with assert_query_count(env, 1):
        page = seen.search_read_spec(spec, [("id", "in", orders.ids)], order="custom_tier desc")
    assert [row["custom_loud"] for row in page["records"]] == ["T4", "T3", "T2", "T1", "T0"]
    rows = seen.search_read([("custom_tier", "=", "t1")], ["custom_tier", "custom_loud"])
    assert [(row["custom_tier"], row["custom_loud"]) for row in rows] == [("t1", "T1")]
    assert seen.browse(orders.ids[0]).read_spec(spec)[0]["custom_tier"] == "t0"
    for refused in (
        lambda: seen.search_read_spec({"custom": None}),
        lambda: seen.search_read([], ["custom"]),
        lambda: seen.browse(orders.ids).read(["custom"]),
        lambda: seen.search([("custom", "!=", False)]),
    ):
        with pytest.raises(AccessError):
            refused()
