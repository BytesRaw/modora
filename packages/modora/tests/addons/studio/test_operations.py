# SPDX-License-Identifier: Apache-2.0
"""P18.5: the changes of a customization as data, merged and turned into an extension."""

from __future__ import annotations

from typing import Any

import pytest

from modora import ui
from modora.addons.studio.operations import expression, extension, merge
from modora.exceptions import ValidationError
from modora.ui import Node
from modora.views.inheritance import apply_changes

FORM = ui.form(
    ui.sheet(
        ui.group(ui.field("name"), ui.field("email"), name="main"),
        ui.group(ui.field("phone"), name="more"),
    )
)


def f(name: str, tag: str = "field") -> dict[str, Any]:
    return {"tag": tag, "name": name}


def add(target: dict[str, Any], tag: str = "field", position: str = "after", **attrs: Any) -> Any:
    return {"op": "add", "node": {"tag": tag, "attrs": attrs}, "target": target,
            "position": position}  # fmt: skip


def move(item: dict[str, Any], target: dict[str, Any], position: str = "after") -> Any:
    return {"op": "move", "item": item, "target": target, "position": position}


def change(item: dict[str, Any], **values: Any) -> Any:
    return {"op": "change", "item": item, "set": values}


def made(*changes: Any, start: Any = ()) -> list[dict[str, Any]]:
    return merge(start, changes, "form")


def shown(operations: list[dict[str, Any]]) -> list[Any]:
    arch = apply_changes(Node.from_json(FORM.to_json()), extension(operations), "test")
    return [n.attrs.get("name", n.tag) for n in arch.iter()][2:]


def test_changes_make_one_extension() -> None:
    operations = made(
        add(f("email"), name="street"),
        move(f("phone"), f("name"), "before"),
        change(f("name"), string="Full name", invisible={"when": [["state", "=", "done"]]}),
        {"op": "remove", "item": f("email")},
        add({"tag": "sheet"}, "notebook", "inside", name="tabs"),
        add(f("tabs", "notebook"), "page", "inside", string="Notes"),
    )
    assert shown(operations) == ["main", "phone", "name", "street", "more", "tabs", "studio_page_1"]
    tree = extension(operations).to_json()
    assert {child["tag"] for child in tree["children"]} == {"xpath"}
    sets = [c["attrs"]["set"] for c in tree["children"] if "set" in c["attrs"]]
    assert sets == [{"string": "Full name", "invisible": "state == 'done'"}]


def test_a_list_of_changes_stays_short() -> None:
    first = made(change(f("name"), string="A"))
    assert made(change(f("name"), string="B", readonly=True), start=first) == [
        change(f("name"), string="B", readonly=True)
    ]
    assert made(change(f("name"), string=None), start=first) == []
    # what was added and removed again, or removed and brought back, leaves nothing
    street = add(f("email"), name="street")
    assert (
        made(street, change(f("street"), string="X"), {"op": "remove", "item": f("street")}) == []
    )
    removed = made({"op": "remove", "item": f("email")})
    assert made({"op": "restore", "item": f("email")}, start=removed) == []
    # the last place counts
    moved = made(move(f("phone"), f("name")), move(f("phone"), f("email")))
    assert moved == [move(f("phone"), f("email"))]
    # an added field that moves is added at its new place, with its settings
    again = made(street, change(f("street"), string="X"), move(f("street"), f("phone")))
    assert again == [add(f("phone"), name="street", string="X") | {
        "node": {"tag": "field", "attrs": {"name": "street", "string": "X"}, "children": []}
    }]  # fmt: skip
    # restore takes back what was changed and where it went
    changed = made(change(f("name"), string="A"), move(f("name"), f("phone")))
    assert made({"op": "restore", "item": f("name")}, start=changed) == []


def test_what_others_lean_on_stays() -> None:
    street = add(f("email"), name="street")
    beside = made(street, add(f("street"), name="city"), {"op": "remove", "item": f("street")})
    assert shown(beside) == ["main", "name", "email", "city", "more", "phone"]
    start = made(street, add(f("street"), name="city"))
    assert shown(made(move(f("street"), f("phone")), start=start)) == [
        "main", "name", "email", "city", "more", "phone", "street",
    ]  # fmt: skip


def test_a_removed_field_added_again_takes_its_new_place() -> None:
    operations = made({"op": "remove", "item": f("email")},
                      add(f("phone"), name="email", string="Mail"))  # fmt: skip
    assert shown(operations) == ["main", "name", "more", "phone", "email"]
    assert [o["op"] for o in operations] == ["move", "change"]


@pytest.mark.parametrize(
    "wrong",
    [
        "remove",
        {"op": "explode", "item": f("name")},
        {"op": "remove", "item": {"tag": "field", "name": "x'] | //*["}},
        move(f("name"), f("email"), "around"),
        move(f("name"), f("name")),
        add(f("name"), "button", name="action_x"),
        add(f("name"), "chatter"),
        change(f("name"), options={"x": 1}),
        change(f("name"), name="other"),
        change(f("name"), string=3),
        change(f("name"), invisible="state == 'done'"),  # expressions are not written by hand
        change(f("name"), invisible={"when": []}),
    ],
)
def test_only_what_the_studio_offers(wrong: Any) -> None:
    with pytest.raises(ValidationError):
        made(wrong)
    with pytest.raises(ValidationError, match="does not change activity"):
        merge([], [change(f("name"), string="x")], "activity")


@pytest.mark.parametrize(
    ("domain", "text"),
    [
        ([["state", "=", "draft"]], "state == 'draft'"),
        ([["a", "=", 1], ["b", ">=", 2.5]], "a == 1 and b >= 2.5"),
        (["|", ["a", "=", True], ["b", "!=", "it's"]], '(a == True or b != "it\'s")'),
        (["!", ["kind", "in", ["x", "y"]]], "not (kind in ['x', 'y'])"),
        ([["parent_id", "=", False]], "not parent_id"),
        ([["parent_id", "!=", False]], "not (not parent_id)"),
    ],
)
def test_conditions(domain: Any, text: str) -> None:
    assert expression(domain) == text


@pytest.mark.parametrize(
    "domain",
    [[["a.b", "=", 1]], [["a", "ilike", "x"]], ["|", ["a", "=", 1]], [["a", "=", {"b": 1}]],
     [["a) or (b", "=", 1]], [["a", "in", 3]]],
)  # fmt: skip
def test_conditions_the_screen_cannot_say(domain: Any) -> None:
    with pytest.raises(ValidationError):
        expression(domain)
