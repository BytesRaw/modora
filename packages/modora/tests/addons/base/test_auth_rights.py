# SPDX-License-Identifier: Apache-2.0
"""P18.9: what a user may do, and which access rule says so."""

from __future__ import annotations

import pytest

from modora.exceptions import AccessError
from modora.orm import Command, Environment


@pytest.fixture(scope="module")
def registry(install_modules):
    with install_modules("contact") as registry:
        yield registry


@pytest.fixture
def env(registry):
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {"lang": "en_US"}, su=True)
    finally:
        cr.close()


@pytest.fixture
def ann(env):
    team = env["auth.group"].create(
        {"name": "Sales", "implied_ids": [Command.link(env.ref("base.group_user").id)]}
    )
    return env["auth.user"].create(
        {"name": "Ann", "login": "ann", "group_ids": [Command.set([team.id])]}
    )


def rights(env, user, model, res_id=0):
    values = {"user_id": user.id, "model": model, "res_id": res_id}
    return env["auth.rights"].with_user(env.ref("base.user_admin")).create(values)


def test_through_which_group_and_rule(env, ann) -> None:
    found = rights(env, ann, "contact.contact")
    assert found.may_read.startswith("Yes")
    assert "(part of" in found.may_read and "Sales" in found.may_read
    denied = rights(env, ann, "sys.config")
    assert denied.may_write.startswith("No. Ann is in none of the groups that may: ")


def test_one_record_and_its_rules(env, ann) -> None:
    group = env.ref("base.group_user")
    env["sys.access"].create({"name": "Own searches", "model": "sys.saved_search",
                              "group_id": group.id, "operations": "r",
                              "domain": "[('user_id', '=', uid)]"})  # fmt: skip
    Search = env["sys.saved_search"]
    values = {"name": "S", "model": "contact.contact", "domain": []}
    mine = Search.create({**values, "user_id": ann.id})
    other = Search.create({**values, "user_id": env.ref("base.user_admin").id})
    general = rights(env, ann, "sys.saved_search")
    assert "Own searches" in general.may_read
    found = rights(env, ann, "sys.saved_search", mine.id)
    assert found.may_read.startswith("Yes") and "which this record is" in found.may_read
    assert found.record_name == "S"
    found = rights(env, ann, "sys.saved_search", other.id)
    assert found.may_read.startswith("No: none of these rules is for this record.")
    assert "which this record is not" in found.may_read
    assert rights(env, ann, "sys.saved_search", 10**6).record_name == "There is no such record."


def test_the_answer_is_what_the_server_does(env, ann) -> None:
    """For every model: *Yes* exactly when the server allows it."""
    for name, cls in env.registry.models.items():
        if cls._abstract:
            continue
        found = rights(env, ann, name)
        for operation in ("read", "create", "write", "unlink"):
            allowed = env[name].sudo(False).with_user(ann)._access_info(operation)[0]
            assert found[f"may_{operation}"].startswith("Yes" if allowed else "No"), name


def test_only_administrators_ask(env, ann) -> None:
    with pytest.raises(AccessError):
        env["auth.rights"].with_user(ann).create({"user_id": ann.id, "model": "auth.user"})
