# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import pytest

from modora import ui
from modora.orm import Registry
from modora.ui import Node
from modora.views import ViewError, validate


def check(registry: Registry, arch: Node, model: str = "shop.order") -> None:
    validate(arch, registry[model], view="shop.test_view")


def fails(registry: Registry, arch: Node, match: str, model: str = "shop.order") -> None:
    with pytest.raises(ViewError, match=match):
        check(registry, arch, model)


def test_valid_views(registry: Registry) -> None:
    check(
        registry,
        ui.form(
            ui.header(
                ui.button("action_confirm", string="Confirm", class_="btn-primary",
                          invisible="state != 'draft'"),
                ui.button("shop.action_report", type="action", string="Print"),
                ui.field("state", widget="statusbar"),
            ),
            ui.sheet(
                ui.group(
                    ui.group(ui.field("name"), ui.field("customer_id"), name="main"),
                    ui.group(ui.field("date"), ui.field("amount_total"), name="totals"),
                ),
                ui.notebook(
                    ui.page("Lines",
                        ui.field("line_ids",
                            ui.list(ui.field("product"), ui.field("quantity"),
                                    ui.field("price", sum="Total"), editable="bottom"),
                            ui.form(ui.group(ui.field("product"), ui.field("price"))),
                        ),
                        name="lines"),
                    ui.page("Notes", ui.label("note"), ui.field("note", nolabel=True),
                            name="notes"),
                ),
                ui.separator("More"),
                ui.div(class_="footer"),
            ),
        ),
    )  # fmt: skip
    check(
        registry,
        ui.list(
            ui.field("name"),
            ui.field("amount_total", sum="Total", optional="show"),
            ui.field("state", column_invisible=False, widget="badge"),
            ui.button("action_confirm", icon="check"),
            editable="top",
            limit=80,
            default_order="date desc",
        ),
    )
    check(
        registry,
        ui.search(
            ui.field("name"),
            ui.field("customer_id", operator="child_of"),
            ui.filter("draft", "Draft", domain=[("state", "=", "draft")]),
            ui.separator(),
            ui.group_by("customer_id"),
            ui.group_by("state"),
        ),
    )
    check(
        registry,
        ui.kanban(
            ui.div(ui.field("name"), ui.field("state", widget="badge"), class_="card"),
            ui.button("action_confirm"),
            default_group_by="state",
        ),
    )


def test_fields_and_paths(registry: Registry) -> None:
    fails(
        registry,
        ui.form(ui.sheet(ui.group(ui.field("nope"), name="main"))),
        r"shop\.test_view: form > sheet > group\[main\] > field\[nope\]: "
        r"shop\.order has no field 'nope'",
    )
    fails(registry, ui.form(ui.label("nope")), "has no field 'nope'")
    fails(
        registry,
        ui.form(ui.field("line_ids", ui.list(ui.field("customer_id")))),
        r"field\[line_ids\] > list > field\[customer_id\]: shop\.order\.line has no field",
    )
    fails(registry, ui.list(ui.field("name", sum="Total")), "sum needs a numeric field")


def test_unique_names(registry: Registry) -> None:
    fails(
        registry,
        ui.form(ui.field("name"), ui.group(ui.field("name"))),
        r"<field name='name'> is already used at form > field\[name\]",
    )
    fails(registry, ui.form(ui.group(name="a"), ui.group(name="a")), "already used")
    fails(registry, ui.search(ui.filter("a", "A"), ui.filter("a", "B")), "already used")
    # the same name on another tag, in a subview, or on two buttons is fine
    check(
        registry,
        ui.form(
            ui.group(ui.field("name"), name="name"),
            ui.field("line_ids", ui.list(ui.field("order_id")), ui.form(ui.field("order_id"))),
            ui.button("action_confirm"),
            ui.button("action_confirm", string="Again"),
        ),
    )


def test_structure(registry: Registry) -> None:
    with pytest.raises(ViewError, match="must start with <form>"):
        validate(ui.list(ui.field("name")), registry["shop.order"], "form")
    with pytest.raises(ViewError, match="unknown view type 'tree'"):
        validate(Node("tree"), registry["shop.order"])
    fails(registry, ui.list(ui.group(ui.field("name"))), "<group> is not allowed in a list view")
    fails(registry, ui.search(ui.div()), "<div> is not allowed in a search view")
    fails(registry, ui.form(ui.page("A")), "<notebook> holds <page> nodes")
    fails(registry, ui.form(ui.notebook(ui.group())), "<notebook> holds <page> nodes")
    fails(registry, ui.form(ui.sheet(ui.header())), "must be a direct child of <form>")
    fails(registry, ui.form(ui.sheet(), ui.sheet()), "a form has one <sheet>")
    fails(registry, ui.form(Node("button", {"name": "action_confirm"}, [ui.div()])), "no children")


def test_subviews(registry: Registry) -> None:
    fails(registry, ui.form(ui.field("customer_id", ui.form())), "hold subviews")
    fails(registry, ui.list(ui.field("line_ids", ui.list())), "hold subviews")
    fails(registry, ui.form(ui.field("line_ids", ui.group())), "list, form or kanban views")
    fails(registry, ui.form(ui.field("line_ids", ui.list(), ui.list())), "a second <list>")


def test_subviews_by_name(registry: Registry) -> None:
    known = {
        "shop.line_list": ("shop.order.line", "list", "primary"),
        "shop.line_more": ("shop.order.line", "list", "extension"),
        "shop.order_list": ("shop.order", "list", "primary"),
        "gone.line_form": None,
    }

    def check_named(**attrs) -> None:
        arch = ui.form(ui.sheet(ui.field("line_ids", **attrs)))
        validate(arch, registry["shop.order"], view="shop.test_view", views=known)

    check_named(views={"list": "shop.line_list"}, mode="list,kanban")
    check_named(views={"form": "gone.line_form"}, mode="kanban")
    path = r"shop\.test_view: form > sheet > field\[line_ids\]: "
    for attrs, message in [
        ({"views": {"form": "shop.nope"}}, "views: there is no view shop.nope"),
        ({"views": {"list": "shop.line_more"}}, "views: shop.line_more is an extension"),
        (
            {"views": {"list": "shop.order_list"}},
            "views: shop.order_list is a list view of shop.order, not",
        ),
        (
            {"views": {"form": "shop.line_list"}},
            "views: shop.line_list is a list view of shop.order.line, not",
        ),
        ({"views": {"form": "line_form"}}, "views: 'line_form' is not an external id"),
        ({"views": {"graph": "shop.line_list"}}, "views: 'graph' is not one of list, form, kanban"),
        ({"views": "shop.line_list"}, "views is an object"),
        ({"mode": "list,form"}, "mode is 'list', 'kanban' or both"),
        ({"mode": "list,list"}, "mode is 'list', 'kanban' or both"),
        ({"mode": ""}, "mode is 'list', 'kanban' or both"),
    ]:
        with pytest.raises(ViewError, match=path + message):
            check_named(**attrs)
    fails(registry, ui.form(ui.field("name", mode="list")), "only One2many and Many2many")
    # without the views at hand, only the shape is checked
    check(registry, ui.form(ui.field("line_ids", views={"form": "shop.nope"})))


def test_attributes(registry: Registry) -> None:
    fails(registry, ui.list(ui.field("name", sumx="T")), "unknown attribute 'sumx' on <field>")
    fails(registry, ui.form(ui.field("name", sum="T")), "unknown attribute 'sum'")
    fails(registry, ui.search(ui.field("name", widget="x")), "unknown attribute 'widget'")
    fails(registry, ui.form(ui.sheet(name="x")), "unknown attribute 'name' on <sheet>")
    fails(registry, ui.form(ui.field("name", invisible=1)), "invisible must be a boolean or an")
    fails(registry, ui.form(ui.field("name", options="x")), "options must be an object")
    fails(registry, ui.list(editable="middle"), "editable must be 'top' or 'bottom'")
    fails(registry, ui.list(limit=0), "limit must be a positive integer")
    fails(registry, ui.list(create="yes"), "create must be a boolean")
    fails(registry, ui.form(ui.field("name", string="")), "string must be a non-empty string")
    fails(registry, ui.search(ui.filter("a", "A", domain=5)), "domain must be a domain list")


def test_buttons(registry: Registry) -> None:
    fails(registry, ui.form(ui.button("action_nope")), "has no public method 'action_nope'")
    fails(registry, ui.form(ui.button("_internal")), "no public method '_internal'")
    fails(registry, ui.form(ui.button("recompute_all")), "no public method 'recompute_all'")
    fails(registry, ui.form(ui.button("name")), "no public method 'name'")
    fails(registry, ui.form(ui.button("report", type="action")), r"external id \(module\.name\)")
    fails(registry, ui.form(ui.button("x", type="url")), "type must be 'object' or 'action'")


def test_stat_buttons(registry: Registry) -> None:
    check(
        registry,
        ui.form(
            ui.sheet(
                ui.stat_buttons(
                    ui.stat_button("action_confirm", string="Lines", icon="list", count="name",
                                   invisible="state == 'draft'"),
                    ui.stat_button("shop.action_report", type="action", string="Report"),
                ),
                ui.group(ui.field("name")),
            )
        ),
    )  # fmt: skip
    fails(registry, ui.form(ui.stat_buttons()), "must be a direct child of <sheet>")
    fails(registry, ui.form(ui.sheet(ui.stat_buttons(), ui.stat_buttons())), "one <stat_buttons>")
    fails(registry, ui.form(ui.sheet(ui.stat_button("action_confirm"))), "holds <stat_button>")
    fails(
        registry, ui.form(ui.sheet(ui.stat_buttons(ui.button("action_confirm")))),
        "holds <stat_button>",
    )  # fmt: skip
    fails(
        registry, ui.form(ui.sheet(ui.stat_buttons(ui.stat_button("action_confirm", count="x")))),
        "has no field 'x'",
    )  # fmt: skip
    fails(
        registry, ui.form(ui.sheet(ui.stat_buttons(ui.stat_button("action_nope")))),
        "no public method 'action_nope'",
    )  # fmt: skip
    fails(
        registry, ui.form(ui.sheet(ui.stat_buttons(ui.stat_button("x", class_="md-primary")))),
        "unknown attribute 'class'",
    )  # fmt: skip
    fails(registry, ui.list(ui.stat_button("action_confirm")), "not allowed in a list view")


def test_search_and_grouping(registry: Registry) -> None:
    fails(
        registry,
        ui.search(ui.field("order_count")),
        "contact.contact.order_count is not searchable",
        model="contact.contact",
    )
    fails(registry, ui.search(ui.group_by("note")), r"cannot group by shop\.order\.note")
    fails(registry, ui.search(ui.group_by("line_ids")), "cannot group by")
    fails(registry, ui.kanban(default_group_by="nope"), "has no field 'nope'")
    fails(registry, ui.search(Node("filter", {"name": "a"})), "a filter needs a string")


def test_expressions(registry: Registry) -> None:
    check(
        registry,
        ui.form(
            ui.field("name", readonly="state != 'draft' or not customer_id"),
            ui.field("customer_id", domain="[('id', '!=', id)]", context="{'x': uid}"),
            ui.field("line_ids", ui.list(ui.field("product", readonly="parent.state == 'done'"))),
        ),
    )
    check(registry, ui.search(ui.field("name", filter_domain="[('name', 'ilike', self)]")))
    fails(registry, ui.form(ui.field("name", invisible="state ==")), "invisible: invalid expr")
    fails(registry, ui.form(ui.field("name", invisible="nope")), "shop.order has no field 'nope'")
    fails(registry, ui.form(ui.field("name", invisible="parent.x")), "only known in subviews")
    # a view of lines that stands alone names the model that has them
    lines = registry.models["shop.order.line"]
    condition = ui.field("product", readonly="parent.state == 'done'")
    validate(ui.form(condition, parent="shop.order"), lines)
    with pytest.raises(ViewError, match="has no field 'nope'"):
        validate(ui.form(ui.field("product", invisible="parent.nope"), parent="shop.order"), lines)
    with pytest.raises(ViewError, match="the lines are not of a record"):
        validate(ui.form(condition, parent="shop.nope"), lines)
    fails(registry, ui.form(ui.field("line_ids", ui.list(condition, parent="shop.order.line"))),
          "the lines are not of a record")  # fmt: skip
    fails(
        registry,
        ui.form(ui.field("line_ids", ui.list(ui.field("product", invisible="parent.nope")))),
        "shop.order has no field 'nope'",
    )
    fails(registry, ui.form(ui.field("name", invisible="self")), "has no field 'self'")
    fails(
        registry,
        ui.search(ui.filter("mine", "Mine", domain="[('state', '=', state)]")),
        "a search view has no record field 'state'",
    )


def test_calendar(registry: Registry) -> None:
    check(
        registry,
        ui.calendar(
            ui.field("customer_id", filter=True),
            ui.field("amount_total"),
            date_start="date",
            color="state",
            mode="week",
            quick_create=False,
        ),
    )
    fails(registry, ui.calendar(), "a calendar needs date_start")
    fails(registry, ui.calendar(date_start="nope"), r"shop\.order has no field 'nope'")
    fails(registry, ui.calendar(date_start="name"), "a stored date or datetime field")
    fails(registry, ui.calendar(date_start="date", all_day="name"), "all_day is a boolean")
    fails(registry, ui.calendar(date_start="date", color="name"), "color is a many2one, sel")
    fails(registry, ui.calendar(date_start="date", mode="year"), "mode must be 'month' or")
    wrong = ui.calendar(ui.field("name", filter=True), date_start="date")
    fails(registry, wrong, "filter needs one of")
    fails(registry, ui.calendar(ui.div(), date_start="date"), "not allowed in a calendar view")


def test_kanban_columns(registry: Registry) -> None:
    card = ui.field("name")
    check(registry, ui.kanban(card, default_group_by="customer_id", sum="amount_total",
                              progress="state", quick_create=False))  # fmt: skip
    fails(registry, ui.kanban(card, sum="name"), "sum is a stored number field")
    check(registry, ui.kanban(card, sum=["amount_total"]))
    fails(registry, ui.kanban(card, sum=["amount_total", "name"]), "or a list of them")
    fails(registry, ui.kanban(card, progress="amount_total"), "progress is a stored selection")


def test_dashboard(registry: Registry) -> None:
    graph = ui.graph(ui.field("date"), ui.field("amount_total", role="measure"))
    check(
        registry,
        ui.dashboard(
            ui.kpi("Orders"),
            ui.kpi("Revenue", measure="amount_total", date="date", period="year", good="down",
                   domain="[('customer_id', '!=', False), ('id', '!=', uid)]", action="shop.all"),
            ui.kpi("Contacts", model="contact.contact"),
            ui.tile("By month", graph, date="date", last="12 months", width=2),
            ui.tile("Names", ui.list(ui.field("name"), limit=5), model="contact.contact"),
        ),
    )  # fmt: skip
    # each is checked against its own model
    wrong = ui.tile("X", ui.list(ui.field("amount_total")), model="contact.contact")
    fails(registry, ui.dashboard(wrong), r"contact\.contact has no field 'amount_total'")
    fails(registry, ui.dashboard(ui.kpi("X", model="no.model")), "unknown model 'no.model'")
    fails(registry, ui.dashboard(ui.kpi("X", measure="name")), "measure is a stored number field")
    fails(registry, ui.dashboard(ui.kpi("X", aggregate="avg")), "aggregate needs a measure")
    fails(registry, ui.dashboard(ui.kpi("X", period="week")), "period needs a date field")
    fails(registry, ui.dashboard(ui.kpi("X", date="name")), "date is a stored date or datetime")
    fails(registry, ui.dashboard(ui.kpi("X", domain="[('id', '=', name)]")), "no record field")
    fails(registry, ui.dashboard(ui.tile("X", graph, date="date")), "date and last go together")
    fails(registry, ui.dashboard(ui.tile("X", graph, date="date", last="soon")), "last is a")
    fails(registry, ui.dashboard(ui.tile("X", graph, width=5)), "at most 4 columns")
    fails(registry, ui.dashboard(ui.tile("X")), "a tile holds one graph, pivot or list")
    fails(registry, ui.dashboard(ui.tile("X", ui.form())), "a tile holds one graph, pivot or list")
    fails(registry, ui.dashboard(ui.field("name")), "not allowed in a dashboard view")


def test_text_rows_of_a_list(registry: Registry) -> None:
    def lines(**given: object) -> ui.Node:
        texts = {"by": "state", "text": "note", **given}
        return ui.list(ui.field("state"), ui.field("note"), ui.field("name"), text_rows=texts)

    check(registry, lines(headings=["draft"]))
    fails(registry, lines(titles=["draft"]), "text_rows has by, text, and headings or notes")
    fails(registry, lines(text="customer_id"), "text_rows: the list has no field 'customer_id'")
    fails(registry, lines(by="name"), "by is a selection, text a text field")
    fails(registry, lines(notes=["none"]), "state has no value 'none'")
    fails(registry, ui.list(ui.field("name"), text_rows=True), "an object")


def test_the_first_rows_of_a_pivot(registry: Registry) -> None:
    def pivot(**attrs: object) -> ui.Node:
        measure = ui.field("amount_total", role="measure")
        return ui.pivot(ui.field("customer_id"), measure, **attrs)

    check(registry, pivot(limit=6, default_order="amount_total desc"))
    fails(registry, pivot(limit=6), "limit is a number of rows, with a default_order")
    fails(registry, pivot(limit=0, default_order="amount_total desc"), "limit")


def test_pivot_and_graph(registry: Registry) -> None:
    check(
        registry,
        ui.pivot(
            ui.field("customer_id"),
            ui.field("state", role="row"),
            ui.field("date", role="column", interval="month"),
            ui.field("amount_total", role="measure", aggregate="avg"),
            default_order="amount_total desc",
        ),
    )
    check(
        registry,
        ui.graph(
            ui.field("date", interval="week"),
            ui.field("amount_total", role="measure"),
            type="line",
            stacked=False,
            cumulative=True,
        ),
    )
    fails(registry, ui.pivot(ui.field("note")), r"cannot group by shop\.order\.note")
    fails(registry, ui.pivot(ui.field("state", role="x")), "role must be 'row' or 'column' or")
    fails(registry, ui.graph(ui.field("state", role="row")), "role must be 'group' or 'measure'")
    fails(registry, ui.pivot(ui.field("name", role="measure")), "a stored numeric field")
    fails(registry, ui.pivot(ui.field("state", interval="month")), "interval needs a date field")
    fails(registry, ui.pivot(ui.field("date", interval="hour")), "interval must be 'year' or")
    fails(registry, ui.pivot(ui.field("state", aggregate="sum")), "only a measure has an agg")
    fails(registry, ui.pivot(ui.field("state", widget="badge")), "unknown attribute 'widget'")
    fails(registry, ui.pivot(default_order="state desc"), "state is not a measure")
    fails(registry, ui.pivot(default_order="amount_total down"), "then asc or desc")
    fails(registry, ui.graph(type="radar"), "type must be 'bar' or 'line' or 'pie'")
    fails(registry, ui.graph(ui.button("action_confirm")), "not allowed in a graph view")
