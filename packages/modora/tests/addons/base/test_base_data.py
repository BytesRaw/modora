# SPDX-License-Identifier: Apache-2.0
"""P4.1 + P4.2: framework models and the data base installs."""

import pytest

from modora.exceptions import AccessError, ValidationError
from modora.orm import SUPERUSER_ID, Command


def test_root_admin_and_demo_users(env):
    users = env["auth.user"].with_context(active_test=False)
    root = env.ref("base.user_root")
    admin = env.ref("base.user_admin")
    demo = env.ref("base.user_demo")
    public = env.ref("base.user_public")
    assert root.id == SUPERUSER_ID
    assert not root.active  # root cannot log in
    assert not public.active  # anonymous visitors act as the public user, which cannot log in
    assert public.has_group("base.group_public") and not public.has_group("base.group_user")
    assert (admin.login, admin.name) == ("admin", "Administrator")
    assert demo.login == "demo"
    assert users.search_count([]) == 4
    company = env.ref("base.main_company")
    for user in (root, admin, demo, public):
        assert user.company_id == company
        assert company in user.company_ids
        assert user.lang == "en_US"
        assert not user.tz  # that of the browser, from the first sign-in


def test_core_groups_and_implied_groups(env):
    user, admin_group = env.ref("base.group_user"), env.ref("base.group_admin")
    assert env.ref("base.group_public")
    assert user in admin_group.implied_ids
    assert admin_group.full_name == "Administration / Administrator"
    admin, demo = env.ref("base.user_admin"), env.ref("base.user_demo")
    assert admin.has_group("base.group_admin")
    assert admin.has_group("base.group_user")  # through implied_ids
    assert demo.has_group("base.group_user")
    assert not demo.has_group("base.group_admin")


def test_implied_groups_cannot_loop(env):
    user, admin_group = env.ref("base.group_user"), env.ref("base.group_admin")
    with pytest.raises(ValidationError, match="implies itself"):
        user.write({"implied_ids": [Command.link(admin_group.id)]})


def test_environment_company(env):
    company = env.ref("base.main_company")
    assert env.company == company
    other = env["org.company"].create({"name": "Branch", "parent_id": company.id})
    assert other in company.child_ids
    assert env["org.company"].with_company(other).env.company == other
    with pytest.raises(ValidationError, match="own parent"):
        company.parent_id = other


def test_user_constraints(env):
    company = env.ref("base.main_company")
    other = env["org.company"].create({"name": "Other Co"})
    with pytest.raises(ValidationError, match="allowed companies"):
        env["auth.user"].create(
            {"name": "X", "login": "x", "company_id": other.id, "company_ids": [company.id]}
        )
    with pytest.raises(ValidationError, match="not active"):
        env["auth.user"].create({"name": "Y", "login": "y", "lang": "fr_FR"})
    with pytest.raises(ValidationError, match="timezone"):
        env["auth.user"].create({"name": "Z", "login": "z", "tz": "Mars/Olympus"})
    env.ref("base.lang_fr_FR").active = True
    user = env["auth.user"].create(
        {"name": "Zoé", "login": "zoe", "lang": "fr_FR", "tz": "Europe/Paris"}
    )
    assert user.company_id == company  # the creator's company by default
    assert user.company_ids == company


def test_languages(env):
    langs = env["sys.lang"].with_context(active_test=False)
    assert langs.search_count([]) > 40
    assert env["sys.lang"].search([]).mapped("code") == ["en_US"]
    arabic = env.ref("base.lang_ar_SA")
    assert (arabic.direction, arabic.iso_code, arabic.week_start) == ("rtl", "ar", 7)
    assert env.ref("base.lang_fr_FR").thousands_sep == " "  # whitespace survives CSV loading
    with pytest.raises(ValidationError, match="stay active"):
        env.ref("base.lang_en_US").active = False


def test_access_rules_of_base(env):
    demo = env.ref("base.user_demo")
    admin = env.ref("base.user_admin")
    as_demo = env(user=demo.id)
    as_admin = env(user=admin.id)
    assert as_demo["auth.user"].search_count([]) == 2  # root is archived
    assert as_demo["org.company"].search([], limit=1).name == "My Company"
    with pytest.raises(AccessError):
        as_demo["auth.user"].create({"name": "Nope", "login": "nope"})
    with pytest.raises(AccessError):
        as_demo["sys.config"].search([])
    with pytest.raises(AccessError):
        as_demo["sys.module"].search([])
    created = as_admin["auth.user"].create({"name": "New", "login": "new"})
    assert created.create_uid == admin
    assert as_admin["sys.module"].search_count([("name", "=", "base")]) == 1


def test_database_parameters(env):
    config = env["sys.config"]
    uuid = config.get_param("database.uuid")
    assert uuid and len(uuid) == 36
    assert config.get_param("database.create_date")


def test_menus_and_actions(env):
    action = env["sys.action"].create(
        {"name": "Users", "res_model": "auth.user", "domain": [["active", "=", True]]}
    )
    top = env["sys.menu"].create({"name": "Settings"})
    child = env["sys.menu"].create({"name": "Users", "parent_id": top.id, "action_id": action.id})
    assert top.child_ids == child
    assert action.view_mode == "list,form"
    with pytest.raises(ValidationError, match="needs a model"):
        env["sys.action"].create({"name": "Broken"})
    with pytest.raises(ValidationError, match="own parent"):
        top.parent_id = child
    action.path = "all-users"
    for bad in ("Users", "1st", "action-12", "static", "new", "a b", "a/b"):
        with pytest.raises(ValidationError, match="path"):
            action.path = bad
