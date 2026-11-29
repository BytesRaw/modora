# SPDX-License-Identifier: Apache-2.0
"""Routes of the web client.

* ``GET /web`` and ``GET /web/<client address>``: the single-page client
  (``static/dist/index.html`` of this addon, built from ``frontend/``). Client addresses are
  ``/web/<action>[/<id>|/new][/<action>[/<id>|/new]…]``, the actions opened in turn (their
  ``path``, or ``action-<id>``), so the breadcrumbs survive a reload (ARCHITECTURE §10);
  addresses that start with a reserved segment (:data:`RESERVED_PATHS`) are not served;
* ``GET /web/static/<addon>/<path>``: files under the ``static/`` folder of an addon
  installed in the request's database (only ``web`` without a database). Hashed bundle files
  (``…/assets/…``) are cached for a year, others are revalidated;
* ``GET /``: redirects to ``/web``;
* the session info (``/web/session/info`` and login) lists ``assets``: the prebuilt modules
  ``static/dist/*.js`` of the other installed addons, which the client imports at start so
  their widgets register (ARCHITECTURE §10).

These routes need no database (``auth="none"``), so the login page loads before one is
chosen.
"""

from __future__ import annotations

import mimetypes
from pathlib import Path
from typing import Any

from starlette.responses import FileResponse, RedirectResponse, Response

from modora.addons.base.controllers.session import SessionController
from modora.addons.base.models.sys_ui import RESERVED_PATHS
from modora.http import Controller, NotFound, request, route
from modora.modules.discovery import import_addon

_IMMUTABLE = "public, max-age=31536000, immutable"
_REVALIDATE = "no-cache"
_UNBUILT = (
    "<!doctype html><title>Modora</title><p>The web client is not built.</p><p>In a source "
    "checkout, run <code>uv run modora web build</code> (or restart <code>modora run</code>, "
    "which builds it). An installed package ships it: reinstall Modora from a wheel.</p>"
)


def static_root(addon: str) -> Path:
    """The ``static/`` folder of an addon."""
    module = import_addon(addon)
    return Path(next(iter(module.__path__))) / "static"


def addon_assets(modules: list[str]) -> list[str]:
    """URLs of the prebuilt modules (``static/dist/*.js``) of installed addons but ``web``."""
    urls: list[str] = []
    for name in modules:
        if name == "web":
            continue
        dist = static_root(name) / "dist"
        if dist.is_dir():
            urls += [f"/web/static/{name}/dist/{p.name}" for p in sorted(dist.glob("*.js"))]
    return urls


class WebClient(Controller):
    @route("/", type="http", auth="none", methods=["GET"])
    def root(self) -> Response:
        return RedirectResponse("/web", status_code=303)

    @route(["/web", "/web/{path:path}"], type="http", auth="none", methods=["GET"])
    def client(self, path: str = "") -> Response:
        """The single-page client, at ``/web`` and at every client address below it."""
        first = path.split("/", 1)[0]
        if first in RESERVED_PATHS:
            raise NotFound()
        index = static_root("web") / "dist" / "index.html"
        if not index.is_file():
            return Response(_UNBUILT, status_code=503, media_type="text/html")
        return FileResponse(
            index,
            media_type="text/html",
            headers={"Cache-Control": _REVALIDATE, "X-Content-Type-Options": "nosniff"},
        )

    @route("/web/static/{addon}/{path:path}", type="http", auth="none", methods=["GET"])
    def static(self, addon: str, path: str) -> Response:
        """A file of an installed addon's ``static/`` folder."""
        registry = request.registry
        installed = registry.modules if registry is not None else ("web",)
        if addon not in installed:
            raise NotFound()
        root = static_root(addon).resolve()
        target = (root / path).resolve()
        if not target.is_relative_to(root) or not target.is_file():
            raise NotFound()
        mimetype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if target.suffix in (".js", ".mjs"):
            mimetype = "text/javascript"
        cache = _IMMUTABLE if "/assets/" in f"/{path}" else _REVALIDATE
        return FileResponse(
            target,
            media_type=mimetype,
            headers={"Cache-Control": cache, "X-Content-Type-Options": "nosniff"},
        )


class WebSession(SessionController):
    """The session info also lists the installed addons' prebuilt widget modules."""

    def login(self) -> dict[str, Any]:
        info = super().login()
        info["assets"] = addon_assets(list(request.env.registry.modules))
        return info

    def info(self) -> dict[str, Any]:
        info = super().info()
        info["assets"] = addon_assets(list(request.env.registry.modules))
        return info
