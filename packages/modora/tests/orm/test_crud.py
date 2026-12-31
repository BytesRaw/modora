# SPDX-License-Identifier: Apache-2.0
# pyright: reportAttributeAccessIssue=false
# (models are composed at runtime; extension methods and super() calls are dynamic)
"""P2.6: create / browse / read / write / unlink / copy / default_get / new / Command."""

from datetime import timedelta

import pytest

from modora import Command, fields
from modora.db import errors
from modora.exceptions import MissingError, ValidationError
from modora.orm import NewId
from modora.tests import assert_query_count


def test_create_batch_is_one_insert(env, data):
    alice = data["alice"]
    vals = [{"name": f"B{i}", "customer_id": alice.id} for i in range(50)]
    with assert_query_count(env, 1):
        orders = env["shop.order"].create(vals)
    assert len(orders) == 50
    assert orders.mapped("name") == [f"B{i}" for i in range(50)]


def test_create_defaults_and_magic_fields(env, data):
    order = env["shop.order"].create({"customer_id": data["alice"].id})
    assert order.name == "New"
    assert order.state == "draft"
    assert abs(order.date - fields.Datetime.now()) < timedelta(minutes=1)
    assert order.create_uid == 1 and order.write_uid == 1
    assert order.create_date == order.write_date
    ctx = env["shop.order"].with_context(default_name="From context", default_priority=3)
    assert ctx.default_get(["name", "priority", "state", "note"]) == {
        "name": "From context",
        "priority": 3,
        "state": "draft",
    }


def test_create_required(env):
    with pytest.raises(ValidationError, match="required"):
        env["shop.order"].create({"name": "No customer"})
    with pytest.raises(ValidationError, match="required"):
        env["contact.contact"].create({"name": False})


def test_write_and_read(env, data):
    order = data["orders"][0]
    order.write({"note": "urgent", "priority": 2})
    assert order.note == "urgent"
    row = order.read(["name", "customer_id", "note", "line_ids", "amount_total"])[0]
    assert row["note"] == "urgent"
    assert row["customer_id"] == order.customer_id.id
    assert row["line_ids"] == order.line_ids.ids
    assert row["amount_total"] == order.amount_total
    env.invalidate_all()
    assert env["shop.order"].browse(order.id).note == "urgent"
    with pytest.raises(ValidationError, match="required"):
        order.write({"customer_id": False})


def test_browse_missing_record(env):
    ghost = env["contact.contact"].browse(987_654)
    with pytest.raises(MissingError):
        ghost.name  # noqa: B018


def test_one2many_commands(env, data):
    order = env["shop.order"].create({"customer_id": data["alice"].id})
    line_model = env["shop.order.line"]
    order.write(
        {
            "line_ids": [
                Command.create({"product": "A", "price": 1}),
                Command.create({"product": "B", "price": 2}),
            ]
        }
    )
    a, b = order.line_ids
    assert (a.product, b.product) == ("A", "B")
    order.write({"line_ids": [Command.update(a.id, {"price": 10})]})
    assert a.price == 10
    order.write({"line_ids": [Command.delete(b.id)]})
    assert order.line_ids == a and not b.exists()
    c = line_model.create({"order_id": data["orders"][0].id, "product": "C"})
    order.write({"line_ids": [Command.link(c.id)]})
    assert c.order_id == order and c in order.line_ids
    order.write({"line_ids": [Command.unlink(c.id)]})  # required inverse: the line is deleted
    assert not c.exists()
    order.write({"line_ids": [Command.set([a.id])]})
    assert order.line_ids == a
    order.write({"line_ids": [Command.clear()]})
    assert not order.line_ids and not a.exists()
    order.write({"line_ids": [["create", 0, {"product": "JSON", "price": 1}]]})  # JSON form
    assert order.line_ids.product == "JSON"


def test_one2many_unlink_keeps_optional_children(env, data):
    parent = env["contact.contact"].create(
        {"name": "Parent", "child_ids": [Command.create({"name": "Kid"})]}
    )
    kid = parent.child_ids
    parent.write({"child_ids": [Command.unlink(kid.id)]})
    assert kid.exists() and not kid.parent_id
    assert not parent.child_ids


def test_many2many_commands(env, data):
    vip, new = data["vip"], data["new"]
    contact = env["contact.contact"].create({"name": "Dan"})
    contact.write({"tag_ids": [Command.link(vip.id)]})
    assert contact.tag_ids == vip
    assert contact in vip.contact_ids  # the other side of the same relation table
    contact.write({"tag_ids": [Command.create({"name": "Fresh"})]})
    assert contact.tag_ids.mapped("name") == ["Fresh", "VIP"]  # ordered by the tag model order
    contact.write({"tag_ids": [Command.unlink(vip.id)]})
    assert vip.exists() and vip not in contact.tag_ids
    contact.write({"tag_ids": [Command.set([vip.id, new.id])]})
    assert contact.tag_ids == new | vip
    contact.write({"tag_ids": [vip.id]})  # a list of ids means "set"
    assert contact.tag_ids == vip
    contact.write({"tag_ids": [Command.clear()]})
    assert not contact.tag_ids
    contact.tag_ids = new  # assigning a recordset
    env.invalidate_all()
    assert env["contact.contact"].browse(contact.id).tag_ids == new
    fresh = env["contact.tag"].search([("name", "=", "Fresh")])
    contact.write({"tag_ids": [Command.link(fresh.id)]})
    contact.write({"tag_ids": [Command.delete(fresh.id)]})
    assert not fresh.exists()


def test_inverse_one2many_cache_follows_many2one(env, data):
    o1, o2 = data["orders"][:2]
    line = o1.line_ids[0]
    assert line in o1.line_ids
    line.order_id = o2
    assert line not in o1.line_ids
    assert line in o2.line_ids
    assert o1.amount_total == sum(o1.line_ids.mapped("subtotal"))
    assert o2.amount_total == sum(o2.line_ids.mapped("subtotal"))


def test_one2many_read_after_its_children_moved(env, data):
    """The parent's list was not in the cache when the child moved, nor is it written yet."""
    o1, o2 = data["orders"][:2]
    line = o1.line_ids[0]
    env.flush_all()
    env.invalidate_all()
    line.order_id = o2
    assert line not in o1.line_ids
    assert line in o2.line_ids


def test_unlink(env, data):
    order = data["orders"][0]
    lines = order.line_ids
    order.unlink()
    assert not order.exists()
    assert not lines.exists()  # ondelete cascade
    with pytest.raises(errors.ForeignKeyViolation), env.cr.savepoint():
        data["alice"].unlink()  # restricted by orders
    country = data["sa"]
    country.unlink()  # set null on contacts
    assert not data["alice"].country_id


def test_unlink_updates_parent_totals(env, data):
    order = data["orders"][2]
    before = order.amount_total
    line = order.line_ids[0]
    subtotal = line.subtotal
    line.unlink()
    assert order.amount_total == pytest.approx(before - subtotal)
    assert line not in order.line_ids


def test_copy(env, data):
    order = data["orders"][0]
    copy = order.copy({"name": "Copy"})
    assert copy != order
    assert copy.name == "Copy"
    assert copy.customer_id == order.customer_id
    assert not copy.line_ids  # One2many is not copied by default
    contact = data["bob"]
    twin = contact.copy()
    assert twin.tag_ids == contact.tag_ids  # Many2many is copied
    assert twin.name == contact.name


def test_new_records(env, data):
    draft = env["shop.order"].new({"customer_id": data["alice"].id, "name": "Draft"})
    assert isinstance(draft.id, NewId) and not draft.id
    assert draft.customer_id == data["alice"]
    assert draft.state is None  # new() does not apply defaults
    draft.line_ids = [Command.create({"product": "P", "quantity": 2, "price": 3})]
    assert draft.line_ids.product == "P"
    assert draft.line_ids.subtotal == 6
    assert draft.amount_total == 6
    draft.line_ids.quantity = 3
    assert draft.amount_total == 9
    assert not env["shop.order"].search([("name", "=", "Draft")])
    edited = env["shop.order"].new({"note": "edited"}, origin=data["orders"][0])
    assert edited.name == data["orders"][0].name  # read from the origin
    assert edited.note == "edited"
    with pytest.raises(ValueError, match="in-memory"):
        draft.write({"name": "x"})


# ---------------------------------------------------------------- different values at once
def test_write_each_writes_different_values_with_a_constant_number_of_queries(env, data):
    lines = env["shop.order.line"].create([
        {"order_id": data["orders"][0].id, "product": f"P{i}", "quantity": 1} for i in range(200)
    ])  # fmt: skip
    counts = []
    for some in (lines[:3], lines):
        env.flush_all()
        env.invalidate_all()
        before = env.cr.query_count
        some._write_each([{"price": i + 1.5, "product": f"Q{i}"} for i in range(len(some))])
        env.flush_all()
        counts.append(env.cr.query_count - before)
    assert counts[0] == counts[1], counts
    env.invalidate_all()
    assert lines.mapped("price") == [i + 1.5 for i in range(200)]
    assert lines[7].subtotal == 8.5 and lines[7].product == "Q7"
    assert data["orders"][0].amount_total == sum(data["orders"][0].line_ids.mapped("subtotal"))


def test_write_each_moves_records_and_links(env, data):
    first, second = data["orders"][:2]
    lines = first.line_ids
    assert len(second.line_ids) == 2
    lines._write_each([{"order_id": second.id}, {"order_id": first.id}])
    assert first.line_ids == lines[1] and len(second.line_ids) == 3
    data["orders"][:2]._write_each([{"tag_ids": [data["vip"].id]}, {"note": "Later"}])
    env.flush_all()
    env.invalidate_all()
    assert first.tag_ids == data["vip"] and second.note == "Later" and not second.tag_ids
    assert first.line_ids == lines[1] and second.line_count == 3
    with pytest.raises(ValidationError, match="Quantity cannot be negative"):
        lines._write_each([{"quantity": 1}, {"quantity": -1}])
        env.flush_all()


def test_write_each_leaves_the_rest_alone(env, data):
    orders = data["orders"][:2]
    with pytest.raises(ValueError, match="cannot be written record by record"):
        orders._write_each([{"line_ids": []}, {}])
    with pytest.raises(ValueError, match=r"zip|shorter|longer"):
        orders._write_each([{"note": "x"}])
    draft = env["shop.order"].new({"name": "Draft"})
    draft._write_each([{"note": "In memory"}])
    assert draft.note == "In memory"
