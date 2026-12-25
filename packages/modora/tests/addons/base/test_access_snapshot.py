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


def test_groups_are_asked_without_a_query(registry):
    with registry.cursor() as cr:  # (a new process reads the snapshot once)
        _demo(registry, cr).user.has_group("base.group_user")
    with registry.cursor() as cr:
        user = _demo(registry, cr).user
        with assert_query_count(cr, 1):  # the stamp
            assert user.has_group("base.group_user")
        with assert_query_count(cr, 0):
            assert not user.has_group("base.group_admin")
            assert not user.has_group("base.no_such_group")
            with pytest.raises(ValueError, match=r"module\.name"):
                user.has_group("group_user")


def test_group_changes_count_at_once(registry):
    """In the transaction that makes them: memberships from both sides, implied groups, and
    what a group is called."""
    cr = registry.cursor()
    try:
        root = Environment(cr, 1, {}, su=True)
        demo, admin = root.ref("base.user_demo"), root.ref("base.group_admin")
        everyone = root.ref("base.group_user")

        def is_admin() -> bool:
            return demo.has_group("base.group_admin")

        assert not is_admin()
        demo.group_ids = [Command.link(admin.id)]
        assert is_admin()
        demo.group_ids = [Command.unlink(admin.id)]
        assert not is_admin()
        admin.user_ids = [Command.link(demo.id)]
        assert is_admin()
        admin.user_ids = [Command.unlink(demo.id)]
        assert not is_admin()

        extra = root["auth.group"].create({"name": "Extra"})
        assert not demo.has_group("test.group_extra")
        everyone.implied_ids = [Command.link(extra.id)]
        xid = root["sys.external_id"].create(
            {"module": "test", "name": "group_extra", "model": "auth.group", "res_id": extra.id}
        )
        assert demo.has_group("test.group_extra")
        xid.name = "group_other"
        assert demo.has_group("test.group_other") and not demo.has_group("test.group_extra")
        xid.unlink()
        assert not demo.has_group("test.group_other")
        root["sys.external_id"].create(
            {"module": "test", "name": "group_extra", "model": "auth.group", "res_id": extra.id}
        )
        extra.unlink()
        assert not demo.has_group("test.group_extra")
        cr.rollback()
        assert not is_admin()
    finally:
        cr.close()


def test_users_who_change_their_own_groups(registry):
    """Checking the right to write reads the memberships: they are read again after it."""
    cr = registry.cursor()
    try:
        admin = Environment(cr, Environment(cr, 1, {}, su=True).ref("base.user_admin").id, {})
        me = admin["auth.user"].browse(admin.uid)
        assert me.has_group("base.group_admin")
        me.write({"group_ids": [Command.set([admin.ref("base.group_user").id])]})
        assert not me.has_group("base.group_admin")
        with pytest.raises(AccessError):
            admin["sys.config"].check_access("read")
        cr.rollback()
    finally:
        cr.close()
