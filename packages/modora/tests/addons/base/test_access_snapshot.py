# SPDX-License-Identifier: Apache-2.0
"""P9.1: access rules and memberships are kept per registry and reloaded after changes."""

from __future__ import annotations

import pytest

from modora.exceptions import AccessError
from modora.orm import Command, Environment
from modora.tests import assert_query_count


@pytest.fixture(scope="module")
def registry(install_modules):
    with install_modules("base", with_demo=True) as registry:
        yield registry


def _demo(registry, cr):
    root = Environment(cr, 1, {}, su=True)
    return Environment(cr, root.ref("base.user_demo").id, {})


def test_snapshot_is_shared_and_reloaded(registry):
    with registry.cursor() as cr:
        demo = _demo(registry, cr)
        with pytest.raises(AccessError):
            demo["sys.config"].check_access("read")  # administrators only
    with registry.cursor() as cr:
        demo = _demo(registry, cr)
        # the stamp only: rules and groups are shared
        with assert_query_count(cr, 1), pytest.raises(AccessError):
            demo["sys.config"].check_access("read")
        with assert_query_count(cr, 0):  # then nothing more in the transaction
            demo["auth.user"].check_access("read")
    # another transaction makes demo an administrator and commits
    with registry.environment() as env:
        env.ref("base.user_demo").group_ids = [Command.link(env.ref("base.group_admin").id)]
    with registry.cursor() as cr:
        _demo(registry, cr)["sys.config"].check_access("read")  # the new stamp reloads
    with registry.environment() as env:
        env.ref("base.user_demo").group_ids = [Command.unlink(env.ref("base.group_admin").id)]
    with registry.cursor() as cr, pytest.raises(AccessError):
        _demo(registry, cr)["sys.config"].check_access("read")


def test_a_transaction_sees_its_own_changes(registry):
    cr = registry.cursor()
    try:
        root = Environment(cr, 1, {}, su=True)
        demo = _demo(registry, cr)
        with pytest.raises(AccessError):
            demo["sys.config"].check_access("read")
        root["sys.access"].create(
            {"name": "Demo reads parameters", "model": "sys.config", "operations": "r"}
        )
        demo["sys.config"].check_access("read")  # visible at once, before the commit
        cr.rollback()
    finally:
        cr.close()
    with registry.cursor() as cr, pytest.raises(AccessError):
        _demo(registry, cr)["sys.config"].check_access("read")  # rolled back
