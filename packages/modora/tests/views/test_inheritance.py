# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import time
from typing import Any

import pytest

from modora import ui
from modora.orm import Registry
from modora.ui import Node
from modora.views import ViewError
from modora.views.inheritance import (
    InheritanceError,
    ViewRow,
    apply_changes,
    check_changes,
    combine,
)

FORM = ui.form(
    ui.header(ui.field("state")),
    ui.sheet(
        ui.group(ui.field("name"), ui.field("customer_id"), name="main"),
        ui.group(ui.field("amount_total"), name="totals"),
        ui.notebook(
            ui.page("Lines", ui.field("line_ids", ui.list(ui.field("product"))), name="lines")
        ),
    ),
)


def names(node: Node) -> list[Any]:
    return [n.attrs.get("name", n.tag) for n in node.iter()]


def apply(*changes: Node, arch: Node = FORM) -> Node:
    return apply_changes(Node.from_json(arch.to_json()), ui.inherit(*changes), "shop.test_ext")


def test_positions() -> None:
    result = apply(
        ui.after(ui.field("name"), ui.field("date"), ui.field("note")),
        ui.before(ui.group(name="main"), ui.separator("Top", name="top")),
        ui.inside(ui.group(name="totals"), ui.field("priority")),
        ui.replace(ui.field("customer_id"), ui.field("partner")),
        ui.attributes(ui.field("amount_total"), readonly=True, string="Total"),
        ui.xpath("//page[@name='lines']//list", position="inside")(ui.field("price")),
        ui.replace(ui.header()),
    )
    assert names(result) == [
        "form", "sheet", "top", "main", "name", "date", "note", "partner",
        "totals", "amount_total", "priority", "notebook", "lines", "line_ids", "list",
        "product", "price",
    ]  # fmt: skip
    amount = next(n for n in result.iter() if n.attrs.get("name") == "amount_total")
    assert amount.attrs == {"name": "amount_total", "readonly": True, "string": "Total"}
    assert names(FORM)[:3] == ["form", "header", "state"]  # the original is untouched


def test_targets_skip_subviews_and_must_match_one() -> None:
    arch = ui.form(ui.field("name"), ui.field("child_ids", ui.list(ui.field("name"))))
    result = apply(ui.attributes(ui.field("name"), readonly=True), arch=arch)
    assert result.children[0].attrs["readonly"] is True
    assert "readonly" not in result.children[1].children[0].children[0].attrs
    with pytest.raises(InheritanceError, match=r"shop\.test_ext: xpath .* matches no node"):
        apply(ui.after(ui.field("nope"), ui.field("x")))
    with pytest.raises(InheritanceError, match="matches 2 nodes"):
        apply(ui.xpath("//group", position="inside")(ui.field("x")))
    with pytest.raises(InheritanceError, match="invalid xpath"):
        apply(ui.xpath("//group[", position="inside")(ui.field("x")))


def test_root_replacement() -> None:
    result = apply(ui.xpath("/form", position="replace")(ui.form(ui.field("name"))))
    assert names(result) == ["form", "name"]
    with pytest.raises(InheritanceError, match="root node can only be replaced by one <form>"):
        apply(ui.xpath("/form", position="after")(ui.field("name")))


def test_builders_and_shape() -> None:
    with pytest.raises(ValueError, match="give only its name"):
        ui.after(ui.field("name", string="x"), ui.field("y"))
    with pytest.raises(ValueError, match="unknown position"):
        ui.xpath("//x", position="around")
    with pytest.raises(ValueError, match="needs attributes"):
        ui.xpath("//x", position="attributes")
    with pytest.raises(TypeError, match=r"ui\.inherit\(\) takes"):
        ui.inherit(ui.field("x"))
    assert ui.after(ui.label("name"), ui.field("x")).attrs["expr"] == (
        "//label[@for='name'][not(ancestor::field)]"
    )
    check_changes(ui.inherit(ui.replace(ui.field("x"))), "v")
    for arch, match in [
        (ui.form(), r"returns ui\.inherit"),
        (Node("inherit", {}, [ui.field("x")]), "holds xpath changes"),
        (ui.inherit(ui.xpath("//x", position="after")), "after change needs nodes"),
        (Node("inherit", {}, [Node("xpath", {"expr": "//x", "position": "up"})]), "position"),
        (Node("inherit", {}, [ui.xpath("//x", "attributes", a="1")(ui.field("x"))]), "only"),
        (Node("inherit", {}, [Node("xpath", {"expr": "//x", "position": "inside",
                                             "set": {}}, [ui.field("x")])]), "only attributes"),
    ]:  # fmt: skip
        with pytest.raises(InheritanceError, match=match):
            check_changes(arch, "v")


def row(id: int, name: str, arch: Node, inherit_id: int | None = None, mode: str = "primary",
        priority: int = 16, type: str = "form", custom: bool = False) -> ViewRow:  # fmt: skip
    return ViewRow(id, name, type, arch.to_json(), inherit_id, mode, priority, custom)


def test_combine_order(registry: Registry) -> None:
    base = ui.form(ui.group(ui.field("name"), name="main"))
    rows = {
        1: row(1, "shop.form", base),
        # applied by (priority, id): 3 (priority 5) first, then 2, then 2's own extension 4
        2: row(2, "b.ext", ui.inherit(ui.inside(ui.group(name="main"), ui.field("date"))), 1,
               "extension"),
        3: row(3, "a.ext", ui.inherit(ui.inside(ui.group(name="main"), ui.field("state"))), 1,
               "extension", priority=5),
        4: row(4, "c.ext", ui.inherit(ui.after(ui.field("date"), ui.field("note"))), 2,
               "extension"),
        # a primary view of its own, starting from the combined parent
        5: row(5, "shop.form_short", ui.inherit(ui.replace(ui.field("date"))), 1),
        6: row(6, "d.ext", ui.inherit(ui.inside(ui.group(name="main"), ui.field("amount_total"))),
               5, "extension"),
    }  # fmt: skip
    model = registry["shop.order"]
    assert names(combine(rows, 1, model)) == ["form", "main", "name", "state", "date", "note"]
    assert names(combine(rows, 5, model)) == [
        "form", "main", "name", "state", "note", "amount_total",
    ]  # fmt: skip
    with pytest.raises(InheritanceError, match="combined with its parent"):
        combine(rows, 2)


def test_combine_validates_and_blames(registry: Registry) -> None:
    rows = {
        1: row(1, "shop.form", ui.form(ui.group(ui.field("name"), name="main"))),
        2: row(2, "good.ext", ui.inherit(ui.inside(ui.group(name="main"), ui.field("date"))),
               1, "extension"),
        3: row(3, "bad.ext", ui.inherit(ui.inside(ui.group(name="main"), ui.field("nope"))),
               1, "extension"),
    }  # fmt: skip
    with pytest.raises(ViewError, match=r"shop\.form: .*has no field 'nope' \(after the changes "
                                        r"of bad\.ext\)"):  # fmt: skip
        combine(rows, 1, registry["shop.order"])
    rows[4] = row(4, "loop.ext", ui.inherit(), 5, "extension")
    rows[5] = row(5, "loop2.ext", ui.inherit(), 4, "extension")
    del rows[3]
    assert names(combine(rows, 1, registry["shop.order"])) == ["form", "main", "name", "date"]


def test_moving_nodes() -> None:
    result = apply(
        ui.before(ui.field("name"), ui.move(ui.field("customer_id")), ui.field("date")),
        ui.after(ui.group(name="totals"), ui.move(ui.group(name="main"))),
        ui.xpath("//page[@name='lines']")(ui.move(ui.field("amount_total"))),
    )
    assert names(result) == [
        "form", "header", "state", "sheet", "totals", "main", "customer_id", "date", "name",
        "notebook", "lines", "line_ids", "list", "product", "amount_total",
    ]  # fmt: skip
    with pytest.raises(InheritanceError, match="into or beside itself"):
        apply(ui.inside(ui.group(name="main"), ui.move(ui.group(name="main"))))
    with pytest.raises(InheritanceError, match="into or beside itself"):
        apply(ui.after(ui.field("name"), ui.move(ui.group(name="main"))))
    with pytest.raises(InheritanceError, match="matches no node"):
        apply(ui.after(ui.field("name"), ui.move(ui.field("gone"))))
    with pytest.raises(InheritanceError, match="before, after or inside"):
        check_changes(ui.inherit(ui.replace(ui.field("a"), ui.move(ui.field("b")))), "x")


def test_custom_changes_come_last_and_never_break_the_view(registry: Registry) -> None:
    model = registry["shop.order"]
    rows = {
        1: row(1, "shop.form", ui.form(ui.group(ui.field("name"), name="main"))),
        2: row(2, "mine", ui.inherit(ui.after(ui.field("date"), ui.field("note"))), 1,
               "extension", priority=1, custom=True),
        3: row(3, "module", ui.inherit(ui.inside(ui.group(name="main"), ui.field("date"))), 1,
               "extension", priority=99),
        4: row(4, "shop.short", ui.inherit(ui.replace(ui.field("date"))), 1),
    }  # fmt: skip
    broken: list[Any] = []
    assert names(combine(rows, 1, model, broken=broken)) == ["form", "main", "name", "date", "note"]
    # a view derived from the customized one starts from what the modules define
    assert names(combine(rows, 4, model, broken=broken)) == ["form", "main", "name"]
    assert broken == []
    for changes in (
        ui.inherit(ui.after(ui.field("gone"), ui.field("note"))),
        ui.inherit(ui.after(ui.field("date"), ui.field("nope"))),
        ui.inherit(ui.after(ui.field("date"), ui.field("name"))),  # twice in the view
    ):
        rows[2] = row(2, "mine", changes, 1, "extension", custom=True)
        assert names(combine(rows, 1, model, broken=broken)) == ["form", "main", "name", "date"]
    assert [found.name for found, _reason in broken] == ["mine"] * 3


def test_combine_cost() -> None:
    """ARCHITECTURE §6.1: 150 nodes and 180 inheritances combine in well under a second."""
    groups = [ui.group(*[ui.field(f"f{g}_{i}") for i in range(14)], name=f"g{g}")
              for g in range(10)]  # fmt: skip
    rows = {1: row(1, "base.big", ui.form(ui.sheet(*groups)))}
    for i in range(180):
        change = ui.after(ui.field(f"f{i % 10}_{i % 14}"), ui.field(f"x{i}"))
        rows[i + 2] = row(i + 2, f"m{i}.ext", ui.inherit(change), 1, "extension")
    took = []
    for _ in range(3):  # the fastest: a busy machine slows one down, not all of them
        started = time.perf_counter()
        arch = combine(rows, 1)
        took.append(time.perf_counter() - started)
    assert min(took) < 1.0
    assert sum(1 for n in arch.iter() if n.tag == "field") == 140 + 180
