# SPDX-License-Identifier: Apache-2.0
"""PLAN P11.13: merging contacts referenced from orders and messages leaves no dangling
reference, in a constant number of queries per referencing table."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
import sqlalchemy as sa

from modora.addons.base.models.sys_merge import merge_records
from modora.orm import Environment, Registry


@pytest.fixture(scope="module")
def registry(install_modules) -> Iterator[Registry]:
    with install_modules("shop", with_demo=True) as registry:
        yield registry


@pytest.fixture
def env(registry):
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {}, su=True)
    finally:
        cr.close()


def _references(env, ids):
    """Rows of any table that still point at contacts ``ids``."""
    found = []
    registry = env.registry
    for field in registry.fields_referencing["contact.contact"]:
        if field.type == "many2one" and field.column:
            table = env[field.model_name]._sa_table
            count = env.cr.execute(
                sa.select(sa.func.count()).where(table.c[field.name].in_(ids))
            ).scalar()
        elif field.type == "many2many":
            table = registry.relation_tables[field.relation]
            count = env.cr.execute(
                sa.select(sa.func.count()).where(table.c[field.column2].in_(ids))
            ).scalar()
        else:
            continue
        if count:
            found.append((field.model_name, field.name, count))
    for name, cls in registry.models.items():
        if name in ("sys.audit", "sys.event", "sys.job") or cls._abstract:
            continue
        if "res_model" in cls._fields and "res_id" in cls._fields and cls._fields["res_id"].column:
            table = env[name]._sa_table
            count = env.cr.execute(
                sa.select(sa.func.count()).where(
                    table.c.res_model == "contact.contact", table.c.res_id.in_(ids)
                )
            ).scalar()
            if count:
                found.append((name, "res_id", count))
    return found


def _pair(env, orders: int):
    contacts = env["contact.contact"]
    keep = contacts.create({"name": "Ada Lovelace", "email": "ada@example.com"})
    dup = contacts.create({"name": "Ada  Lovelace", "email": " ADA@example.com ",
                           "phone": "+44 20 7946 0000", "city": "London"})  # fmt: skip
    env["shop.order"].create([{"customer_id": (keep, dup)[i % 2].id} for i in range(orders)])
    order = env["shop.order"].search([("customer_id", "=", dup.id)], limit=1)
    order.message_post(body="To both", message_type="note", recipient_ids=[keep.id, dup.id])
    order.message_post(body=f"To {dup.id}", message_type="note", recipient_ids=[dup.id])
    order.message_subscribe([keep.id, dup.id])  # both follow: one stays
    env["sys.attachment"].create({"name": "card.txt", "res_model": "contact.contact",
                                  "res_id": dup.id, "content": b"card"})  # fmt: skip
    env.flush_all()
    return keep, dup


def test_merge_leaves_no_dangling_reference(env):
    keep, dup = _pair(env, 6)
    assert dup.id in keep.find_duplicates()[keep.id]
    assert set(keep.find_duplicates()[keep.id][dup.id]) >= {"email", "name"}
    assert _references(env, [dup.id])
    dup_id = dup.id
    merge_records(keep, dup)
    assert not _references(env, [dup_id])
    assert not env["contact.contact"].browse(dup_id).exists()
    assert env["shop.order"].search_count([("customer_id", "=", keep.id)]) == 6
    assert (keep.phone, keep.city) == ("+442079460000", "London")  # empty fields filled (E.164)
    assert keep.email == "ada@example.com"  # set ones kept
    messages = env["mail.message"].search([("recipient_ids", "in", keep.id)])
    assert len(messages) == 2 and all(m.recipient_ids == keep for m in messages)
    assert env["mail.follower"].search_count([("contact_id", "=", keep.id)]) == 1
    attachment = env["sys.attachment"].search([("name", "=", "card.txt")], limit=1)
    assert (attachment.res_model, attachment.res_id) == ("contact.contact", keep.id)
    audit = env["sys.audit"].search([("event", "=", "merge")], order="id desc", limit=1)
    assert audit.res_id == keep.id and audit.values["sources"] == [dup_id]


def test_merge_queries_do_not_grow_with_references(env):
    counts = []
    for orders in (2, 200):
        keep, dup = _pair(env, orders)
        start = env.cr.query_count
        merge_records(keep, dup)
        counts.append(env.cr.query_count - start)
    assert counts[0] == counts[1]
