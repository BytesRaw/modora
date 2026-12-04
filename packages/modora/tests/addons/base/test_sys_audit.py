# SPDX-License-Identifier: Apache-2.0
"""P11.7: the audit log (``sys.audit``)."""

from __future__ import annotations

from datetime import timedelta

import pytest

from modora.exceptions import AccessError
from modora.modules.loader import LOADING
from modora.orm import fields
from modora.tests import assert_query_count


def _events(env, event, **domain):
    terms = [("event", "=", event), *((k, "=", v) for k, v in domain.items())]
    return env["sys.audit"].search(terms, order="id")


def test_group_and_password_changes(env):
    admin = env.ref("base.user_admin")
    as_admin = env["auth.user"].with_user(admin)
    group = env["auth.group"].create({"name": "Auditors"})
    user = as_admin.create({"name": "Ada", "login": "ada", "password": "first-secret"})
    assert _events(env, "password", res_id=user.id).description == "Set the password of ada"
    user.write({"group_ids": [("link", group.id)]})
    change = _events(env, "group", model="auth.user", res_id=user.id)
    assert change.values == {"added": ["Auditors"]}
    assert change.user_id == admin and change.login == "admin"
    group.write({"user_ids": [("unlink", user.id)]})
    change = _events(env, "group", model="auth.group", res_id=group.id)[-1]
    assert change.values == {"removed": ["Ada"]}
    group.write({"comment": "no access change"})  # not recorded
    assert len(_events(env, "group", model="auth.group", res_id=group.id)) == 2  # created, changed


def test_access_and_setting_changes(env):
    rule = env["sys.access"].create(
        {"name": "Audit test", "model": "org.company", "operations": "r"}
    )
    rule.write({"operations": "ru"})
    created, changed = _events(env, "access", model="sys.access", res_id=rule.id)
    assert created.description == "Created access rule 'Audit test'"
    assert changed.values == {"operations": {"old": "r", "new": "ru"}}
    config = env["sys.config"]
    config.set_param("audit.test", "1")
    config.set_param("audit.test", "1")  # unchanged: nothing recorded
    config.set_param("audit.test", "2")
    config.set_param("mail.secret_thing", "hunter2")
    config.set_param("audit.test", None)
    events = _events(env, "setting")
    assert [e.values for e in events if e.values["key"] == "audit.test"] == [
        {"key": "audit.test", "old": None, "new": "1"},
        {"key": "audit.test", "old": "1", "new": "2"},
        {"key": "audit.test", "old": "2"},
    ]
    secret = next(e for e in events if e.values["key"] == "mail.secret_thing")
    assert secret.values["new"] == "***"
    key = env["sys.api_key"]._generate(env.ref("base.user_demo").id, "CI", scope="read")
    assert key and _events(env, "access", model="auth.user")[-1].description == (
        "Created API key 'CI' (read)"
    )


def test_deletions_and_exports(env):
    companies = env["org.company"].create([{"name": f"Gone {i}"} for i in range(30)])
    env.flush_all()
    env.invalidate_all()
    with assert_query_count(env, 3):  # names, users' logins, one insert
        env["sys.audit"]._log_deletion(companies)
    companies.unlink()
    deleted = _events(env, "delete", model="org.company")
    assert len(deleted) == 60  # 30 logged by hand above, 30 by unlink
    assert deleted[-1].description == "Deleted Company 'Gone 29'"
    rows = env["auth.user"].search([("login", "=", "demo")]).export_data(["login", "name"])
    assert rows == [["demo", "Demo User"]]
    export = _events(env, "export")[-1]
    assert export.model == "auth.user" and export.values["fields"] == ["login", "name"]
    assert export.values["count"] == 1


def test_module_loading_is_not_audited(env):
    loading = env["sys.config"].with_context({LOADING: True})
    loading.set_param("audit.loading", "x")
    assert not _events(env, "setting").filtered(lambda e: e.values["key"] == "audit.loading")


def test_retention(env):
    audit = env["sys.audit"]
    audit._log("setting", "old event")
    audit._log("setting", "new event")
    old, new = audit.search([("description", "in", ["old event", "new event"])], order="id")
    old.sudo().write({"date": fields.Datetime.now() - timedelta(days=400)})
    env["sys.config"].set_param("audit.retention_days", "30")
    env.flush_all()
    assert audit._gc() >= 1
    env.invalidate_all()
    assert not old.exists() and new.exists()


def test_only_administrators_read_it(env):
    demo = env.ref("base.user_demo")
    env["sys.audit"]._log("setting", "visible to administrators")
    assert env["sys.audit"].with_user(env.ref("base.user_admin")).search_count([]) >= 1
    with pytest.raises(AccessError):
        env["sys.audit"].with_user(demo).search([])
