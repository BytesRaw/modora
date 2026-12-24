# SPDX-License-Identifier: Apache-2.0
"""The demo data of the crm (P14.12)."""

from __future__ import annotations

import pytest

from modora.modules.loader import Loader
from modora.orm import Environment


@pytest.mark.parametrize("lost", [False, True])
def test_the_demo_user_keeps_the_crm_after_an_upgrade(install_modules, lost):
    with install_modules("crm", with_demo=True) as registry:

        def deals() -> int:
            with registry.cursor() as cr:
                env = Environment(cr, 1, {}, su=True)
                demo = env.ref("base.user_demo")
                assert demo.has_group("base.group_user")
                return env["crm.deal"].with_user(demo).search_count([])

        found = deals()
        assert found
        if lost:  # as upgrades left it before
            with registry.cursor() as cr:
                env = Environment(cr, 1, {}, su=True)
                env.ref("base.user_demo").write({"group_ids": [("unlink", env.ref("crm.group_all").id)]})  # fmt: skip
                cr.commit()
        names = ["base", "crm"] if lost else ["base"]
        Loader(registry.database, data_dir=registry.data_dir).upgrade(names)
        assert deals() == found
