# SPDX-License-Identifier: Apache-2.0
"""P18.1: the data model in Settings: models and fields, where they come from, developer
details, and access rules that take effect when they change."""

from __future__ import annotations

import pytest

from modora.exceptions import AccessError, MissingError
from modora.orm import Environment
from modora.tests import assert_query_count


@pytest.fixture
def admin(env: Environment) -> Environment:
    return env(user=env.ref("base.user_admin").id, su=False)


@pytest.fixture
def demo(env: Environment) -> Environment:
    return env(user=env.ref("base.user_demo").id, su=False)


def _model(env: Environment, name: str):
    return env["sys.model"].search([("name", "=", name)])


def test_a_model_shows_what_belongs_to_it(admin: Environment) -> None:
    users = _model(admin, "auth.user")
    assert users.kind == "stored"
    assert users.record_count == admin["auth.user"].with_context(active_test=False).search_count([])
    assert "base.user_form" in users.view_ids.mapped("name")
    assert set(users.access_ids.mapped("model")) == {"auth.user"}
    assert not users.takes_custom_fields
    assert _model(admin, "sys.settings").kind == "transient"


def test_reading_many_models_needs_few_queries(admin: Environment) -> None:
    models = admin["sys.model"].search([], limit=40)
    models.mapped("name")
    admin["sys.view"].check_access("read")
    with assert_query_count(admin, 4):
        models.read(["view_ids", "access_ids", "rule_ids", "custom_field_ids"])


def test_models_and_fields_are_read_only(admin: Environment) -> None:
    with pytest.raises(AccessError):
        _model(admin, "auth.user").write({"description": "Changed"})
    with pytest.raises(AccessError):
        admin["sys.model.field"].search([], limit=1).write({"string": "Changed"})


def test_describe_leads_to_the_definition(admin: Environment, demo: Environment) -> None:
    view = admin.ref("base.user_form")
    action = admin.ref("base.action_users")
    rows = {
        row["label"]: row
        for row in admin["sys.model"].describe("auth.user", "company_id", view.id, action.id)
    }
    field = admin["sys.model.field"].browse(rows["Field"]["id"])
    assert (field.model, field.name, rows["Field"]["path"]) == (
        "auth.user", "company_id", "model-fields",
    )  # fmt: skip
    assert rows["Type"]["value"] == "many2one (org.company)"
    assert rows["Module"]["value"] == "base"
    assert (rows["View"]["value"], rows["View"]["id"]) == ("base.user_form", view.id)
    assert rows["Action"]["id"] == action.id
    assert admin["sys.model"].browse(rows["Model"]["id"]).name == "auth.user"
    with pytest.raises(MissingError):
        admin["sys.model"].describe("auth.user", "nope")
    with pytest.raises(AccessError):
        demo["sys.model"].describe("auth.user")


def test_any_model_opens_by_its_name(admin: Environment, demo: Environment) -> None:
    action = _model(admin, "sys.presence").action_open_records()
    assert (action["res_model"], action["path"]) == ("sys.presence", "model-sys.presence")
    with pytest.raises(AccessError):
        demo["sys.action"].load_action("model-sys.access")
    with pytest.raises(MissingError):
        admin["sys.action"].load_action("model-no.model")


def test_an_external_id_opens_its_record(admin: Environment) -> None:
    row = admin["sys.external_id"].search([("module", "=", "base"), ("name", "=", "user_admin")])
    action = row.action_open_record()
    assert (action["path"], action["res_id"]) == ("users", admin.ref("base.user_admin").id)


def test_access_rules_are_boxes_to_tick(env: Environment, demo: Environment) -> None:
    rule = env["sys.access"].create({
        "name": "Sessions of everyone", "model": "sys.config",
        "group_id": env.ref("base.group_user").id, "can_read": True, "can_write": True,
    })  # fmt: skip
    assert set(rule.operations) == {"r", "u"}
    assert demo["sys.config"].search_count([]) > 0
    rule.write({"can_read": False})
    assert rule.operations == "u"
    with pytest.raises(AccessError):
        demo["sys.config"].search([])


def test_add_a_field_knows_the_model(env: Environment, install_modules) -> None:
    with install_modules("contact") as registry, registry.cursor() as cr:
        root = Environment(cr, 1, {}, su=True)
        contacts = _model(root, "contact.contact")
        assert contacts.takes_custom_fields
        defaults = root["sys.custom_field"].with_context(field_of_model=contacts.id)
        assert defaults.default_get(["model_id"])["model_id"] == contacts
        users = _model(root, "auth.user")
        other = root["sys.custom_field"].with_context(field_of_model=users.id)
        assert not other.default_get(["model_id"]).get("model_id")


def test_a_model_is_shown_and_found_by_its_name_in_the_users_language(env: Environment) -> None:
    users = _model(env, "auth.user")
    models = env["sys.model"]
    assert users.display_name == "User"
    assert models.name_search("us", limit=1) == [[users.id, "User"]]  # the best match first
    assert models.name_search("auth.us") == [[users.id, "User"]]  # and by the technical one
    assert models.name_search("user", [("name", "=", "sys.lang")]) == []
    assert users in models.search([("display_name", "ilike", "User")])
    env.invalidate_all()
    arabic = models.with_context(lang="ar_SA")
    name = arabic.browse(users.id).display_name
    assert name != "User" and [users.id, name] in arabic.name_search(name)


def test_the_models_that_take_fields_are_found(env: Environment, admin: Environment) -> None:
    found = admin["sys.model"].search([("takes_custom_fields", "=", True)])
    assert "org.team" in found.mapped("name") and "auth.user" not in found.mapped("name")
    others = admin["sys.model"].search([("takes_custom_fields", "=", False)])
    assert not found & others and len(found) + len(others) == admin["sys.model"].search_count([])
