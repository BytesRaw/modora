# SPDX-License-Identifier: Apache-2.0
"""HTTP layer: the Starlette application, ``@route`` controllers and the current request.

See :mod:`modora.http.server` for the request lifecycle and :mod:`modora.http.routing` for
controllers.
"""

from modora.http.errors import (
    BadRequest,
    Conflict,
    Forbidden,
    HTTPError,
    MethodNotAllowed,
    NotFound,
    PayloadTooLarge,
    TooManyRequests,
    Unauthorized,
)
from modora.http.request import Request, Session, request
from modora.http.responses import RawJSON, json_response
from modora.http.routing import Controller, api_scoped, route
from modora.http.server import (
    ConfiguredDatabases,
    Server,
    StaticDatabases,
    check_api_scope,
    create_app,
)

__all__ = [
    "BadRequest",
    "ConfiguredDatabases",
    "Conflict",
    "Controller",
    "Forbidden",
    "HTTPError",
    "MethodNotAllowed",
    "NotFound",
    "PayloadTooLarge",
    "RawJSON",
    "Request",
    "Server",
    "Session",
    "StaticDatabases",
    "TooManyRequests",
    "Unauthorized",
    "api_scoped",
    "check_api_scope",
    "create_app",
    "json_response",
    "request",
    "route",
]
