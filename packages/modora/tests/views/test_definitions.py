# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from modora import models, ui, view
from modora.orm import Environment, Registry
from modora.orm.api import is_public_method
from modora.views import ViewError


class OrderViews(models.Model):
    _inherit = "shop.order"
    _module = "shop"

    @view(id="order_list", type="list")
    def _view_list(self) -> Any:
        assert len(self) == 0  # runs without records
        return ui.list(ui.field("name"), ui.field("amount_total", sum="Total"))

    @view(id="order_form", type="form", priority=10)
    def _view_form(self) -> Any:
        return ui.form(ui.sheet(ui.group(ui.field("name"), name="main")))


class OrderDiscount(models.Model):
    _inherit = "shop.order"
    _module = "shop_discount"

    @view(id="order_form_discount", inherit_id="shop.order_form")
    def _view_form_discount(self) -> Any:
        return ui.inherit(ui.after(ui.field("name"), ui.field("whatever")))  # checked once combined

    @view(id="order_list_short", inherit_id="shop.order_list", mode="primary")
    def _view_list_short(self) -> Any:
        return ui.inherit(ui.replace(ui.field("amount_total")))

    @view(id="order_form", type="form")  # same method name as in `shop`, its own view
    def _view_form(self) -> Any:
        return ui.form(ui.field("note"))


def test_decorator_arguments() -> None:
    def method(self: Any) -> None: ...

    cases: list[tuple[dict[str, Any], str]] = [
        ({"id": "Order-Form", "type": "form"}, "lowercase letters"),
        ({"id": "shop.order_form", "type": "form"}, "lowercase letters"),
        ({"id": "order_form"}, "give a type"),
        ({"id": "order_form", "type": "tree"}, "unknown type 'tree'"),
        ({"id": "order_form", "type": "form", "mode": "extension"}, "needs inherit_id"),
        ({"id": "x", "inherit_id": "shop.order form"}, "not an external id"),
        ({"id": "x", "inherit_id": "shop.y", "mode": "patch"}, "unknown mode 'patch'"),
        ({"id": "x", "type": "form", "priority": "1"}, "priority must be an integer"),
    ]
    for kwargs, match in cases:
        with pytest.raises(ValueError, match=match):
            view(**kwargs)(method)


def test_registry_collects_views(build: Callable[..., Registry]) -> None:
    registry = build(OrderViews, OrderDiscount)
    views = registry.views
    assert list(views) == [
        "shop.order_list",
        "shop.order_form",
        "shop_discount.order_form_discount",
        "shop_discount.order_list_short",
        "shop_discount.order_form",
    ]
    form = views["shop.order_form"]
    assert (form.model, form.type, form.mode, form.priority, form.module) == (
        "shop.order", "form", "primary", 10, "shop",
    )  # fmt: skip
    extension = views["shop_discount.order_form_discount"]
    assert (extension.type, extension.inherit_id, extension.mode, extension.priority) == (
        "form", "shop.order_form", "extension", 16,
    )  # fmt: skip
    short = views["shop_discount.order_list_short"]
    assert (short.type, short.inherit_id, short.mode) == ("list", "shop.order_list", "primary")
    assert not is_public_method(registry["shop.order"], "_view_list")


def test_build(build: Callable[..., Registry], env_of: Callable[[Registry], Environment]) -> None:
    registry = build(OrderViews, OrderDiscount)
    env = env_of(registry)
    views = registry.views
    assert views["shop.order_list"].build(env) == ui.list(
        ui.field("name"), ui.field("amount_total", sum="Total")
    )
    # each definition runs its own method, even when a later one reuses the name
    assert views["shop.order_form"].build(env).iter().__next__().children[0].tag == "sheet"
    assert views["shop_discount.order_form"].build(env) == ui.form(ui.field("note"))
    assert views["shop_discount.order_form_discount"].build(env).children[0].attrs == {
        "expr": "//field[@name='name'][not(ancestor::field)]",
        "position": "after",
    }


def test_build_validates(
    build: Callable[..., Registry], env_of: Callable[[Registry], Environment]
) -> None:
    class Broken(models.Model):
        _inherit = "shop.order"
        _module = "shop"

        @view(id="broken_form", type="form")
        def _view_broken(self) -> Any:
            return ui.form(ui.field("nope"))

        @view(id="not_a_tree", type="list")
        def _view_not_a_tree(self) -> Any:
            return [ui.field("name")]

        @view(id="wrong_root", type="list")
        def _view_wrong_root(self) -> Any:
            return ui.form()

    registry = build(Broken)
    env = env_of(registry)
    with pytest.raises(ViewError, match=r"shop\.broken_form: form > field\[nope\]: shop\.order"):
        registry.views["shop.broken_form"].build(env)
    with pytest.raises(ViewError, match=r"shop\.not_a_tree: the view method returned"):
        registry.views["shop.not_a_tree"].build(env)
    with pytest.raises(ViewError, match="a list view must start with <list>"):
        registry.views["shop.wrong_root"].build(env)


def test_definition_errors(build: Callable[..., Registry]) -> None:
    class Twice(models.Model):
        _inherit = "shop.order"
        _module = "shop"

        @view(id="order_list", type="list")
        def _view_other_list(self) -> Any:
            return ui.list()

    with pytest.raises(ViewError, match=r"view shop\.order_list is already defined by"):
        build(OrderViews, Twice)

    class Outside(models.Model):
        _inherit = "shop.order"

        @view(id="loose", type="list")
        def _view_loose(self) -> Any:
            return ui.list()

    with pytest.raises(ViewError, match="must be defined in an addon"):
        build(Outside)

    class Mixin(models.AbstractModel):
        _name = "shop.mixin"
        _module = "shop"

        @view(id="mixin_form", type="form")
        def _view_form(self) -> Any:
            return ui.form()

    with pytest.raises(ViewError, match=r"shop\.mixin is abstract"):
        build(Mixin)
