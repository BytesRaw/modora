# SPDX-License-Identifier: Apache-2.0
"""P17.7: the ``access_audience`` context narrows what is read to what every reader may read."""

from __future__ import annotations

import pytest

from modora.exceptions import AccessError
from modora.orm import Command, Environment
from modora.tests import assert_query_count


@pytest.fixture(scope="module")
def registry(install_modules):
    with install_modules("base") as registry:
        yield registry


@pytest.fixture
def env(registry):
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {"lang": "en_US"}, su=True)
    finally:
        cr.close()


@pytest.fixture
def users(env):
    group = env.ref("base.group_user").id
    return env["auth.user"].create(
        [{"name": n, "login": n, "group_ids": [Command.link(group)]} for n in ("ana", "ben")]
    )


def test_an_audience_only_takes_rights_away(env, users):
    ana, ben = users
    filters = env["sys.saved_search"]
    values = {"model": "auth.user", "domain": "[]"}
    shared, hers, his = filters.create([
        {**values, "name": "shared", "user_id": False},
        {**values, "name": "hers", "user_id": ana.id},
        {**values, "name": "his", "user_id": ben.id},
    ])  # fmt: skip
    ids = [shared.id, hers.id, his.id]
    mine = env["sys.saved_search"].with_user(ana)
    assert mine.search([("id", "in", ids)]).ids == [hers.id, shared.id]
    both = mine.with_context(access_audience=[ana.id, ben.id])
    assert both.search([("id", "in", ids)]).ids == [shared.id]
    with pytest.raises(AccessError):
        both.browse(hers.id).check_access("read")
    # naming somebody with more rights gives none
    admin = mine.with_context(access_audience=[env.ref("base.user_admin").id])
    assert his.id not in admin.search([("id", "in", ids)]).ids
    # nobody, or nonsense, changes nothing
    for nobody in ([], "x", ["1"], None):
        found = mine.with_context(access_audience=nobody).search([("id", "in", ids)])
        assert found.ids == [hers.id, shared.id]


def test_a_reader_without_rights_closes_the_model(env, users):
    nobody = env["auth.user"].create({"name": "none", "login": "none"})
    model = env["sys.saved_search"].with_user(users[0])
    model.check_access("read")
    narrowed = model.with_context(access_audience=[nobody.id])
    assert not narrowed._access_info("read")[0]
    with pytest.raises(AccessError):
        narrowed.search([])


def test_a_large_audience_costs_no_query_per_reader(env):
    group = env.ref("base.group_user").id
    crowd = env["auth.user"].create(
        [{"name": f"c{n}", "login": f"c{n}", "group_ids": [Command.link(group)]}
         for n in range(40)]
    )  # fmt: skip
    env.flush_all()
    env.invalidate_all()
    for name in ("sys.user_setting", "org.company"):  # rules of each user, of all alike
        model = env[name].with_user(crowd[0]).with_context(access_audience=crowd.ids)
        with assert_query_count(env.cr, 15, exact=False):
            model._access_info("read")
        with assert_query_count(env.cr, 0):
            model._access_info("read")
