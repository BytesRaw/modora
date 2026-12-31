# SPDX-License-Identifier: Apache-2.0
"""The demo data of the crm (P14.12)."""

from __future__ import annotations

import pytest

from modora.exceptions import AccessError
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


def test_each_company_has_deals_of_its_own(install_modules):
    with install_modules("crm", with_demo=True) as registry, registry.cursor() as cr:
        env = Environment(cr, 1, {}, su=True)
        admin = env.ref("base.user_admin")
        found = {}
        for company in admin.company_ids:
            context = {"allowed_company_ids": [company.id]}
            deals = env(user=admin.id, su=False, context=context)["crm.deal"].search([])
            assert deals.sudo().mapped("company_id") == company  # its rule, not the last one's
            assert deals.sudo().mapped("team_id.company_id") <= company
            found[company.name] = (len(deals), deals.sudo().mapped("currency_id.name"))
        assert found == {
            "My Company": (24, ["USD"]), "North Branch": (4, ["USD"]),
            "South Branch": (2, ["USD"]), "Harbour Trading": (3, ["EUR"]),
            "Harbour Jeddah": (2, ["SAR"]),
        }  # fmt: skip
        assert env["crm.capture_entry"].search_count([]) == 2
        for template in env["mail.template"].search([]):  # they can be sent as they are
            record = env[template.model].search([], limit=1)
            assert template._render(record)["body_html"]


def test_what_was_read_for_one_company_is_checked_again_for_another(install_modules):
    with install_modules("crm", with_demo=True) as registry, registry.cursor() as cr:
        env = Environment(cr, 1, {}, su=True)
        admin, main = env.ref("base.user_admin"), env.ref("base.main_company")
        deal = env.ref("crm.deal_1")
        here = deal.with_env(
            env(user=admin.id, su=False, context={"allowed_company_ids": [main.id]})
        )
        assert here.name == deal.name
        there = here.with_context(allowed_company_ids=[env.ref("base.company_harbour").id])
        with pytest.raises(AccessError):
            there.check_access("read")
        with pytest.raises(AccessError):
            there.name  # noqa: B018
