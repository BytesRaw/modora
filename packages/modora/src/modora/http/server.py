# SPDX-License-Identifier: Apache-2.0
"""The HTTP server: database selection, authentication and one transaction per request.

:func:`create_app` returns the Starlette application that ``modora run`` serves. For each
request the :class:`Server`:

1. selects the database (``X-Modora-Database`` header, ``?db=``, the ``modora_db``
   cookie, then the configured database or the only one matching ``dbfilter``) and gets its
   registry, rebuilt when another process changed the modules;
2. finds the ``@route`` endpoint among the controllers of the installed modules;
3. reads the body (bounded by ``max_request_size``) and runs the handler in a worker thread,
   because the ORM is synchronous;
4. in that thread, opens a cursor, authenticates the session cookie or the API key, checks the
   CSRF token, calls the handler and encodes its result, then commits. Errors roll back;
   serialization failures and lock timeouts run the whole request again (up to 5 times).

``dbfilter`` is a regular expression a database name must match in full; ``%h`` stands for
the requested host name and ``%d`` for its first label (``^%d$`` serves ``acme.example.com``
from database ``acme``). A host listed with ``modora host add`` uses its database whatever the
filter says, and once one is listed the others are unknown (:mod:`modora.db.hosts`).
"""

from __future__ import annotations

import gc
import hmac
import logging
import os
import random
import re
import threading
import time
import traceback
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

import anyio
import anyio.from_thread
import anyio.to_thread
from sqlalchemy.exc import SQLAlchemyError
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import FormData
from starlette.requests import ClientDisconnect, HTTPConnection
from starlette.requests import Request as StarletteRequest
from starlette.responses import HTMLResponse, PlainTextResponse, Response
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket

from modora import error_log
from modora.bus import BusHubs
from modora.config import Config
from modora.db import Database
from modora.db.errors import ConnectionLost, DatabaseError, is_retryable
from modora.http.errors import (
    BadRequest,
    Forbidden,
    LengthRequired,
    NotFound,
    PayloadTooLarge,
    ServiceUnavailable,
    Unauthorized,
    UnsupportedMediaType,
    describe,
)
from modora.http.request import (
    CSRF_HEADER,
    DATABASE_COOKIE,
    DATABASE_HEADER,
    SESSION_COOKIE,
    Request,
    Session,
    current_request,
)
from modora.http.responses import JSON_TYPE, RawJSON, dumps, json_response
from modora.http.routing import Endpoint, RouteMap
from modora.http.rpc import only_reads
from modora.http.supervisor import CONFIG_ENV, METRICS_ENV, STOPPING_ENV
from modora.metrics import Metrics, count_jobs, render
from modora.modules import (
    DatabaseNewer,
    DatabaseNotInitialized,
    DatabaseOutdated,
    Registries,
    read_signals,
)
from modora.orm import live
from modora.tools import json as fast_json
from modora.tools.i18n import _
from modora.tools.memory import FreeMemory

if TYPE_CHECKING:
    from modora.orm import Registry

__all__ = [
    "CONFIG_ENV",
    "ConfiguredDatabases",
    "DatabaseCatalogue",
    "Server",
    "StaticDatabases",
    "create_app",
]

_logger = logging.getLogger("modora.http")

MAX_RETRIES = 5
THREADS = 40
"""Requests a process handles at a time. One that waits for another service (``cr.outside()``)
does not count."""
METRICS_PATH = "/web/metrics"
PROBE_PATHS = frozenset({"/web/health", "/web/ready", "/web/database/host"})
"""Routes for load balancers and proxies: no database is opened before their handler runs."""
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
ALL_METHODS = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
FORM_TYPES = ("application/x-www-form-urlencoded", "multipart/form-data")
PAGE_POLICY = "frame-ancestors 'self'; base-uri 'self'; object-src 'none'"
"""The ``Content-Security-Policy`` of HTML responses that set none: other sites cannot show
Modora's pages in a frame (and so trick its users into clicking there)."""
_SECRET = re.compile(r"(?<=/)[\w-]{32,}(?=/|$)")
_SWEEP_EVERY = 60.0  # seconds between two looks for databases nobody uses
_LIST_TTL = 5.0  # seconds a listing of databases and hosts is reused
_LIST_LIMIT = 30.0  # and at most, once hosts are listed: a removed one must not answer for long


class DatabaseCatalogue(Protocol):
    """The databases a server may serve."""

    default: str | None
    """The database used when a request names none (if it matches ``dbfilter``)."""

    def names(self) -> list[str]:
        """Names of the available databases."""
        ...

    def hosts(self) -> Mapping[str, str]:
        """The database of each host listed with ``modora host``."""
        ...

    def target(self, name: str) -> str | Database:
        """What :class:`~modora.modules.Registries` needs to open database ``name``."""
        ...


class ConfiguredDatabases:
    """The databases next to the configured ``db_url`` (same folder or same server)."""

    def __init__(self, config: Config) -> None:
        from modora.db.manage import database_name

        self.url = config.db_url
        self.default = database_name(self.url)
        self._lock = threading.Lock()
        self._listed: tuple[float, list[str], Mapping[str, str]] | None = None
        self._refreshing = False

    def names(self) -> list[str]:
        cached = self.cached_names()
        if cached is not None:
            return cached
        return self._refresh()  # the first listing: nothing to serve meanwhile

    def hosts(self) -> Mapping[str, str]:
        """The hosts of the listing :meth:`names` gave (read together, so always asked after)."""
        with self._lock:
            return self._listed[2] if self._listed is not None else {}

    def cached_names(self) -> list[str] | None:
        """The last listing, without touching the database (``None`` before the first one).
        A listing older than the TTL is still returned, and refreshed by a background thread,
        so no request waits for it. Only when hosts are listed and nobody asked for long, one
        request does: a host may have moved to another database since."""
        with self._lock:
            if self._listed is None:
                return None
            stamp, names, hosts = self._listed
            age = time.monotonic() - stamp
            if hosts and age >= _LIST_LIMIT:
                return None
            if age >= _LIST_TTL and not self._refreshing:
                self._refreshing = True
                threading.Thread(target=self._refresh, name="modora-db-list", daemon=True).start()
            return names

    def _refresh(self) -> list[str]:
        from modora.db.hosts import read_served

        try:
            names, hosts = read_served(self.url)
            with self._lock:
                self._listed = (time.monotonic(), names, hosts)
            return names
        finally:
            with self._lock:
                self._refreshing = False

    def target(self, name: str) -> str:
        from modora.db.manage import resolve_url

        return resolve_url(self.url, name)


class StaticDatabases:
    """A fixed set of databases (tests, embedding)."""

    def __init__(
        self,
        databases: Mapping[str, Database],
        default: str | None = None,
        hosts: Mapping[str, str] | None = None,
    ) -> None:
        self.databases = dict(databases)
        self._hosts = dict(hosts or {})
        self.default = default if default is not None else next(iter(self.databases), None)

    def names(self) -> list[str]:
        return list(self.databases)

    def cached_names(self) -> list[str]:
        return list(self.databases)

    def hosts(self) -> Mapping[str, str]:
        return self._hosts

    def target(self, name: str) -> Database:
        return self.databases[name]


class Server:
    """Serves the databases of a catalogue with the controllers of their modules."""

    def __init__(
        self,
        config: Config | None = None,
        *,
        databases: DatabaseCatalogue | None = None,
        registries: Registries | None = None,
    ) -> None:
        self.config = config if config is not None else Config.load()
        self.databases: DatabaseCatalogue = databases or ConfiguredDatabases(self.config)
        self.registries = registries or Registries(
            addons_path=self.config.addons_path,
            data_dir=self.config.data_dir,
            allow_scripts=self.config.allow_scripts,
            pool=self.config.pool(),
            storage=self.config.storage(),
        )
        self.metrics: Metrics | None = None
        if self.config.metrics_token:
            self.metrics = Metrics(os.environ.get(METRICS_ENV))
            self.registries.on_open = self.metrics.watch
            self.registries.on_close = self.metrics.unwatch
        stopping = os.environ.get(STOPPING_ENV)
        self._stopping = Path(stopping) if stopping else None
        self._threads = anyio.CapacityLimiter(THREADS)
        self.debug = "debug" in self.config.dev
        error_log.install()
        self.slow_seconds = max(0, int(self.config.log_slow_ms)) / 1000
        self._lock = threading.Lock()
        self._used: dict[str, float] = {}
        """When each database was asked for last."""
        self._ended = threading.Event()
        self._nodb_routes: RouteMap | None = None
        self.memory = FreeMemory()
        self.bus = BusHubs()
        """The bus hubs feeding the ``/websocket`` connections (:mod:`modora.bus`)."""

    # ------------------------------------------------------------ databases
    def request_host(self, http: HTTPConnection) -> str:
        host = None
        if self.config.proxy_mode:
            host = http.headers.get("x-forwarded-host")
        host = (host or http.headers.get("host") or http.url.hostname or "").split(",")[0]
        return host.strip().rsplit(":", 1)[0].strip("[]").rstrip(".").lower() if host else ""

    @property
    def _by_host(self) -> bool:
        """Whether ``dbfilter`` finds databases by the host's name."""
        pattern = str(self.config.dbfilter)
        return "%h" in pattern or "%d" in pattern

    def allowed_databases(self, host: str, names: list[str] | None = None) -> list[str]:
        """The databases a request for ``host`` may use: the one the host is listed with, else
        ``dbfilter`` applied to ``names`` (by default the catalogue's)."""
        if names is None:
            names = self.databases.names()
        hosts = self.databases.hosts()
        if host in hosts:
            return [hosts[host]] if hosts[host] in names else []
        if hosts and not self._by_host:
            return []
        pattern = str(self.config.dbfilter)
        if self._by_host:
            label = host.split(".", 1)[0]
            pattern = pattern.replace("%h", re.escape(host)).replace("%d", re.escape(label))
        regex = re.compile(pattern)
        return [name for name in names if regex.fullmatch(name)]

    def knows_host(self, domain: str) -> bool:
        """Whether ``domain`` as a whole has a database: listed, or named by ``%h``. A name that
        only ``%d`` finds has none: that looks at the first label, and anybody can point
        ``acme.<their domain>`` here."""
        from modora.db.hosts import normalize_host

        try:
            host = normalize_host(domain)
        except ValueError:
            return False
        try:
            names = self.databases.names()
        except (DatabaseError, SQLAlchemyError) as exc:
            _logger.warning("no answer about a host: %s", exc)
            raise ServiceUnavailable("The database cannot be reached") from None
        pattern = str(self.config.dbfilter)
        if host not in self.databases.hosts() and ("%h" not in pattern or "%d" in pattern):
            return False
        return bool(self.allowed_databases(host, names))

    def _check_host(self, http: HTTPConnection, names: list[str] | None = None) -> None:
        """Where hosts choose databases, one without any gets nothing, not even the pages that
        need no database (:class:`NotFound`)."""
        if names is None:
            names = self.databases.names()
        if (self.databases.hosts() or self._by_host) and not self.allowed_databases(
            self.request_host(http), names
        ):
            raise NotFound("Nothing is served at this address")

    def select_database(self, http: HTTPConnection, names: list[str] | None = None) -> str | None:
        """The database of a request (``None``: no database could be chosen)."""
        allowed = self.allowed_databases(self.request_host(http), names)
        explicit = http.headers.get(DATABASE_HEADER) or http.query_params.get("db")
        if explicit:
            if explicit not in allowed:
                self._check_host(http, names)
                raise NotFound(f"Database {explicit!r} not found")
            return explicit
        remembered = http.cookies.get(DATABASE_COOKIE)
        if remembered and remembered in allowed:
            return remembered
        default = self.databases.default
        if default and default in allowed:
            return default
        return allowed[0] if len(allowed) == 1 else None

    def registry(self, name: str, *, verify: bool = True) -> Registry:
        """The registry of database ``name``: up to date with ``verify`` (one transaction to
        read the registry sequence); otherwise the one built last, which a request checks in
        its own transaction (:meth:`_in_transaction`)."""
        target = self.databases.target(name)
        self._used[name] = time.monotonic()
        if not verify:
            registry = self.registries.peek(target)
            if registry is not None:
                return registry
        try:
            registry = self.registries.get(target)
            if self.metrics is not None:
                self.metrics.serves(name)
            return registry
        except DatabaseNotInitialized:
            raise NotFound(f"Database {name!r} is not initialized") from None
        except DatabaseNewer:
            raise ServiceUnavailable(
                f"Database {name!r} is newer than the server: an administrator has to update "
                "the server",
                headers={"Retry-After": "60"},
            ) from None
        except DatabaseOutdated:
            raise ServiceUnavailable(
                f"Database {name!r} is older than the server: an administrator has to run "
                "`modora module upgrade`",
                headers={"Retry-After": "60"},
            ) from None

    def check_ready(self, http: HTTPConnection) -> None:
        """Raise :class:`ServiceUnavailable` when the server is about to stop or the request's
        database cannot serve: not reachable, not initialized or older than the code. Without a
        chosen database, the database server must answer."""
        if self._stopping is not None and self._stopping.exists():
            raise ServiceUnavailable("This server is stopping")
        try:
            name = self.select_database(http, self.databases.names())
            if name is not None:
                self.registry(name)
        except NotFound as exc:
            raise ServiceUnavailable(exc.message) from None
        except (DatabaseError, SQLAlchemyError) as exc:
            _logger.warning("not ready: %s", exc)
            raise ServiceUnavailable("The database cannot be reached") from None

    def _sweep(self) -> None:
        while not self._ended.wait(_SWEEP_EVERY):
            try:
                self.unload_idle(self.config.db_idle * 60)
            except Exception:
                _logger.exception("unloading idle databases failed")

    def unload_idle(self, seconds: float) -> list[str]:
        """Give back the memory and connections of the databases nobody asked for in ``seconds``
        and has no page open of; returns their names. The one used last stays: a server with one
        database is as fast in the morning as in the evening."""
        now, unloaded = time.monotonic(), []
        used = dict(self._used)
        latest = max(used, key=used.__getitem__, default=None)
        for name, last in used.items():
            if name == latest or now - last < seconds:
                continue
            target = self.databases.target(name)
            registry = self.registries.peek(target)
            if registry is not None and self.bus.busy(registry.database):
                self._used[name] = now
                continue
            self._used.pop(name, None)
            if registry is None:
                continue
            self.bus.forget(registry.database)
            self.registries.discard(target)
            unloaded.append(name)
        if unloaded:
            registry = None
            gc.collect()
            self.memory.after(seconds=FreeMemory.SECONDS)
            _logger.info("unloaded, nobody uses them: %s", ", ".join(unloaded))
        return unloaded

    # ------------------------------------------------------------ routes
    def routes(self, registry: Registry) -> RouteMap:
        """The routes of the modules installed in the registry's database (built once)."""
        routes = registry.cache.get("http.routes")
        if routes is None:
            from modora.modules.discovery import controller_definitions

            with registry.lock:
                routes = registry.cache.get("http.routes")
                if routes is None:
                    classes = [c for m in registry.modules for c in controller_definitions(m)]
                    routes = registry.cache["http.routes"] = RouteMap(classes)
        return routes

    def nodb_routes(self) -> RouteMap:
        """``auth="none"`` routes of ``base`` and ``web`` (the client's pages and files),
        answered when no database is selected."""
        with self._lock:
            if self._nodb_routes is None:
                from modora.modules import ModuleError
                from modora.modules.discovery import controller_definitions

                classes = controller_definitions("base")
                with suppress(ModuleError):  # an installation without the web client
                    classes = classes + controller_definitions("web")
                self._nodb_routes = RouteMap(classes, auth_none_only=True)
            return self._nodb_routes

    # ------------------------------------------------------------ ASGI entry point
    def app(self) -> Starlette:
        """The Starlette application of this server."""

        @asynccontextmanager
        async def lifespan(_app: Starlette) -> AsyncIterator[None]:
            if self.config.db_idle > 0:
                threading.Thread(target=self._sweep, name="modora-idle", daemon=True).start()
            yield
            self._ended.set()
            await run_in_threadpool(error_log.flush)
            if self.metrics is not None:
                self.metrics.close()
            self.memory.close()
            self.bus.close()
            self.registries.close()

        return Starlette(
            routes=[
                WebSocketRoute("/websocket", self.websocket),
                Route("/{path:path}", self.endpoint, methods=ALL_METHODS),
            ],
            lifespan=lifespan,
        )

    async def websocket(self, ws: WebSocket) -> None:
        """``/websocket``: bus notifications (:mod:`modora.http.websocket`)."""
        from modora.http.websocket import serve_websocket

        await serve_websocket(self, ws)

    async def endpoint(self, http: StarletteRequest) -> Response:
        if http.url.path == METRICS_PATH:
            return await run_in_threadpool(self._show_metrics, http)
        if self.metrics is None:
            return (await self._answer(http))[0]
        started = time.perf_counter()
        response, req = await self._answer(http)
        endpoint = req.endpoint if req is not None else None
        # the route's pattern; what matches no route counts together, whatever its address
        self.metrics.request(
            http.method, endpoint.paths[0] if endpoint is not None else "", response.status_code,
            time.perf_counter() - started, req.queries if req is not None else 0,
        )  # fmt: skip
        return response

    def _show_metrics(self, http: StarletteRequest) -> Response:
        """``/web/metrics`` for who knows the token (:mod:`modora.metrics`)."""
        if self.metrics is None:
            return PlainTextResponse("404 Not Found\n", 404)
        sent = http.headers.get("authorization", "").encode()
        if not hmac.compare_digest(sent, f"Bearer {self.config.metrics_token}".encode()):
            return PlainTextResponse(
                "401 Unauthorized\n", 401, headers={"WWW-Authenticate": "Bearer"}
            )
        numbers = self.metrics.collect()
        for name in self.metrics.databases():
            try:
                self._count_jobs(numbers, name)
            except (DatabaseError, SQLAlchemyError) as exc:  # the other numbers matter more now
                _logger.warning("the jobs of %s are not in the metrics: %s", name, exc)
        return PlainTextResponse(render(numbers), media_type="text/plain; version=0.0.4")

    def _count_jobs(self, numbers: dict[tuple[str, ...], list[float]], name: str) -> None:
        target = self.databases.target(name)
        registry = self.registries.peek(target)
        if registry is not None:
            count_jobs(numbers, registry.database)
            return
        # only another process serves it so far: one connection, closed again
        database = Database(target, pool_size=1) if isinstance(target, str) else target
        try:
            count_jobs(numbers, database)
        finally:
            if database is not target:
                database.dispose()

    async def _answer(self, http: StarletteRequest) -> tuple[Response, Request | None]:
        """The answer to a request and, when it had a route, the request."""
        endpoint: Endpoint | None = None
        try:
            resolved = self._resolve_known(http)  # no thread hop when everything is known
            if resolved is None:
                resolved = await run_in_threadpool(self._resolve, http)
            db, registry, endpoint, path_params = resolved
            body, form = await self._read_input(http, endpoint)
        except ClientDisconnect:  # a phone without network: nothing failed here, nobody reads this
            _logger.info(
                "%s %s: the client left while sending", http.method, shown_path(http.url.path)
            )
            return Response(status_code=400), None
        except Exception as exc:
            return self._error_response(exc, endpoint, http), None
        try:
            req = Request(
                self, http, db=db, registry=registry, endpoint=endpoint, body=body, form=form,
                path_params=path_params,
            )  # fmt: skip
            response = await anyio.to_thread.run_sync(self.handle, req, limiter=self._threads)
            return response, req
        finally:
            if form is not None:
                await form.close()

    def _resolve_known(
        self, http: StarletteRequest
    ) -> tuple[str | None, Registry | None, Endpoint, dict[str, Any]] | None:
        """:meth:`_resolve` from what is already in memory (the database listing, a built
        registry and its routes), so the event loop can do it without a thread; ``None`` when
        that is not enough and :meth:`_resolve` must run in a worker thread."""
        if http.url.path in PROBE_PATHS:
            return None
        cached_names = getattr(self.databases, "cached_names", None)
        names = cached_names() if cached_names is not None else None
        if names is None:
            return None
        db = self.select_database(http, names)
        if db is None:
            return None
        registry = self.registries.peek(self.databases.target(db))
        self._used[db] = time.monotonic()
        routes = registry.cache.get("http.routes") if registry is not None else None
        if routes is None:
            return None
        try:
            endpoint, params = routes.match(http.url.path, http.method)
        except NotFound:
            return None  # a module installed elsewhere may serve it: let _resolve check
        if endpoint.auth == "none":
            return None  # served without a transaction: _resolve checks the registry
        return db, registry, endpoint, params

    def _resolve(
        self, http: StarletteRequest
    ) -> tuple[str | None, Registry | None, Endpoint, dict[str, Any]]:
        if http.url.path in PROBE_PATHS:  # answered whatever the state of the databases
            endpoint, params = self.nodb_routes().match(http.url.path, http.method)
            return None, None, endpoint, params
        self._check_host(http)
        db = self.select_database(http)
        # the registry built last: requests that run a transaction check its sequence there,
        # so they need no transaction of their own for it (see _in_transaction)
        registry = self.registry(db, verify=False) if db else None
        routes = self.routes(registry) if registry is not None else self.nodb_routes()
        try:
            endpoint, params = routes.match(http.url.path, http.method)
        except NotFound:
            if registry is None and self.databases.names():
                raise NotFound(
                    "No database selected: send the X-Modora-Database header or ?db=<name>"
                ) from None
            if registry is None:
                raise
            # a module installed by another process may serve this path: check the registry
            current = self.registry(db)  # type: ignore[arg-type]
            if current is registry:
                raise
            registry = current
            endpoint, params = self.routes(registry).match(http.url.path, http.method)
        if endpoint.auth == "none" and registry is not None:
            current = self.registry(db)  # type: ignore[arg-type]  # no transaction: check now
            if current is not registry:
                registry = current
                endpoint, params = self.routes(registry).match(http.url.path, http.method)
        return db, registry, endpoint, params

    async def _read_input(
        self, http: StarletteRequest, endpoint: Endpoint
    ) -> tuple[bytes, FormData | None]:
        limit = int(self.config.max_request_size)
        length = http.headers.get("content-length")
        if length is not None:
            try:
                if int(length) > limit:
                    raise PayloadTooLarge()
            except ValueError:
                raise BadRequest(_("invalid Content-Length")) from None
        content_type = http.headers.get("content-type", "").split(";")[0].strip().lower()
        if endpoint.type == "http" and content_type in FORM_TYPES and http.method != "GET":
            if length is None:
                raise LengthRequired()
            return b"", await http.form()
        chunks: list[bytes] = []
        size = 0
        async for chunk in http.stream():
            size += len(chunk)
            if size > limit:
                raise PayloadTooLarge()
            chunks.append(chunk)
        body = b"".join(chunks)
        if (
            endpoint.type == "json"
            and body
            and not (content_type == JSON_TYPE or content_type.endswith("+json"))
        ):
            raise UnsupportedMediaType("JSON routes take an application/json body")
        return body, None

    # ------------------------------------------------------------ in the worker thread
    def _outside(self, waits: bool) -> None:
        """The request of this thread waits for another service, or goes on: another request
        may run meanwhile."""

        def change() -> None:
            self._threads.total_tokens += 1 if waits else -1

        with suppress(RuntimeError):  # called without the event loop (a program, a test)
            anyio.from_thread.run_sync(change)

    def handle(self, req: Request) -> Response:
        """Run the endpoint of ``req`` (in a worker thread) and build the response."""
        endpoint = req.endpoint
        assert endpoint is not None
        token = current_request.set(req)
        started = time.monotonic()
        response: Response | None = None
        try:
            if endpoint.auth == "none" or req.registry is None:
                result = endpoint.call(self._arguments(req))
                response = self._finish(req, endpoint, result)
            else:
                response = self._in_transaction(req, endpoint)
            return response
        except Exception as exc:
            response = self._error_response(exc, endpoint, req.httprequest)
            return response
        finally:
            elapsed = time.monotonic() - started
            if self.slow_seconds and elapsed >= self.slow_seconds:
                _logger.warning(
                    "%s %s: slow request, %.0f ms (status %s)", req.method, shown_path(req.path),
                    elapsed * 1000, response.status_code if response is not None else "-",
                )  # fmt: skip
            current_request.reset(token)
            size = len(req.body or b"") + len(getattr(response, "body", b"") or b"")
            self.memory.after(size=size, seconds=elapsed)

    def _in_transaction(self, req: Request, endpoint: Endpoint) -> Response:
        registry = req.registry
        assert registry is not None
        attempt = refreshes = lost = 0
        while True:
            delay = 0.0
            # On SQLite a transaction that read before somebody else committed cannot write any
            # more: the next attempts wait for their turn to write first, and so cannot lose again
            cr = registry.cursor(immediate=attempt > 0)
            try:
                try:
                    signals = read_signals(cr)
                except ConnectionLost:
                    if lost >= 2:
                        raise
                    lost += 1  # nothing was done yet: run the request on a new connection
                    req._reset()
                    continue
                if signals.get(1, 0) != registry.sequence and refreshes < 3:
                    refreshes += 1
                    # another process installed, upgraded or removed modules: rebuild the
                    # registry and route the request again on it (no retry is used up)
                    registry, endpoint = self._refresh(req)
                    continue
                if live.stale(registry, signals):
                    live.sync(registry, cr)  # another process changed custom fields or hooks
                req.cr = cr
                cr.releasable, cr.on_outside = True, self._outside
                # the page asking: it is not told of its own changes (modora.orm.events)
                cr.client = (req.httprequest.headers.get("x-modora-client") or "")[:64] or None
                self._authenticate(req, endpoint)
                if req.api_read_only and req.method not in SAFE_METHODS:
                    handler = getattr(endpoint.controller, endpoint.name, None)
                    if not getattr(handler, "_api_scoped", False):
                        raise Forbidden(_("This API key may only read."))
                result = endpoint.call(self._arguments(req))
                response = self._finish(req, endpoint, result)
                cr.commit()
                return response
            except Exception as exc:
                # (what was committed before a call to another service is not done twice)
                if not is_retryable(exc) or attempt >= MAX_RETRIES or cr.checkpoints:
                    raise
                attempt += 1
                delay = random.uniform(0, min(0.05 * 2**attempt, 1.0))
                _logger.info(
                    "%s %s: %s, retry %d in %.2fs",
                    req.method, req.path, type(exc).__name__, attempt, delay,
                )  # fmt: skip
                req._reset()
            finally:
                req.queries += cr.query_count
                cr.close()
            time.sleep(delay)

    def _refresh(self, req: Request) -> tuple[Registry, Endpoint]:
        """Rebuild the registry of ``req`` (found stale) and match its route again."""
        assert req.db is not None
        registry = self.registry(req.db)
        endpoint, params = self.routes(registry).match(req.httprequest.url.path, req.method)
        req.registry, req.endpoint, req.path_params = registry, endpoint, dict(params)
        return registry, endpoint

    def _arguments(self, req: Request) -> dict[str, Any]:
        arguments: dict[str, Any] = {}
        endpoint = req.endpoint
        assert endpoint is not None
        if endpoint.type == "json":
            data = req.json  # an object's keys become arguments; handlers see any body in req.json
            if isinstance(data, dict):
                arguments.update(data)
        elif req.form is not None:
            arguments.update(
                {key: values[0] if len(values) == 1 else values for key, values in _multi(req.form)}
            )
        arguments.update(req.query.items())
        arguments.update(req.path_params)
        return arguments

    def _authenticate(self, req: Request, endpoint: Endpoint) -> None:
        """Set the user, session and context of ``req`` from its API key or session cookie."""
        from modora.addons.base.models.sys_session import csrf_token, user_credential
        from modora.orm import SUPERUSER_ID, Environment

        cr = req.cr
        assert cr is not None
        root = Environment(cr, SUPERUSER_ID, {}, su=True)
        credential = None
        authorization = req.headers.get("authorization", "")
        scheme, _space, secret = authorization.partition(" ")
        if authorization and scheme.lower() == "bearer":
            try:
                credential = root["sys.api_key"]._credential(secret.strip())
            except Exception as exc:
                raise Unauthorized("Invalid API key") from exc
            req.api_key_auth = True
            req.api_read_only = credential.read_only
            req.api_models = credential.models
        elif endpoint.auth == "bearer":
            raise Unauthorized("This endpoint needs an API key (Authorization: Bearer <key>)")
        else:
            token = req.cookies.get(SESSION_COOKIE)
            credential = root["sys.session"]._credential(token) if token else None
            if credential is not None:
                assert token is not None
                assert credential.session_id is not None
                req.session = Session(
                    credential.session_id, credential.uid, token, csrf_token(token),
                    dict(credential.context),
                )  # fmt: skip
                if endpoint.csrf and req.method not in SAFE_METHODS:
                    sent = req.headers.get(CSRF_HEADER)
                    if sent is None and req.form is not None:
                        value = req.form.get("csrf_token")
                        sent = value if isinstance(value, str) else None
                    if not sent or not hmac.compare_digest(sent, req.session.csrf_token):
                        raise Forbidden(_("Missing or invalid CSRF token (X-CSRF-Token header)"))
        if credential is None:
            if endpoint.auth != "public":
                raise Unauthorized()
            credential = user_credential(root, self._public_uid(root))
        req.uid = credential.uid
        credential.seed(root)
        req.context = {"lang": credential.lang, "tz": credential.tz}
        if req.session is not None:
            req.context.update(req.session.context)
            req.context["session_id"] = req.session.id

    def _public_uid(self, root: Any) -> int:
        registry = root.registry
        uid = registry.cache.get("http.public_uid")
        if uid is None:
            public = root.ref("base.user_public", raise_if_not_found=False)
            if not public:
                raise Unauthorized()
            uid = registry.cache["http.public_uid"] = public.id
        return uid

    def _finish(self, req: Request, endpoint: Endpoint, result: Any) -> Response:
        if isinstance(result, Response):
            response = result
        elif endpoint.type == "json" or isinstance(result, RawJSON | dict | list):
            response = Response(dumps(result), media_type=JSON_TYPE)
        elif result is None:
            response = Response(status_code=204)
        elif isinstance(result, str):
            response = HTMLResponse(result)
        elif isinstance(result, bytes):
            response = Response(result, media_type="application/octet-stream")
        else:
            raise TypeError(f"{endpoint!r} returned {type(result).__name__}, not a response")
        return _secured(req._apply(response))

    def _error_response(
        self, exc: BaseException, endpoint: Endpoint | None, http: StarletteRequest
    ) -> Response:
        info = describe(exc)
        if not info.expected:
            _logger.error(
                "%s %s failed", http.method, shown_path(http.url.path), exc_info=(type(exc), exc, exc.__traceback__)
            )  # fmt: skip
        else:  # refused requests are worth a line: they are what users run into
            path = shown_path(http.url.path)
            _logger.info("%s %s: %s %s: %s", http.method, path, info.status, info.type,
                         str(info.message).replace(http.url.path, path))  # fmt: skip
        wants_json = endpoint is None or endpoint.type == "json"
        if endpoint is None:
            accept = http.headers.get("accept", "")
            wants_json = "html" not in accept or JSON_TYPE in accept
        headers = dict(info.headers)
        if wants_json:
            error: dict[str, Any] = {
                "type": info.type,
                "message": info.message,
                "status": info.status,
            }
            if info.data is not None:
                error["data"] = info.data
            if self.debug and not info.expected:
                error["debug"] = "".join(traceback.format_exception(exc))
            return json_response({"error": error}, status=info.status, headers=headers)
        return PlainTextResponse(f"{info.status} {info.message}", info.status, headers=headers)


def _secured(response: Response) -> Response:
    """Add the security headers a handler did not set itself."""
    headers = response.headers
    headers.setdefault("X-Content-Type-Options", "nosniff")
    if headers.get("content-type", "").startswith("text/html"):
        headers.setdefault("Content-Security-Policy", PAGE_POLICY)
    return response


def shown_path(path: str) -> str:
    """The path of a request for the log. A long random part is the key of a page (a private
    link, a form): who reads the log must not be able to open it."""
    return _SECRET.sub(lambda match: f"{match[0][:4]}…", path)


def _multi(form: FormData) -> list[tuple[str, list[Any]]]:
    grouped: dict[str, list[Any]] = {}
    for key, value in form.multi_items():
        grouped.setdefault(key, []).append(value)
    return list(grouped.items())


def create_app(config: Config | None = None, *, server: Server | None = None) -> Starlette:
    """The ASGI application. Without arguments the configuration comes from ``modora run``
    (the ``MODORA_SERVER_CONFIG`` environment variable) or, failing that, is loaded as usual
    (``MODORA_*`` variables and ``modora.conf``)."""
    if server is None:
        if config is None:
            raw = os.environ.get(CONFIG_ENV)
            config = Config.load(fast_json.loads(raw)) if raw else Config.load()
            from modora.log import setup_logging

            setup_logging(config)  # a worker process of `modora run`: log like the CLI
        server = Server(config)
    return server.app()


def check_api_scope(model: str, method: str | None = None, *, write: bool | None = None,
                    function: Any = None) -> None:  # fmt: skip
    """Refuse (:class:`Forbidden`) what the current request's API key may not do: use a model
    outside its allowed models, or, for a read-only key, write (``write=True``, or a method
    that does not only read, :func:`modora.http.rpc.only_reads`)."""
    req = current_request.get()
    if req is None or not req.api_key_auth:
        return
    if req.api_models is not None and model not in req.api_models:
        raise Forbidden(_("This API key may not use {model}.", model=model))
    if not req.api_read_only:
        return
    if write is None:
        write = not only_reads(function, method or "")
    if write:
        raise Forbidden(_("This API key may only read."))
