# SPDX-License-Identifier: Apache-2.0
"""The request being handled, reachable as :data:`request` from controllers and model code.

``request`` is a proxy to the :class:`Request` of the current thread (a context variable),
so concurrent requests never see each other. Outside a request, attribute access raises
:class:`RuntimeError` and ``bool(request)`` is ``False``.
"""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from starlette.datastructures import FormData
from starlette.responses import RedirectResponse, Response

from modora.http.errors import BadRequest
from modora.tools import json as fast_json
from modora.tools.i18n import _

if TYPE_CHECKING:
    from starlette.requests import Request as StarletteRequest

    from modora.db import Cursor
    from modora.http.routing import Endpoint
    from modora.http.server import Server
    from modora.orm import Environment, Registry

__all__ = ["Request", "Session", "current_request", "request"]

SESSION_COOKIE = "modora_session"
DATABASE_COOKIE = "modora_db"
CSRF_HEADER = "x-csrf-token"
DATABASE_HEADER = "x-modora-database"


@dataclass(slots=True)
class Session:
    """The login session of a request (cookie authentication)."""

    id: int
    uid: int
    token: str
    csrf_token: str
    context: dict[str, Any] = field(default_factory=dict)


class Request:
    """One HTTP request: the Starlette request, the selected database and, inside the
    transaction, the cursor, user and environment."""

    def __init__(
        self,
        server: Server,
        httprequest: StarletteRequest,
        *,
        db: str | None,
        registry: Registry | None,
        endpoint: Endpoint | None = None,
        body: bytes = b"",
        form: FormData | None = None,
        path_params: dict[str, Any] | None = None,
    ) -> None:
        self.server = server
        self.httprequest = httprequest
        self.db = db
        self.registry = registry
        self.endpoint = endpoint
        self.body = body
        self.form = form
        self.path_params = dict(path_params or {})
        self.cr: Cursor | None = None
        self.uid: int | None = None
        self.session: Session | None = None
        self.api_key_auth = False
        self.api_read_only = False
        """The request uses a read-only API key."""
        self.api_models: frozenset[str] | None = None
        """The models the request's API key may use (``None``: all)."""
        self.context: dict[str, Any] = {}
        self.response_headers: dict[str, str] = {}
        self.queries = 0
        """The database queries run for the request, those of failed attempts included."""
        self._cookies: list[tuple[str, str | None, dict[str, Any]]] = []
        self._json: Any = _UNSET

    # ------------------------------------------------------------ transaction
    def _reset(self) -> None:
        """Forget what a failed attempt set (the transaction is retried)."""
        self.cr = None
        self.uid = None
        self.session = None
        self.api_key_auth = False
        self.api_read_only = False
        self.api_models = None
        self.context = {}
        self.response_headers.clear()
        self._cookies.clear()

    @property
    def env(self) -> Environment:
        """The environment of the request's user (no environment outside a transaction)."""
        from modora.orm import Environment

        if self.cr is None or self.uid is None:
            raise RuntimeError("this request has no database transaction (auth='none' route?)")
        return Environment(self.cr, self.uid, self.context)

    def update_env(self, user: int | None = None, context: dict[str, Any] | None = None) -> None:
        """Change the user or the context of :attr:`env` for the rest of the request."""
        if user is not None:
            self.uid = user
        if context is not None:
            self.context = {**self.context, **context}

    # ------------------------------------------------------------ input
    @property
    def method(self) -> str:
        return self.httprequest.method

    @property
    def path(self) -> str:
        return self.httprequest.url.path

    @property
    def headers(self) -> Any:
        return self.httprequest.headers

    @property
    def query(self) -> Any:
        return self.httprequest.query_params

    @property
    def cookies(self) -> dict[str, str]:
        return self.httprequest.cookies

    @property
    def json(self) -> Any:
        """The parsed JSON body (``None`` when the body is empty)."""
        if self._json is _UNSET:
            if not self.body:
                self._json = None
            else:
                try:
                    self._json = fast_json.loads(self.body)
                except (fast_json.JSONDecodeError, UnicodeDecodeError) as exc:
                    raise BadRequest(_("invalid JSON body: {exc}", exc=exc)) from None
        return self._json

    @property
    def remote_addr(self) -> str | None:
        """The client address (the first ``X-Forwarded-For`` entry in proxy mode)."""
        if self.server.config.proxy_mode:
            forwarded = self.headers.get("x-forwarded-for")
            if forwarded:
                return forwarded.split(",")[0].strip()
        client = self.httprequest.client
        return client.host if client else None

    @property
    def host(self) -> str:
        """The requested host name, without port (``X-Forwarded-Host`` in proxy mode)."""
        return self.server.request_host(self.httprequest)

    @property
    def scheme(self) -> str:
        if self.server.config.proxy_mode:
            forwarded = self.headers.get("x-forwarded-proto")
            if forwarded:
                return forwarded.split(",")[0].strip().lower()
        return self.httprequest.url.scheme

    @property
    def csrf_token(self) -> str | None:
        """The token cookie-authenticated requests send back in ``X-CSRF-Token``."""
        return self.session.csrf_token if self.session else None

    # ------------------------------------------------------------ output
    def set_cookie(
        self,
        key: str,
        value: str,
        *,
        max_age: int | None = None,
        httponly: bool = True,
        samesite: str = "lax",
        path: str = "/",
    ) -> None:
        """Send a cookie with the response (``Secure`` over HTTPS)."""
        options = {
            "max_age": max_age, "httponly": httponly, "samesite": samesite, "path": path,
            "secure": self.scheme == "https",
        }  # fmt: skip
        self._cookies.append((key, value, options))

    def delete_cookie(self, key: str, *, path: str = "/") -> None:
        self._cookies.append((key, None, {"path": path}))

    def _apply(self, response: Response) -> Response:
        for key, value in self.response_headers.items():
            response.headers[key] = value
        for key, value, options in self._cookies:
            if value is None:
                response.delete_cookie(key, path=options["path"])
            else:
                response.set_cookie(key, value, **options)
        return response

    def make_response(
        self,
        content: bytes | str = b"",
        status: int = 200,
        headers: dict[str, str] | None = None,
        media_type: str | None = None,
    ) -> Response:
        return Response(content, status_code=status, headers=headers, media_type=media_type)

    def make_json_response(
        self, data: Any, status: int = 200, headers: dict[str, str] | None = None
    ) -> Response:
        from modora.http.responses import json_response

        return json_response(data, status=status, headers=headers)

    def redirect(self, url: str, status: int = 303) -> Response:
        return RedirectResponse(url, status_code=status)


class _Unset:
    __slots__ = ()


_UNSET: Any = _Unset()

current_request: ContextVar[Request | None] = ContextVar("modora_request", default=None)


class _RequestProxy:
    """Forwards attribute access to the request being handled."""

    __slots__ = ()

    def __getattr__(self, name: str) -> Any:
        value = current_request.get()
        if value is None:
            raise RuntimeError("no HTTP request is being handled")
        return getattr(value, name)

    def __setattr__(self, name: str, value: Any) -> None:
        current = current_request.get()
        if current is None:
            raise RuntimeError("no HTTP request is being handled")
        setattr(current, name, value)

    def __bool__(self) -> bool:
        return current_request.get() is not None

    def __repr__(self) -> str:
        value = current_request.get()
        return f"<request {value.method} {value.path}>" if value else "<request (none)>"


request: Request = _RequestProxy()  # type: ignore[assignment]
"""The request being handled (a proxy; see the module docstring)."""
