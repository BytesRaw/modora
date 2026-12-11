# SPDX-License-Identifier: Apache-2.0
"""P6.9: the contact addon, and the views and menus of base and locale."""

import pytest

from modora.exceptions import ValidationError
from modora.orm import Environment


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


def test_demo_data_and_display_name(env):
    alice = env.ref("contact.person_alice")
    company = env.ref("contact.company_bluefin")
    assert alice.parent_id == company
    assert alice.display_name == "Bluefin Logistics, Alice Martin"
    assert company.display_name == "Bluefin Logistics"
    assert company.contact_count == 1
    assert env.ref("contact.tag_vip") in company.tag_ids
    found = env["contact.contact"].name_search("alice")
    assert found == [[alice.id, "Bluefin Logistics, Alice Martin"]]


def test_onchanges(env):
    company = env.ref("contact.company_bluefin")
    result = env["contact.contact"].onchange(
        {"name": "Nadia", "parent_id": company.id}, ["parent_id"], ["city", "zip", "country_id"]
    )
    assert result["value"] == {
        "city": "Marseille", "zip": "13002", "country_id": env.ref("locale.country_FR").id,
    }  # fmt: skip
    texas = env.ref("locale.state_US_TX")
    result = env["contact.contact"].onchange(
        {"name": "Nadia", "state_id": texas.id, "country_id": env.ref("locale.country_FR").id},
        ["country_id"],
        ["state_id"],
    )
    assert result["value"] == {"state_id": None}


def test_company_cannot_belong_to_itself(env):
    company = env.ref("contact.company_bluefin")
    with pytest.raises(ValidationError, match="cannot belong to itself"):
        company.parent_id = env.ref("contact.person_alice")
        env.flush_all()


def test_views_and_menus(env):
    described = env["contact.contact"].get_views(
        [[None, "kanban"], [None, "list"], [None, "form"], [None, "search"]]
    )
    assert {view["id"] for view in described["views"].values()} == {
        env.ref(f"contact.contact_{kind}").id for kind in ("kanban", "list", "form", "search")
    }
    # the form's subviews: contacts, addresses, bank accounts
    assert set(described["models"]) == {
        "contact.contact",
        "contact.address",
        "contact.bank_account",
    }
    menus = env["sys.menu"].load_menus()
    names = [menu["name"] for menu in menus]
    assert names.index("Contacts") < names.index("Settings")
    settings = next(menu for menu in menus if menu["name"] == "Settings")
    assert [m["name"] for m in settings["children"]] == [
        "General settings", "Users & Companies", "Modules", "Localization", "Automation", "Technical",
    ]  # fmt: skip
    action = env["sys.action"].load_action("contact.action_contacts")
    assert action["view_mode"] == "kanban,list,form"
    # locale extends the company form of base
    form = env["org.company"].get_views([[None, "form"]])["views"]["form"]["arch"]
    main = form["children"][0]["children"][0]["children"][0]
    assert [n["attrs"]["name"] for n in main["children"]] == [
        "name", "parent_id", "company_registry", "country_id", "currency_id",
        "schedule_id",
    ]  # fmt: skip


def test_settings_menus_are_for_administrators(env):
    demo = env["auth.user"].create(
        {"name": "Clerk", "login": "clerk", "group_ids": [env.ref("base.group_user").id]}
    )
    menus = env["sys.menu"].with_user(demo.id).with_context(active_test=True).load_menus()
    assert [menu["name"] for menu in menus] == ["Contacts"]
