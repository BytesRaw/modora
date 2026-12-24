# SPDX-License-Identifier: Apache-2.0
"""P11.13: finding duplicate contacts in batch, and the merge assistant."""

from __future__ import annotations

import pytest

from modora.exceptions import UserError
from modora.orm import Environment
from modora.orm.duplicates import has_trigrams, normalize
from modora.tests import assert_query_count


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


def test_normalize():
    assert normalize("email", "  Ada@Example.COM ") == "ada@example.com"
    assert normalize("phone", "+44 (20) 7946-0000") == "+442079460000"
    assert normalize("name", "Acme, Inc.") == "acmeinc"
    assert normalize("email", "") is None and normalize("phone", False) is None


def test_find_duplicates_by_each_key(env):
    contacts = env["contact.contact"]
    a = contacts.create({"name": "Grace Hopper", "email": "grace@navy.example"})
    b = contacts.create({"name": "G. Hopper", "email": "GRACE@navy.example "})
    c = contacts.create({"name": "Rear Admiral", "phone": "+1 (202) 555-0100"})
    d = contacts.create({"name": "Office", "mobile": "+1 202 555 0100"})
    e = contacts.create({"name": "grace hopper"})
    archived = contacts.create({"name": "Old", "email": "grace@navy.example", "active": False})
    found = (a | c).find_duplicates()
    assert found[a.id][b.id] == ["email"]
    assert found[a.id][e.id] == ["name"]
    assert archived.id not in found[a.id]
    assert found[c.id] == {d.id: ["phone"]}  # a phone number matches a mobile number
    assert not env["contact.contact"].create({"name": "Unique Person"}).find_duplicates()


def test_find_duplicates_in_constant_queries(env):
    contacts = env["contact.contact"]
    small = contacts.create([{"name": f"S {i}", "email": f"s{i}@x.example",
                              "phone": f"+33 2 00 00 {i:04d}"} for i in range(5)])  # fmt: skip
    large = contacts.create([{"name": f"L {i}", "email": f"l{i}@x.example",
                              "phone": f"+33 1 00 00 {i:04d}"} for i in range(500)])  # fmt: skip
    for batch in (small, large):  # both batches find a duplicate (and check it is visible)
        batch[1].email = batch[0].email
    has_trigrams(contacts)  # set up once per transaction or process, not per call
    counts = []
    for records in (small, large):
        records.invalidate_recordset()
        with assert_query_count(env, 10, exact=False):
            start = env.cr.query_count
            records.find_duplicates()
            counts.append(env.cr.query_count - start)
    assert counts[0] == counts[1]


def test_similar_names_on_postgresql(env):
    contacts = env["contact.contact"]
    a = contacts.create({"name": "Harbor Logistics International"})
    b = contacts.create({"name": "Harbour Logistics International"})
    found = a.find_duplicates()
    if env.cr.dialect == "postgresql":
        assert has_trigrams(a)  # also when the extension is in a schema of its own
        assert found[a.id] == {b.id: ["name"]}
    else:  # the normalised key only matches the same letters
        assert not found


def test_merge_assistant(env):
    contacts = env["contact.contact"]
    company = contacts.create({"name": "Ledger Ltd", "is_company": True})
    keep = contacts.create({"name": "Ada Byron", "email": "ada@ledger.example",
                            "tag_ids": [env.ref("contact.tag_vip").id]})  # fmt: skip
    dup = contacts.create({"name": "Ada B.", "email": "ADA@ledger.example", "parent_id": company.id,
                           "tag_ids": [env.ref("contact.tag_supplier").id]})  # fmt: skip
    child = contacts.create({"name": "Assistant", "parent_id": dup.id})
    action = keep.action_merge_duplicates()
    assert action["res_model"] == "contact.merge" and action["target"] == "new"
    merge = env["contact.merge"].with_context(**action["context"])
    values = merge.default_get(["contact_ids", "target_id", "reasons"])
    wizard = merge.create(values)
    assert wizard.contact_ids == keep | dup and wizard.target_id == keep
    assert "same email" in wizard.reasons
    result = wizard.action_merge()
    assert result["res_id"] == keep.id and result["target"] == "main" and not dup.exists()
    assert keep.parent_id == company  # empty field taken from the duplicate
    assert keep.tag_ids == env.ref("contact.tag_vip") | env.ref("contact.tag_supplier")
    assert child.parent_id == keep
    wizard = env["contact.merge"].create({"contact_ids": [keep.id], "target_id": keep.id})
    with pytest.raises(UserError):
        wizard.action_merge()
