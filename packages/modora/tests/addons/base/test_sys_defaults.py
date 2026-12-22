# SPDX-License-Identifier: Apache-2.0
"""P11.9: saved searches (``sys.saved_search``) and default values (``sys.field_default``)."""

from __future__ import annotations

import pytest

from modora.exceptions import AccessError, ValidationError
from modora.tests import assert_query_count


def _users(env):
    return env.ref("base.user_admin"), env.ref("base.user_demo")


def test_user_and_company_defaults_apply_to_the_right_users(env):
    admin, demo = _users(env)
    defaults = env["sys.field_default"]
    groups = env["auth.group"]
    defaults.with_user(admin).set_default("auth.group", "category", "Admin's")
    defaults.with_user(admin).set_default("auth.group", "comment", "Everyone", scope="all")
    defaults.with_user(admin).set_default("auth.group", "comment", "This company", scope="company")
    assert groups.with_user(admin).default_get(["category", "comment"]) == {
        "category": "Admin's", "comment": "This company",
    }  # fmt: skip
    assert groups.with_user(demo).default_get(["category", "comment"]) == {
        "comment": "This company"
    }
    other = env["org.company"].create({"name": "Other Co"})
    demo.write({"company_ids": [("link", other.id)]})
    in_other = groups.with_user(demo).with_context(allowed_company_ids=[other.id])
    assert in_other.default_get(["comment"]) == {"comment": "Everyone"}
    # the context's defaults win, and created records take the defaults
    assert groups.with_context(default_comment="ctx").default_get(["comment"]) == {"comment": "ctx"}
    created = groups.with_user(admin).create({"name": "With defaults"})
    assert (created.category, created.comment) == ("Admin's", "This company")
    # clearing a default
    defaults.with_user(admin).clear_default("auth.group", "category")
    assert "category" not in groups.with_user(admin).default_get(["category"])


def test_defaults_are_checked(env):
    admin, demo = _users(env)
    defaults = env["sys.field_default"].with_user(demo)
    with pytest.raises(AccessError):
        defaults.set_default("org.company", "name", "Shared", scope="all")
    with pytest.raises(AccessError):  # demo may not create users
        defaults.set_default("auth.user", "name", "Someone")
    with pytest.raises(ValidationError):
        defaults.with_user(admin).set_default("auth.user", "group_ids", [1])  # not scalar
    with pytest.raises(ValidationError):
        env["sys.field_default"].create(
            {"model": "auth.group", "field_name": "full_name", "value": "x"}
        )  # computed
    # many2one defaults are ids; one to a deleted record is dropped
    company = env["org.company"].create({"name": "Short-lived"})
    env["sys.field_default"].with_user(admin).set_default(
        "auth.user", "company_id", {"id": company.id, "display_name": "Short-lived"}
    )
    assert env["auth.user"].with_user(admin).default_get(["company_id"]) == {
        "company_id": company.id
    }
    company.unlink()
    assert env["auth.user"].with_user(admin).default_get(["company_id"])["company_id"] != (
        company.id
    )


def test_defaults_cost_no_query_per_create(env):
    admin, _demo = _users(env)
    env["sys.field_default"].with_user(admin).set_default("auth.group", "category", "Batch")
    groups = env["auth.group"].with_user(admin)
    groups.create({"name": "warm-up"})  # reads the defaults of this transaction once
    env.flush_all()
    with assert_query_count(env, 1, exact=False):
        groups.default_get(["category", "comment"])
    with assert_query_count(env, 0):
        assert groups.default_get(["category"]) == {"category": "Batch"}


def test_saved_searches_per_user(env):
    admin, demo = _users(env)
    action = env.ref("base.action_users")
    searches = env["sys.saved_search"]
    mine = searches.with_user(admin).create({
        "name": "Admins", "model": "auth.user", "action_id": action.id,
        "domain": [["login", "=", "admin"]], "is_default": True,
    })  # fmt: skip
    shared = searches.with_user(admin).create({
        "name": "Everyone active", "model": "auth.user", "action_id": action.id,
        "domain": [["active", "=", True]], "group_by": ["company_id"], "user_id": False,
        "is_default": True,
    })  # fmt: skip
    second = searches.with_user(admin).create({
        "name": "Admins again", "model": "auth.user", "action_id": action.id,
        "domain": [], "is_default": True,
    })  # fmt: skip
    assert not mine.is_default and second.is_default  # one default per user and action
    assert shared.is_default  # the shared default is apart
    rows = searches.with_user(admin).get_saved("auth.user", action.id)
    assert [(r["name"], r["shared"], r["is_default"]) for r in rows] == [
        ("Admins", False, False), ("Admins again", False, True),
        ("Everyone active", True, False),
    ]  # fmt: skip
    # the demo user sees the shared search only, as their default
    rows = searches.with_user(demo).get_saved("auth.user", action.id)
    assert [(r["name"], r["is_default"]) for r in rows] == [("Everyone active", True)]
    assert rows[0]["group_by"] == ["company_id"]
    with pytest.raises(AccessError):
        mine.with_user(demo).write({"name": "Mine now"})
    with pytest.raises(AccessError):  # only administrators share
        searches.with_user(demo).create(
            {"name": "Shared by demo", "model": "auth.user", "user_id": False}
        )
    own = searches.with_user(demo).create({"name": "Demo's", "model": "auth.user"})
    assert own.user_id == demo


def test_saved_export_lists(env):
    admin, demo = _users(env)
    lists = env["sys.saved_search"].with_user(admin)
    lists.create({"name": "Logins", "kind": "export", "model": "auth.user",
                  "field_names": ["name", "login"]})  # fmt: skip
    assert lists.get_saved("auth.user") == []  # searches only
    rows = lists.get_saved("auth.user", kind="export")
    assert [(r["name"], r["field_names"]) for r in rows] == [("Logins", ["name", "login"])]
    assert env["sys.saved_search"].with_user(demo).get_saved("auth.user", kind="export") == []


def test_user_settings(env):
    """P13.6: how a user arranged the client is theirs alone."""
    demo = env["sys.user_setting"].with_user(env.ref("base.user_demo"))
    mine = env["sys.user_setting"].with_user(env.ref("base.user_admin"))
    demo.set_mine("columns:shop.order", {"hide": ["date"]})
    demo.set_mine("columns:shop.order", {"hide": ["date", "state"]})  # replaced, not added
    demo.set_mine("folded:x", [1, 2])
    assert demo.get_mine() == {
        "columns:shop.order": {"hide": ["date", "state"]},
        "folded:x": [1, 2],
    }
    assert mine.get_mine() == {} and not mine.search([("user_id", "!=", mine.env.uid)])
    demo.set_mine("folded:x", None)
    assert list(demo.get_mine()) == ["columns:shop.order"]
    with pytest.raises(ValidationError, match="too large"):
        demo.set_mine("big", "x" * 30_000)
    with pytest.raises(ValidationError, match="1 to 200"):
        demo.set_mine("", 1)
