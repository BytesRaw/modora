# SPDX-License-Identifier: Apache-2.0
"""What a private link opens (ARCHITECTURE §5.10).

===============================  ===============================================================
``GET /link/<token>``            the page of the record
``GET /link/<token>/document``   its printed document
``POST /link/<token>``           one of its actions (``action``), such as signing
===============================  ===============================================================

The token is the only way in: no cookie is read or set, and the pages work without scripts. They
are not kept by caches or search engines and tell no other site their address.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from html import escape
from typing import Any
from urllib.parse import quote, urlencode

from modora.addons.base.controllers.session import root_env
from modora.addons.base.models.auth_account import Throttled
from modora.addons.mail.controllers.link_page import link_page
from modora.addons.mail.models.link import withdrawn_text
from modora.db.errors import SerializationFailure, UniqueViolation
from modora.exceptions import UserError
from modora.http import Controller, request, route

POLICY = (
    "default-src 'none'; style-src 'unsafe-inline'; img-src data:; script-src 'nonce-{nonce}'; "
    "form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
)
HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Robots-Tag": "noindex, nofollow",
}
MAX_VALUE = 300_000
"""The longest value a page sends: a drawn signature."""


@dataclass
class Visit:
    """Somebody on the page of a link: what the hooks of a record know of them."""

    link: Any
    address: str
    """Where the forms of the page are sent."""
    document: str
    ip: str
    browser: str
    values: dict[str, str] = field(default_factory=dict)
    """What was sent and refused, to be shown again."""
    script: str = ""
    """The script of the page, set by the hook that needs one."""


class PrivateLinks(Controller):
    @route("/link/{token}", type="http", auth="public", methods=["GET"], csrf=False)
    def page(self, token: str) -> Any:
        link, record = self._find(token)
        if record is None:
            return self._nothing()
        link._opened(record)
        return self._page(record, self._visit(link, token))

    @route("/link/{token}/document", type="http", auth="public", methods=["GET"], csrf=False)
    def document(self, token: str) -> Any:
        _link, record = self._find(token)
        found = record._link_document() if record is not None else None
        if found is None:
            return self._nothing()
        content, name = found
        return request.make_response(
            content, media_type="application/pdf",
            headers={**HEADERS, "Content-Disposition": f"inline; filename*=UTF-8''{quote(name)}"},
        )  # fmt: skip

    @route("/link/{token}", type="http", auth="public", methods=["POST"], csrf=False)
    def act(self, token: str, **values: Any) -> Any:
        link, record = self._find(token)
        if record is None:
            return self._nothing()
        visit = self._visit(link, token)
        given = {
            key: value.replace("\x00", "")
            for key, value in values.items()
            if isinstance(value, str) and len(value) <= MAX_VALUE
        }
        throttle, keys = record.env["auth.throttle"], [f"link:{link.id}:{visit.ip}"]
        try:
            throttle._check(keys)
        except Throttled as exc:
            return self._page(record, visit, problem=str(exc.message), status=429,
                              headers={"Retry-After": str(exc.retry_after)})  # fmt: skip
        self._count(throttle, keys)
        try:
            with record.env.cr.savepoint():
                told = record._link_action(given.pop("action", ""), given, visit)
                record.env.flush_all()
        except UserError as exc:
            record.env.invalidate_all()
            visit.values = given
            return self._page(record, visit, problem=str(exc), status=422)
        return self._page(record, visit, told=told)

    # ------------------------------------------------------------ helpers
    def _find(self, token: str) -> tuple[Any, Any]:
        return root_env()["mail.link"]._find(token)

    def _visit(self, link: Any, token: str) -> Visit:
        database = request.query.get("db")
        suffix = f"?{urlencode({'db': database})}" if database else ""
        return Visit(
            link=link, address=f"/link/{token}{suffix}", document=f"/link/{token}/document{suffix}",
            ip=request.remote_addr or "", browser=(request.headers.get("user-agent") or "")[:300],
        )  # fmt: skip

    def _count(self, throttle: Any, keys: list[str]) -> None:
        """Count what is sent. Two at once (a double click) write the same row, so one of them
        runs again and finds what the other made."""
        try:
            throttle._fail(keys)
            throttle.env.flush_all()
        except UniqueViolation as exc:
            raise SerializationFailure(str(exc)) from exc

    def _page(self, record: Any, visit: Visit, *, told: str = "", problem: str = "",
              status: int = 200, headers: dict[str, str] | None = None) -> Any:  # fmt: skip
        nonce = secrets.token_urlsafe(16)
        body = record._link_page(visit)
        content = link_page(record._link_title(), body, lang=record.env.lang, told=told,
                            problem=problem, script=visit.script, nonce=nonce)  # fmt: skip
        return self._respond(content, nonce, status, headers)

    def _nothing(self) -> Any:
        """The same answer for every address that opens nothing."""
        lang = request.env.context.get("lang")
        title, text = withdrawn_text(lang)
        body = (
            f'<div class="sheet"><h1>{escape(title)}</h1><p class="soft">{escape(text)}</p></div>'
        )
        return self._respond(link_page(title, body, lang=lang), "none", 404)

    def _respond(self, content: str, nonce: str, status: int = 200,
                 headers: dict[str, str] | None = None) -> Any:  # fmt: skip
        return request.make_response(
            content, status=status, media_type="text/html; charset=utf-8",
            headers={"Content-Security-Policy": POLICY.format(nonce=nonce), **HEADERS,
                     **(headers or {})},
        )  # fmt: skip
