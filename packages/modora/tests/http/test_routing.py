# SPDX-License-Identifier: Apache-2.0
"""P5.3: ``@route`` controllers, their inheritance and the route map (no database)."""

import pytest

from modora.http import Controller, route
from modora.http.errors import BadRequest, MethodNotAllowed, NotFound
from modora.http.routing import RouteMap, compose_controllers


class Base(Controller):
    @route("/items", type="json", auth="user")
    def items(self, limit=10):
        return ["base", limit]

    @route("/items/{item_id:int}", type="http", auth="public", methods=["GET"])
    def item(self, item_id):
        return f"item {item_id}"

    @route("/items/{name}", type="json", methods=["GET"])
    def by_name(self, name):
        return name

    @route("/items/special", type="json", methods=["GET"])
    def special(self):
        return "special"

    def helper(self):
        return "not routed"


class Override(Base):
    def items(self, limit=10):  # no decorator: keeps the route
        return ["override", *super().items(limit)]

    @route(auth="public")  # changes one option only
    def item(self, item_id):
        return super().item(item_id).upper()


class Sibling(Base):
    @route("/items/{item_id:int}/again", type="http", methods=["GET"])
    def item(self, item_id):
        return "sibling " + super().item(item_id)


def test_route_options_and_defaults():
    routes = RouteMap([Base])
    endpoint, params = routes.match("/items", "POST")
    assert (endpoint.type, endpoint.auth, endpoint.methods, endpoint.csrf) == (
        "json", "user", frozenset({"POST"}), True,
    )  # fmt: skip
    assert params == {}
    endpoint, params = routes.match("/items/42", "GET")
    assert params == {"item_id": 42}  # converted by the path convertor
    assert endpoint.methods == {"GET", "HEAD"}
    assert routes.match("/items/42", "HEAD")[0] is endpoint
    assert endpoint.call(params) == "item 42"
    # static paths win over parameters; parameters match in definition order
    assert routes.match("/items/special", "GET")[0].name == "special"
    assert routes.match("/items/abc", "GET")[1] == {"name": "abc"}
    assert len(routes) == 4  # helper() has no route


def test_errors():
    routes = RouteMap([Base])
    with pytest.raises(NotFound):
        routes.match("/nothing", "GET")
    with pytest.raises(MethodNotAllowed) as info:
        routes.match("/items", "GET")
    assert info.value.headers["Allow"] == "POST"
    endpoint, _ = routes.match("/items", "POST")
    assert endpoint.call({"limit": 3, "unknown": 1}) == ["base", 3]  # extra keys are dropped
    endpoint, _ = routes.match("/items/abc", "GET")
    with pytest.raises(BadRequest, match="missing parameter"):
        endpoint.call({})


def test_inheritance_keeps_and_merges_routes():
    routes = RouteMap([Base, Override])
    endpoint, _ = routes.match("/items", "POST")
    assert type(endpoint.controller) is Override
    assert endpoint.call({}) == ["override", "base", 10]
    item, params = routes.match("/items/7", "GET")
    assert (item.auth, item.type, item.methods) == ("public", "http", {"GET", "HEAD"})
    assert item.call(params) == "ITEM 7"


def test_sibling_extensions_are_composed_in_module_order():
    composed = compose_controllers([Base, Override, Sibling])
    assert len(composed) == 1
    cls = composed[0]
    assert cls.__mro__[1:4] == (Sibling, Override, Base)
    routes = RouteMap([Base, Override, Sibling])
    # Sibling's paths replace the inherited ones, its other options merge with Override's
    endpoint, params = routes.match("/items/7/again", "GET")
    assert endpoint.auth == "public"
    assert endpoint.call(params) == "sibling ITEM 7"
    assert routes.match("/items/7", "GET")[0].name == "by_name"  # the old path is gone
    assert routes.match("/items", "POST")[0].call({}) == ["override", "base", 10]


def test_unrelated_controllers_stay_apart():
    class Other(Controller):
        @route("/other", auth="none", methods=["GET"])
        def other(self):
            return "other"

    assert compose_controllers([Base, Other]) == [Base, Other]
    routes = RouteMap([Base, Other], auth_none_only=True)
    assert routes.match("/other", "GET")[0].auth == "none"
    with pytest.raises(NotFound):
        routes.match("/items", "POST")


def test_invalid_routes():
    with pytest.raises(ValueError, match="start with '/'"):
        route("items")
    with pytest.raises(ValueError, match="route type"):
        route("/x", type="xml")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="route auth"):
        route("/x", auth="anyone")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="unknown HTTP method"):
        route("/x", methods=["FETCH"])


def test_catch_all_paths_match_last():
    class Client(Controller):
        @route("/app/{rest:path}", type="http", methods=["GET"])
        def page(self, rest):
            return rest

        @route("/app/files/{name:path}", type="http", methods=["GET"])
        def files(self, name):
            return name

        @route("/app/{item_id:int}/info", type="http", methods=["GET"])
        def info(self, item_id):
            return item_id

    routes = RouteMap([Client])
    # defined first, the catch-all still yields to narrower paths
    assert routes.match("/app/7/info", "GET")[0].name == "info"
    assert routes.match("/app/files/a/b.txt", "GET")[1] == {"name": "a/b.txt"}
    assert routes.match("/app/contacts/7", "GET")[1] == {"rest": "contacts/7"}
