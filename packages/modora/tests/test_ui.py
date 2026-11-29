# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import pytest

from modora import ui
from modora.ui import Node


def test_tree_and_json() -> None:
    arch = ui.form(
        ui.header(ui.button("action_confirm", string="Confirm", class_="btn-primary")),
        ui.sheet(ui.group(ui.field("name"), name="main")),
        string="Order",
    )
    assert arch.to_json() == {
        "tag": "form",
        "attrs": {"string": "Order"},
        "children": [
            {
                "tag": "header",
                "attrs": {},
                "children": [
                    {
                        "tag": "button",
                        "attrs": {
                            "name": "action_confirm",
                            "string": "Confirm",
                            "class": "btn-primary",
                        },
                        "children": [],
                    }
                ],
            },
            {
                "tag": "sheet",
                "attrs": {},
                "children": [
                    {
                        "tag": "group",
                        "attrs": {"name": "main"},
                        "children": [{"tag": "field", "attrs": {"name": "name"}, "children": []}],
                    }
                ],
            },
        ],
    }
    assert Node.from_json(arch.to_json()) == arch


def test_attribute_values() -> None:
    node = ui.filter(
        "draft", "Draft", domain=[("state", "=", "draft")], context={"a": (1, 2)}, help=None
    )
    assert node.attrs == {
        "name": "draft",
        "string": "Draft",
        "domain": [["state", "=", "draft"]],
        "context": {"a": [1, 2]},
    }
    assert ui.separator().attrs == {}
    assert ui.label("name").attrs == {"for": "name"}
    assert ui.group_by("customer_id").attrs == {
        "field": "customer_id",
        "name": "group_by_customer_id",
    }
    assert ui.group_by("state", "Status", name="by_state").attrs["name"] == "by_state"
    with pytest.raises(TypeError, match="not a JSON value"):
        ui.field("name", options={"x": object()})
    with pytest.raises(TypeError, match="keys must be strings"):
        ui.field("name", options={1: "a"})
    with pytest.raises(TypeError, match="children must be ui nodes"):
        ui.group("name")  # type: ignore[arg-type]


def test_calling_appends_children_to_a_copy() -> None:
    page = ui.page("Lines", name="lines")
    filled = page(ui.field("line_ids"), ui.field("note"))
    assert page.children == []
    assert [c.attrs["name"] for c in filled.children] == ["line_ids", "note"]
    assert filled.attrs == {"string": "Lines", "name": "lines"}
    assert [n.tag for n in ui.notebook(filled).iter()] == ["notebook", "page", "field", "field"]
    assert filled != page
    assert repr(ui.field("name")) == "<field name='name'>"
