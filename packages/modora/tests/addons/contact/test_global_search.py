# SPDX-License-Identifier: Apache-2.0
"""P13.8: the search over everything finds contacts by their search fields, as the user may."""

import pytest

from modora.orm import Environment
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


@pytest.fixture
def people(env):
    return env["contact.contact"].create(
        [
            {"name": "Zora Quist", "email": "zora@quistware.example"},
            {"name": "Anna Zorander", "ref": "K-7781"},
            {"name": "Other", "email": "mail@zoranet.example"},
            {"name": "Zora Hidden", "active": False},
        ]
    )


def test_records_are_found_by_their_fields(env, people):
    search = env["sys.search"].with_user(env.ref("base.user_demo"))
    (group,) = search.find("zora")["records"]
    assert (group["model"], group["name"], group["path"]) == (
        "contact.contact", "Contacts", "contacts",
    )  # fmt: skip
    # those that start with the word first; the value that matched when the name does not show it
    assert group["records"] == [
        {"id": people[0].id, "name": "Zora Quist", "detail": None},
        {"id": people[1].id, "name": "Anna Zorander", "detail": None},
        {"id": people[2].id, "name": "Other", "detail": "mail@zoranet.example"},
    ]
    (group,) = search.find("istware.ex")["records"]
    assert group["records"] == [
        {"id": people[0].id, "name": "Zora Quist", "detail": "zora@quistware.example"}
    ]
    assert [row["name"] for row in search.find("7781")["records"][0]["records"]] == [
        "Anna Zorander"
    ]
    assert len(search.find("zora", limit=1)["records"][0]["records"]) == 1
    for nothing in ("", "  ", "zo", "zora nobody"):
        assert search.find(nothing)["records"] == []
    with pytest.raises(ValueError, match="needs a text"):
        search.find(None)


def test_actions_are_found_by_name(env):
    search = env["sys.search"]
    found = search.find("contact tag")["actions"]
    assert [(row["name"], row["path"]) for row in found] == [("Contact tags", "contact-tags")]
    nobody = env["auth.user"].create({"name": "Nobody", "login": "nobody"})
    result = search.with_user(nobody).find("contact")
    assert result == {"actions": [], "records": []}  # no right to read contacts


def test_record_rules_apply(env, people):
    rules = env["sys.access"].search([("model", "=", "contact.contact")])
    rules.write({"domain": "[('name', 'not ilike', 'quist')]"})
    search = env["sys.search"].with_user(env.ref("base.user_demo"))
    assert search.find("quistware")["records"] == []
    assert [row["name"] for row in search.names(refs(people))] == [
        "Anna Zorander", "Other", "Zora Hidden",
    ]  # fmt: skip


def refs(records):
    return [{"model": records._name, "id": id_} for id_ in records.ids]


def test_names_of_recent_records(env, people):
    search = env["sys.search"]
    gone = env["contact.contact"].create({"name": "Gone"})
    wanted = [*refs(gone), *refs(people[1]), {"model": "no.model", "id": 1}, *refs(people[0])]
    wanted += [{"model": "contact.contact", "id": "1"}, "nonsense", *refs(people[1])]
    gone.unlink()
    assert search.names(wanted) == [
        {"model": "contact.contact", "id": people[1].id, "name": "Anna Zorander"},
        {"model": "contact.contact", "id": people[0].id, "name": "Zora Quist"},
    ]


def test_a_search_is_few_queries(env, people):
    env.flush_all()
    search = env["sys.search"]
    search.find("zora")
    env.invalidate_all()
    with assert_query_count(env, 3):
        search.find("zora")
