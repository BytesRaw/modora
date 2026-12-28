# SPDX-License-Identifier: Apache-2.0
"""P22.4: the views of lines: changed where they are, made a field's own, or shared."""

from __future__ import annotations

from typing import Any

import pytest

from modora.exceptions import AccessError, ValidationError
from modora.orm import Environment

MODEL = "contact.contact"
TAG = "contact.tag"
CHILDREN = {"tag": "field", "name": "child_ids"}


@pytest.fixture(scope="module")
def registry(install_modules):
    with install_modules("contact", "studio") as registry:
        yield registry


@pytest.fixture
def env(registry):
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {"lang": "en_US"}, su=True)
    finally:
        cr.close()


@pytest.fixture
def studio(env):
    return env["studio.customization"].with_user(env.ref("base.user_admin"))


def view_in(arch: Any, field: str, type_: str) -> Any:
    """The view of ``type_`` that ``field`` holds in place."""
    found = []

    def walk(node: Any) -> None:
        if node["tag"] == "field" and node["attrs"].get("name") == field:
            found.extend(child for child in node["children"] if child["tag"] == type_)
        for child in node["children"]:
            walk(child)

    walk(arch)
    return found[0] if found else None


def names(view: Any) -> list[str]:
    found = []

    def walk(node: Any) -> None:
        if node["tag"] == "field":
            found.append(node["attrs"]["name"])
        for child in node["children"]:
            walk(child)

    walk(view)
    return found


def at(name: str, place: str = "child_ids/list", tag: str = "field") -> dict[str, str]:
    return {"tag": tag, "name": name, "in": place}


def test_a_list_where_the_module_put_it(env, studio) -> None:
    before = env[MODEL].get_views([[None, "list"]])["views"]
    hidden = {"when": [["is_company", "=", True]]}
    state = studio.apply(MODEL, "form", [
        {"op": "add", "node": {"tag": "field", "attrs": {"name": "website"}},
         "target": at("name"), "position": "after"},
        {"op": "change", "item": at("website"), "set": {"invisible": hidden}},
        {"op": "remove", "item": at("phone")},
        {"op": "change", "item": {"tag": "list", "in": "child_ids/list"},
         "set": {"editable": "bottom"}},
    ])  # fmt: skip
    # what was added holds its conditions
    assert [one["op"] for one in state["operations"]] == ["add", "remove", "change"]
    assert state["expressions"]["child_ids/list>field:website"]["invisible"] == "is_company == True"
    after = env[MODEL].get_views([[None, "form"], [None, "list"]])["views"]
    lines = view_in(after["form"]["arch"], "child_ids", "list")
    assert names(lines) == ["name", "website", "function", "email"]
    assert lines["attrs"]["editable"] == "bottom"
    assert after["list"] == before["list"]


def test_a_view_of_its_own(env, studio) -> None:
    """The form of a person, for the people of a company only."""
    shared = env[MODEL].get_views([[None, "form"]])["views"]["form"]["arch"]
    assert view_in(shared, "child_ids", "form") is None
    place = "child_ids/form"
    studio.apply(MODEL, "form", [
        {"op": "own", "item": CHILDREN, "type": "form"},
        {"op": "remove", "item": at("website", place)},
        {"op": "change", "item": at("name", place), "set": {"string": "Full name"}},
        {"op": "change", "item": at("name", f"{place}/child_ids/list"), "set": {"string": "Who"}},
    ])  # fmt: skip
    arch = env[MODEL].get_views([[None, "form"]])["views"]["form"]["arch"]
    own = view_in(arch, "child_ids", "form")
    assert "website" not in names(own)
    assert "website" in names(arch)
    labels = [n["attrs"].get("string") for n in walk(own) if n["attrs"].get("name") == "name"]
    assert "Full name" in labels and "Who" in labels
    # taken back as a whole
    studio.apply(MODEL, "form", [{"op": "restore", "item": {"tag": "form", "in": place}}], 1)
    arch = env[MODEL].get_views([[None, "form"]])["views"]["form"]["arch"]
    assert view_in(arch, "child_ids", "form") is None
    assert studio.load(MODEL, "form")["operations"] == []


def walk(node: Any) -> Any:
    yield node
    for child in node["children"]:
        yield from walk(child)


def test_what_shows_where(env, studio) -> None:
    found = studio.lines(MODEL)
    assert {"list", "kanban", "form"} == found["views"].keys()
    assert found["fields"]["website"]["type"] == "char"
    assert found["custom"] is True
    listed = found["views"]["form"]
    assert listed["view_id"] == env.ref("contact.contact_form").id
    assert "Contacts" in listed["screens"]
    assert ["contact.contact_form", env.ref("contact.contact_form").name] in listed["choices"]
    assert studio.load(MODEL, "form")["lines"] == listed["lines"]


def test_a_view_that_exists(env, studio) -> None:
    other = env["sys.view"].create({
        "name": "short", "model": MODEL, "type": "form",
        "arch": {"tag": "form", "attrs": {}, "children": [
            {"tag": "field", "attrs": {"name": "ref"}, "children": []}]},
    })  # fmt: skip
    env["sys.external_id"].create(
        {"module": "contact", "name": "short", "model": "sys.view", "res_id": other.id}
    )

    def choose(name: str) -> list[dict[str, Any]]:
        return [{"op": "change", "item": CHILDREN, "set": {"views": {"form": name}}}]

    everywhere = studio.lines(MODEL)["views"]["form"]["lines"]
    studio.apply(MODEL, "form", choose("contact.short"))
    got = env[MODEL].get_views([[None, "form"]])
    assert names(got["subviews"]["contact.short"]["arch"]) == ["ref"]
    where = studio.lines(MODEL, {"form": "contact.short"})["views"]["form"]
    assert where["view_id"] == other.id
    assert (len(where["lines"]), where["screens"]) == (1, [])
    assert where["lines"][0] not in studio.lines(MODEL)["views"]["form"]["lines"]
    assert where["lines"][0] in everywhere
    with pytest.raises(ValidationError, match="there is no form view"):
        studio.preview(MODEL, "form", choose("contact.contact_list"), 1)


def test_only_who_customizes_asks(env) -> None:
    group = env.ref("base.group_user").id
    ann = env["auth.user"].create({"name": "A", "login": "a", "group_ids": [("set", 0, [group])]})
    with pytest.raises(AccessError):
        env["studio.customization"].with_user(ann).lines(TAG)
