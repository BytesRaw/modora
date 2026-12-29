# SPDX-License-Identifier: Apache-2.0
"""Deals from outside.

==============================  ================================================================
``GET /crm/form/<token>``       a web form as a page of its own, or in a frame (``?embed=1``)
``GET /crm/form/<token>.js``    the script that puts the form in a page of another website
``POST /crm/form/<token>``      send the form
``POST /crm/intake``            entries from another program, with an API key for ``crm.deal``
==============================  ================================================================

The form works without scripts and sets no cookies. A website embeds it as a frame, so no other
site gets access to this one, and the frame tells the page only how high it is.
"""

from __future__ import annotations

import secrets
from typing import Any
from urllib.parse import urlencode

import msgspec

from modora import _
from modora.addons.base.controllers.session import root_env
from modora.addons.base.models.auth_account import Throttled
from modora.addons.crm.controllers.page import form_page, thanks_page
from modora.addons.crm.models.capture import cleaned
from modora.db.errors import SerializationFailure, UniqueViolation
from modora.http import (
    BadRequest,
    Controller,
    NotFound,
    api_scoped,
    check_api_scope,
    request,
    route,
)

TRAP = "website"
"""An input people do not see: only programs fill it in."""
MAX_ENTRIES = 100
POLICY = (
    "default-src 'none'; style-src 'unsafe-inline'; script-src 'nonce-{nonce}'; "
    "form-action 'self'; base-uri 'none'"
)
EMBED = """\
// SPDX-License-Identifier: Apache-2.0
(function () {
  var script = document.currentScript;
  if (!script) return;
  var source = new URL(script.src);
  var query = new URLSearchParams(source.search);
  query.set("embed", "1");
  query.set("url", location.href);
  query.set("referrer", document.referrer);
  var frame = document.createElement("iframe");
  frame.src = source.origin + source.pathname.replace(/\\.js$/, "") + "?" + query;
  frame.title = "Form";
  frame.style.cssText = "display:block;width:100%;height:40rem;border:0";
  script.parentNode.insertBefore(frame, script);
  addEventListener("message", function (event) {
    if (event.source !== frame.contentWindow || event.origin !== source.origin) return;
    var height = event.data && event.data.modoraFormHeight;
    if (typeof height === "number") frame.style.height = Math.ceil(height) + "px";
  });
})();
"""


class IntakeEntry(msgspec.Struct, forbid_unknown_fields=True):
    name: str = ""
    email: str = ""
    phone: str = ""
    organization: str = ""
    subject: str = ""
    message: str = ""
    answers: dict[str, str] = {}
    consent: str = ""
    url: str = ""
    referrer: str = ""
    utm_campaign: str = ""
    utm_source: str = ""
    utm_medium: str = ""
    utm_term: str = ""
    utm_content: str = ""
    pipeline: int | str | None = None
    amount: float = 0.0


class Capture(Controller):
    @route("/crm/form/{token}", type="http", auth="public", methods=["GET"], csrf=False)
    def form(self, token: str, embed: str = "", url: str = "", referrer: str = "") -> Any:
        """The page of a form; what the address says of the visit goes along with it."""
        if token.endswith(".js"):
            self._form(token.removesuffix(".js"))
            return request.make_response(
                EMBED, media_type="text/javascript; charset=utf-8",
                headers={"Cache-Control": "public, max-age=3600",
                         "X-Content-Type-Options": "nosniff"},
            )  # fmt: skip
        form = self._form(token)
        visit = {
            "url": url or str(request.httprequest.url),
            "referrer": referrer if embed else request.headers.get("referer", ""),
        }
        return self._page(form_page, form, visit, {}, embed=bool(embed))

    @route("/crm/form/{token}", type="http", auth="public", methods=["POST"], csrf=False)
    def send(self, token: str, **values: Any) -> Any:
        form = self._form(token)
        embed = bool(values.get("embed"))
        if cleaned(values.get(TRAP), 10):
            return self._page(thanks_page, form, embed=embed)  # let programs think it worked
        problems = form._problems(values)
        if problems:
            return self._page(form_page, form, values, problems, embed=embed, status=422)
        throttle, keys = form.env["auth.throttle"], [f"form:{form.id}:{request.remote_addr}"]
        try:
            throttle._check(keys)
        except Throttled as exc:
            problems = {"": str(exc.message)}
            return self._page(form_page, form, values, problems, embed=embed, status=429,
                              headers={"Retry-After": str(exc.retry_after)})  # fmt: skip
        self._count(throttle, keys)
        form._submit(values)
        return self._page(thanks_page, form, embed=embed)

    @route("/crm/intake", type="json", auth="bearer", methods=["POST"], csrf=False)
    @api_scoped
    def intake(self, **_values: Any) -> list[dict[str, Any]]:
        """Take in one entry, or ``{"entries": [...]}``; answers with what became of each."""
        check_api_scope("crm.deal", write=True)
        env = request.env
        env["crm.deal"].check_access("create")
        data = request.json
        given = data.get("entries", [data]) if isinstance(data, dict) else data
        try:
            entries = msgspec.convert(given, list[IntakeEntry])
        except msgspec.ValidationError as exc:
            raise BadRequest(_("Invalid entry: {exc}", exc=exc)) from None
        if not entries or len(entries) > MAX_ENTRIES:
            raise BadRequest(_("Send 1 to {MAX_ENTRIES} entries", MAX_ENTRIES=MAX_ENTRIES))
        pipelines = self._pipelines(env, {e.pipeline for e in entries} - {None})
        rows = []
        for entry in entries:
            row = msgspec.structs.asdict(entry)
            amount = row.pop("amount")
            row["pipeline_id"] = pipelines.get(row.pop("pipeline"))
            row["values"] = {"amount": amount} if amount else {}
            rows.append(row)
        return [
            {"result": entry.result, "deal_id": entry.deal_id.id, "contact_id": entry.contact_id.id}
            for entry in env["crm.deal"]._capture(rows, "api")
        ]

    # ------------------------------------------------------------ helpers
    def _pipelines(self, env: Any, wanted: set[Any]) -> dict[Any, int]:
        """The pipelines of the key's user that entries name, by id or name."""
        found: dict[Any, int] = {}
        if wanted:
            for pipeline in env["crm.pipeline"].search([]):
                for key in (pipeline.id, pipeline.name):
                    if key in wanted:
                        found.setdefault(key, pipeline.id)
        unknown = sorted(str(key) for key in wanted if key not in found)
        if unknown:
            raise BadRequest(_("No such pipeline: {unknown}", unknown=", ".join(unknown)))
        return found

    def _form(self, token: str) -> Any:
        """The form of an address, as the server sees it, in the visitor's language."""
        env = root_env()
        env = env(context={"lang": request.env.context.get("lang")})
        form = env["crm.capture_form"].search([("token", "=", token)], limit=1)
        if not form or not form.pipeline_id.active:
            raise NotFound("No such form")
        return form

    def _count(self, throttle: Any, keys: list[str]) -> None:
        """Count the entry for its address. Two at once (a double click) write the same row, so
        one of them runs again and finds what the other made."""
        try:
            throttle._fail(keys)
            throttle.env.flush_all()
        except UniqueViolation as exc:
            raise SerializationFailure(str(exc)) from exc

    def _page(self, make: Any, form: Any, *args: Any, embed: bool, status: int = 200,
              headers: dict[str, str] | None = None) -> Any:  # fmt: skip
        nonce = secrets.token_urlsafe(16)
        database = request.query.get("db")
        action = f"/crm/form/{form.token}" + (f"?{urlencode({'db': database})}" if database else "")
        content = make(form, *args, embed=embed, nonce=nonce, action=action)
        return request.make_response(
            content, status=status, media_type="text/html; charset=utf-8",
            headers={
                "Content-Security-Policy": POLICY.format(nonce=nonce), "Cache-Control": "no-store",
                "Referrer-Policy": "same-origin", "X-Content-Type-Options": "nosniff",
                "X-Robots-Tag": "noindex", **(headers or {}),
            },
        )  # fmt: skip
