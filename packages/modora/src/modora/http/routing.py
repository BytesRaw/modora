# SPDX-License-Identifier: Apache-2.0
"""``@route`` controllers.

A controller is a :class:`Controller` subclass defined at module level in an addon package;
its ``@route`` methods answer HTTP requests for the databases where that addon is installed::

    from modora.http import Controller, request, route

    class Orders(Controller):
        @route("/shop/orders/{state}", type="json", auth="user", methods=["GET"])
        def orders(self, state: str, limit: int = 80):
            return request.env["shop.order"].search_read([("state", "=", state)], ["name"])

Another module extends a controller by subclassing it. An override without ``@route``
keeps the route of the method it overrides, and ``@route(...)`` on an override changes only
the options it gives (paths given replace the inherited ones)::

    class OrdersWithTotals(Orders):
        def orders(self, state: str, limit: int = 80):
            result = super().orders(state, limit)
            ...

For each database, the controllers of its installed modules are composed like models: the
subclasses of one controller (from several modules) become one class whose method resolution
follows the module order, so ``super()`` goes through every extension.

Route options:

* ``type``: ``"json"`` (JSON in and out; the default) or ``"http"`` (form or query
  parameters in, any response out);
* ``auth``: ``"user"`` (a session or an API key), ``"bearer"`` (an API key only),
  ``"public"`` (anonymous visitors act as the public user) or ``"none"`` (no database:
  health checks and the database list);
* ``methods``: allowed HTTP methods (default: ``POST`` for JSON, ``GET``/``HEAD``/``POST`` for
  HTTP routes);
* ``csrf``: whether cookie-authenticated requests with an unsafe method need the CSRF token
  (default ``True``).

Handlers receive the path parameters, the query parameters, and (JSON routes) the keys of the
JSON body object, or (HTTP routes) the form fields, as keyword arguments: only those their
signature accepts, unless it takes ``**kwargs``. Path parameters win over query parameters,
which win over body keys. ``request.json`` holds the whole body.
"""

from __future__ import annotations

import inspect
import itertools
import logging
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, ClassVar, Literal

from starlette.convertors import Convertor, PathConvertor
from starlette.routing import compile_path

from modora.http.errors import BadRequest, MethodNotAllowed, NotFound
from modora.tools.i18n import _

__all__ = [
    "Controller",
    "Endpoint",
    "RouteMap",
    "RouteSpec",
    "api_scoped",
    "compose_controllers",
    "route",
]

_logger = logging.getLogger(__name__)

RouteType = Literal["json", "http"]


def api_scoped(method: Callable[..., Any]) -> Callable[..., Any]:
    """Mark a route handler that checks API key scopes itself (with
    :func:`modora.http.check_api_scope`): a read-only key may then call it with an unsafe
    method (``POST``…), which the server otherwise refuses."""
    method._api_scoped = True  # type: ignore[attr-defined]
    return method


_Dynamic = tuple[re.Pattern[str], dict[str, Convertor[Any]], dict[str, "Endpoint"]]
AuthType = Literal["user", "bearer", "public", "none"]
_TYPES = ("json", "http")
_AUTHS = ("user", "bearer", "public", "none")
_METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}


@dataclass(frozen=True, slots=True)
class RouteSpec:
    """Options given to one ``@route`` decorator (``None``: not given, inherited)."""

    paths: tuple[str, ...] | None = None
    type: RouteType | None = None
    auth: AuthType | None = None
    methods: tuple[str, ...] | None = None
    csrf: bool | None = None

    def merge(self, other: RouteSpec) -> RouteSpec:
        """These options overridden by the options ``other`` gives."""
        changes = {
            name: getattr(other, name)
            for name in ("paths", "type", "auth", "methods", "csrf")
            if getattr(other, name) is not None
        }
        return replace(self, **changes)


def route(
    path: str | Sequence[str] | None = None,
    *,
    type: RouteType | None = None,
    auth: AuthType | None = None,
    methods: Iterable[str] | None = None,
    csrf: bool | None = None,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Expose a controller method at ``path`` (Starlette path syntax: ``/x/{id:int}``)."""
    paths = (path,) if isinstance(path, str) else (tuple(path) if path is not None else None)
    for item in paths or ():
        if not item.startswith("/"):
            raise ValueError(f"route paths start with '/': {item!r}")
    if type is not None and type not in _TYPES:
        raise ValueError(f"route type must be one of {_TYPES}, got {type!r}")
    if auth is not None and auth not in _AUTHS:
        raise ValueError(f"route auth must be one of {_AUTHS}, got {auth!r}")
    verbs = tuple(sorted({m.upper() for m in methods})) if methods is not None else None
    if verbs and set(verbs) - _METHODS:
        raise ValueError(f"unknown HTTP method(s): {sorted(set(verbs) - _METHODS)}")
    spec = RouteSpec(paths, type, auth, verbs, csrf)

    def decorate(func: Callable[..., Any]) -> Callable[..., Any]:
        func._route = spec  # type: ignore[attr-defined]
        return func

    return decorate


_definition_counter = itertools.count()


class Controller:
    """Base class of HTTP controllers. One instance per database serves every request, so
    controllers keep no per-request state on ``self`` (use ``request``)."""

    _definition_index: ClassVar[int] = 0

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        cls._definition_index = next(_definition_counter)


@dataclass(frozen=True, slots=True)
class Endpoint:
    """A routed method of a composed controller."""

    controller: Controller
    name: str
    paths: tuple[str, ...]
    type: RouteType
    auth: AuthType
    methods: frozenset[str]
    csrf: bool
    params: frozenset[str] | None
    """Keyword arguments the method accepts (``None``: any, it takes ``**kwargs``)."""
    required: frozenset[str]

    @property
    def func(self) -> Callable[..., Any]:
        return getattr(self.controller, self.name)

    def call(self, arguments: Mapping[str, Any]) -> Any:
        """Call the method with the ``arguments`` its signature accepts."""
        if self.params is None:
            kwargs = dict(arguments)
        else:
            kwargs = {key: value for key, value in arguments.items() if key in self.params}
        missing = sorted(self.required - set(kwargs))
        if missing:
            raise BadRequest(_("missing parameter(s): {missing}", missing=", ".join(missing)))
        return self.func(**kwargs)

    def __repr__(self) -> str:
        return f"<Endpoint {type(self.controller).__name__}.{self.name} {list(self.paths)}>"


def _signature(func: Callable[..., Any]) -> tuple[frozenset[str] | None, frozenset[str]]:
    params: set[str] = set()
    required: set[str] = set()
    for parameter in inspect.signature(func).parameters.values():
        if parameter.kind is parameter.VAR_KEYWORD:
            return None, frozenset(required)
        if parameter.kind in (parameter.POSITIONAL_OR_KEYWORD, parameter.KEYWORD_ONLY):
            params.add(parameter.name)
            if parameter.default is parameter.empty:
                required.add(parameter.name)
    return frozenset(params), frozenset(required)


def _method_names(cls: type) -> list[str]:
    """Attribute names of ``cls`` in definition order, base classes first (path patterns
    are tried in this order)."""
    names: dict[str, None] = {}
    for klass in reversed(cls.__mro__):
        names.update(dict.fromkeys(klass.__dict__))
    return list(names)


def _route_spec(cls: type, name: str) -> RouteSpec | None:
    """The options of method ``name`` of ``cls``: its ``@route`` decorations along the MRO,
    base classes first, merged."""
    spec: RouteSpec | None = None
    for klass in reversed(cls.__mro__):
        attr = klass.__dict__.get(name)
        decorated = getattr(attr, "_route", None)
        if isinstance(decorated, RouteSpec):
            spec = decorated if spec is None else spec.merge(decorated)
    return spec


def compose_controllers(classes: Sequence[type[Controller]]) -> list[type[Controller]]:
    """One class per controller family: the subclasses of a controller found in
    ``classes`` (in module order) are combined, later modules first in the MRO."""
    ordered = list(dict.fromkeys(classes))
    leaves = [c for c in ordered if not any(o is not c and issubclass(o, c) for o in ordered)]
    families: list[tuple[set[type], list[type[Controller]]]] = []
    for leaf in leaves:
        roots = {
            c for c in ordered
            if issubclass(leaf, c) and not any(o is not c and issubclass(c, o) for o in ordered)
        }  # fmt: skip
        joined = [family for family in families if family[0] & roots]
        for family in joined:
            families.remove(family)
            roots |= family[0]
        members = [m for family in joined for m in family[1]] + [leaf]
        families.append((roots, sorted(members, key=ordered.index)))
    result: list[type[Controller]] = []
    for _roots, members in sorted(families, key=lambda f: ordered.index(f[1][0])):
        if len(members) == 1:
            result.append(members[0])
        else:
            bases = tuple(reversed(members))
            result.append(type(members[-1].__name__, bases, {"__module__": bases[0].__module__}))
    return result


def _match_order(item: tuple[str, _Dynamic]) -> tuple[int, int]:
    """Paths with parameters match in order of definition, except that catch-all ``{x:path}``
    paths come last, the longest fixed prefix first: ``/web/{path:path}`` never hides
    ``/web/content/{id:int}`` or ``/web/static/{addon}/{path:path}``."""
    path_format, (_regex, convertors, _methods) = item
    if not any(isinstance(convertor, PathConvertor) for convertor in convertors.values()):
        return (0, 0)
    return (1, -len(path_format.split("{", 1)[0]))


class RouteMap:
    """The routes of one database (or of the server without database), by path and method."""

    def __init__(self, controllers: Sequence[type[Controller]], *, auth_none_only: bool = False):
        static: dict[str, dict[str, Endpoint]] = {}
        dynamic: dict[str, _Dynamic] = {}
        self.endpoints: list[Endpoint] = []
        for cls in compose_controllers(controllers):
            instance = cls()
            for name in _method_names(cls):
                if name.startswith("_"):
                    continue
                spec = _route_spec(cls, name)
                if spec is None or not spec.paths:
                    continue
                kind: RouteType = spec.type or "json"
                auth: AuthType = spec.auth or "user"
                if auth_none_only and auth != "none":
                    continue
                default_methods = ("POST",) if kind == "json" else ("GET", "HEAD", "POST")
                methods = frozenset(spec.methods or default_methods)
                if "GET" in methods:
                    methods |= {"HEAD"}
                params, required = _signature(getattr(instance, name))
                endpoint = Endpoint(
                    instance, name, spec.paths, kind, auth, methods,
                    True if spec.csrf is None else spec.csrf, params, required,
                )  # fmt: skip
                self.endpoints.append(endpoint)
                for path in spec.paths:
                    regex, path_format, convertors = compile_path(path)
                    if convertors:
                        entry = dynamic.setdefault(path_format, (regex, convertors, {}))
                        target = entry[2]
                    else:
                        target = static.setdefault(path, {})
                    for method in methods:
                        if method in target and target[method] is not endpoint:
                            _logger.debug("route %s %s: %r replaces %r", method, path,
                                          endpoint, target[method])  # fmt: skip
                        target[method] = endpoint
        self._static = static
        self._dynamic = [entry for _format, entry in sorted(dynamic.items(), key=_match_order)]

    def match(self, path: str, method: str) -> tuple[Endpoint, dict[str, Any]]:
        """The endpoint answering ``method path`` and the path parameters; raises
        :class:`NotFound` or :class:`MethodNotAllowed`."""
        method = method.upper()
        allowed: set[str] = set()
        by_method = self._static.get(path)
        if by_method is not None:
            if method in by_method:
                return by_method[method], {}
            allowed.update(by_method)
        for regex, convertors, methods in self._dynamic:
            found = regex.match(path)
            if found is None:
                continue
            if method not in methods:
                allowed.update(methods)
                continue
            params = {
                key: convertors[key].convert(value) for key, value in found.groupdict().items()
            }
            return methods[method], params
        if allowed:
            raise MethodNotAllowed(allowed)
        raise NotFound(f"No route for {path}")

    def __len__(self) -> int:
        return len(self.endpoints)
