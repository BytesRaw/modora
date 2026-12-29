# SPDX-License-Identifier: Apache-2.0
"""Routes of the web client.

* ``GET /web`` and ``GET /web/<client address>``: the single-page client
  (``static/dist/index.html`` of this addon, built from ``frontend/``). Client addresses are
  ``/web/<action>[/<id>|/new][/<action>[/<id>|/new]…]``, the actions opened in turn (their
  ``path``, or ``action-<id>``), so the breadcrumbs survive a reload (ARCHITECTURE §10);
  addresses that start with a reserved segment (:data:`RESERVED_PATHS`) are not served;
* ``GET /web/static/<addon>/<path>``: files under the ``static/`` folder of an addon
  installed in the request's database (only ``web`` without a database). Hashed bundle files
  (``…/assets/…``) are cached for a year, others are revalidated. A file with a precompressed
  copy next to it (``<name>.br``, ``<name>.gz``, written by the client build) is sent as that
  copy when the browser accepts its encoding;
* ``GET /web/sw.js``: the client's service worker (``static/dist/sw.js``), which keeps the
  files of the client on the device; it is told the reserved segments, whose addresses it
  leaves to the server (ARCHITECTURE §10.3);
* ``GET /web/translations/<lang>``: the texts of the client in a language, those of all
  installed addons; the client loads them before anything else (404: it stays English);
* ``GET /``: redirects to ``/web``;
* ``POST /web/client/error``: an error of the signed-in user's browser (an uncaught exception,
  a failed request), written to the server log (``modora.client``), so problems seen only in
  the browser show up beside the server's own;
* the session info (``/web/session/info`` and login) lists ``assets``: the prebuilt modules
  ``static/dist/*.js`` of the other installed addons, which the client imports at start so
  their widgets register (ARCHITECTURE §10).

These routes need no database (``auth="none"``), so the login page loads before one is
chosen.
"""

from __future__ import annotations

import gzip
import hashlib
import logging
import mimetypes
from pathlib import Path
from typing import Any

from starlette.responses import FileResponse, RedirectResponse, Response

from modora.addons.base.controllers.session import SessionController
from modora.addons.base.models.sys_ui import RESERVED_PATHS
from modora.http import Controller, NotFound, request, route
from modora.modules.discovery import import_addon
from modora.tools import json
from modora.tools.i18n import client_catalog, direction

_client_logger = logging.getLogger("modora.client")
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


# precompressed copies, in order of preference: (encoding, suffix of the copy)
_ENCODINGS = (("br", ".br"), ("gzip", ".gz"))


def accepted_encodings(header: str | None) -> set[str]:
    """The content codings an ``Accept-Encoding`` header allows (``q=0`` refuses one)."""
    accepted: set[str] = set()
    for item in (header or "").split(","):
        name, _, params = item.partition(";")
        name = name.strip().lower()
        if not name:
            continue
        quality = 1.0
        for param in params.split(";"):
            key, _, value = param.partition("=")
            if key.strip().lower() == "q":
                try:
                    quality = float(value)
                except ValueError:
                    quality = 0.0
        if quality > 0:
            accepted.add(name)
    return accepted


def precompressed(target: Path, header: str | None) -> tuple[Path, str | None, bool]:
    """The file to send for ``target``: ``(file, content encoding, has copies)``, the best
    precompressed copy the ``Accept-Encoding`` header allows, else the file itself."""
    accepted = accepted_encodings(header)
    copies = False
    for encoding, suffix in _ENCODINGS:
        copy = target.with_name(target.name + suffix)
        if copy.is_file():
            copies = True
            if encoding in accepted:
                return copy, encoding, True
    return target, None, copies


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

    @route("/web/sw.js", type="http", auth="none", methods=["GET"])
    def service_worker(self) -> Response:
        """The service worker, allowed to serve every page of the client."""
        script = static_root("web") / "dist" / "sw.js"
        if not script.is_file():
            raise NotFound()
        reserved = json.dumps(sorted(RESERVED_PATHS - {"new"} | {"sw.js"})).decode()
        return Response(
            script.read_text(encoding="utf-8").replace("__RESERVED__", reserved),
            media_type="text/javascript",
            headers={
                "Cache-Control": _REVALIDATE,
                "Service-Worker-Allowed": "/web",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @route("/web/translations/{lang}", type="http", auth="none", methods=["GET"])
    def translations(self, lang: str) -> Response:
        """What the client shows in ``lang``."""
        registry = request.registry
        modules = registry.modules if registry is not None else ("web",)
        terms = client_catalog(modules, lang)
        if not terms:
            raise NotFound()
        content = json.dumps({"lang": lang, "direction": direction(lang), "terms": terms})
        etag = f'"{hashlib.sha256(content).hexdigest()[:32]}"'
        headers = {"Cache-Control": _REVALIDATE, "ETag": etag, "Vary": "Accept-Encoding"}
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers=headers)
        if "gzip" in accepted_encodings(request.headers.get("accept-encoding")):
            content = gzip.compress(content, 6, mtime=0)
            headers["Content-Encoding"] = "gzip"
        return Response(content, media_type="application/json", headers=headers)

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
        headers = {"Cache-Control": cache, "X-Content-Type-Options": "nosniff"}
        sent, encoding, copies = precompressed(target, request.headers.get("accept-encoding"))
        if copies:
            headers["Vary"] = "Accept-Encoding"
        if encoding:
            headers["Content-Encoding"] = encoding
        return FileResponse(sent, media_type=mimetype, headers=headers)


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


def _clip(value: Any, size: int) -> str:
    text = value if isinstance(value, str) else ""
    return text if len(text) <= size else text[:size] + "…"


class ClientErrors(Controller):
    @route("/web/client/error", type="json", auth="user", methods=["POST"])
    def error(self, message: Any = None, kind: Any = None, url: Any = None,
              stack: Any = None) -> None:  # fmt: skip
        """Log an error the client ran into (``kind``: ``error``, ``rejection``, ``render``,
        ``rpc``), with the page it happened on and the stack when there is one."""
        lines = [f"{_clip(kind, 20) or 'error'} on {_clip(url, 300) or '?'}: "
                 f"{_clip(message, 2000) or '(no message)'}"]  # fmt: skip
        if stack := _clip(stack, 4000):
            lines.append(stack)
        # the page: *Errors* in Settings shows it (modora.error_log)
        _client_logger.warning(
            "%s", "\n".join(lines), extra={"page": _clip(url, 300), "said": _clip(message, 2000)}
        )
