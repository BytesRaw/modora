# SPDX-License-Identifier: Apache-2.0
"""Transactional outbox and webhooks (PLAN P11.11, :mod:`modora.orm.events`).

* ``sys.event``: model events (``create``, ``write`` of chosen fields, ``unlink``, custom
  events from :meth:`SysEvent.emit`) written in the transaction of the change, one row per
  model, kind, changed fields and user with the ids of the records. A job queued in the same
  transaction fans them out (:meth:`SysEvent._dispatch`), so nothing is sent for a change
  that rolled back.
* ``sys.webhook``: a subscription that POSTs the events it wants to a URL, in batches, signed
  with HMAC-SHA256 (:func:`sign`); each POST is a ``sys.webhook.delivery``, tried again with a
  growing delay until it succeeds or ``max_attempts`` is reached (then *failed*).
* ``sys.webhook.inbound``: a URL (``POST /web/hooks/<token>``) that calls a method marked
  ``@api.automatable`` with the JSON body, as a chosen user, when the request is signed with
  the hook's secret.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
import urllib.error
import urllib.request
from datetime import timedelta
from typing import Any
from urllib.parse import quote, urlsplit

import sqlalchemy as sa

from modora import _, ui, view
from modora.db import check_outside
from modora.exceptions import UserError, ValidationError
from modora.orm import api, fields, models
from modora.orm import events as ev
from modora.tools import json as fast_json

ADMIN = "base.group_admin"

SIGNATURE_HEADER = "Modora-Signature"
"""The header holding ``t=<unix time>,v1=<hex HMAC-SHA256 of "<t>.<body>">``."""

TOLERANCE = 300
"""Seconds an inbound signature stays valid (against replays)."""

BATCH = 1000  # events read per dispatch round
RETENTION_DAYS = 7


def sign(secret: str, body: bytes, timestamp: int | None = None) -> str:
    """The signature header value of ``body`` with ``secret``."""
    stamp = int(time.time()) if timestamp is None else timestamp
    digest = hmac.new(secret.encode(), f"{stamp}.".encode() + body, hashlib.sha256).hexdigest()
    return f"t={stamp},v1={digest}"


def check_signature(secret: str, header: str | None, body: bytes, now: float | None = None) -> bool:
    """Whether ``header`` signs ``body`` with ``secret`` within :data:`TOLERANCE` seconds."""
    if not secret or not header:
        return False
    parts: dict[str, str] = {}
    for part in header.split(","):
        key, _, value = part.strip().partition("=")
        parts[key] = value
    try:
        stamp = int(parts.get("t", ""))
    except ValueError:
        return False
    if abs((time.time() if now is None else now) - stamp) > TOLERANCE:
        return False
    expected = sign(secret, body, stamp).partition(",v1=")[2]
    return hmac.compare_digest(expected, parts.get("v1", ""))


def retry_delay(attempts: int) -> int:
    """Seconds before the next try after ``attempts`` failed ones: 30 s, 2 min, 8 min, 32 min,
    2 h 8 min, then every 6 h."""
    return min(30 * 4 ** max(attempts - 1, 0), 6 * 3600)


def post(url: str, body: bytes, headers: dict[str, str], timeout: float) -> tuple[int, str]:
    """POST ``body``; returns the HTTP status and the start of the response (raises
    ``OSError`` when the server cannot be reached)."""
    check_outside("a webhook")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return response.status, response.read(2000).decode(errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(2000).decode(errors="replace")


def _models(model: Any) -> list[tuple[str, str]]:
    """The models events can come from."""
    registry = model.env.registry
    return sorted(
        (name, cls._description or name)
        for name, cls in registry.models.items()
        if not cls._abstract and not cls._transient and not cls._virtual and name not in ev.SILENT
    )


def _check_url(url: str) -> None:
    parts = urlsplit(url or "")
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValidationError(_("A webhook URL starts with http:// or https://."))


def _iso(value: Any) -> str:
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _loads(value: Any) -> Any:
    """A JSON column value read with Core (text on SQLite)."""
    if isinstance(value, str | bytes):
        return fast_json.loads(value)
    return value


def _add_values(webhook: Any, entries: list[dict[str, Any]]) -> None:
    """Add the current values of the webhook's ``field_names`` to the entries of records that
    still exist (one read per webhook and batch)."""
    names = list(ev.parse_names(webhook.field_names))
    if names and webhook.model in webhook.env.registry:
        model = webhook.env[webhook.model].sudo()
        names = [name for name in names if name in model._fields]
        ids = {e["record_id"] for e in entries if e["event"] != "unlink"}
        if not names or not ids:
            return
        found = model.browse(sorted(ids)).exists()
        values = {row["id"]: row for row in found.read(names)}
        # dates and other values as JSON
        values = fast_json.loads(fast_json.dumps(values, non_str_keys=True))
        for entry in entries:
            row = values.get(str(entry["record_id"]))
            if row is not None and entry["event"] != "unlink":
                entry["values"] = {name: row.get(name) for name in names}


def subscriptions_changed(records: Any) -> None:
    """Webhooks or automation rules changed: load what the ORM records in this registry now,
    and in every process after the commit (a stamp); a rollback loads it again."""
    env = records.env
    cr = env.cr
    registry = env.registry
    records.flush_model()
    ev.reload(registry, cr)
    if cr.precommit.data.get("events.bump"):
        return
    cr.precommit.data["events.bump"] = True
    cr.precommit.add(lambda: ev.bump_stamp(cr))

    def reload() -> None:  # back to what the database has
        ev.reload(registry, cr)

    cr.postrollback.add(reload)


class SysEvent(models.Model):
    _name = "sys.event"
    _description = "Event"
    _order = "id desc"
    _rec_name = "event"

    model = fields.Char(required=True, index=True)
    event = fields.Char(required=True)
    res_ids = fields.Json("Records")
    field_names = fields.Json("Changed fields")
    payload = fields.Json()
    user_id = fields.Many2one("auth.user", ondelete="set null")
    chain = fields.Json(help="The automation rules whose actions caused the event.")
    state = fields.Selection([("new", "New"), ("done", "Done")], default="new", index=True)

    # ------------------------------------------------------------ writing
    @api.private
    def _write_events(self, pending: ev.Pending) -> None:
        """Insert ``pending`` events (called when the transaction flushes) and queue the job
        that fans them out."""
        rows = ev.rows(pending)
        if not rows:
            return
        now = fields.Datetime.now()
        uid = self.env.uid
        stamps = {"create_uid": uid, "create_date": now, "write_uid": uid, "write_date": now}
        self.env.cr.execute(
            sa.insert(self._sa_table), [{**row, **stamps, "state": "new"} for row in rows]
        )
        self.sudo().with_delay(priority=5, description="Dispatch events")._dispatch()

    @api.model
    def emit(self, records: Any, name: str, payload: dict[str, Any] | None = None) -> bool:
        """Record the custom event ``name`` for ``records`` (with an optional JSON
        ``payload``); it is written with the transaction and sent to the webhooks that list
        it. Returns whether something subscribes to it."""
        return ev.emit(records, name, payload)

    # ------------------------------------------------------------ fan-out
    @api.private
    def _dispatch(self) -> int:
        """Turn new events into webhook deliveries and automation rule runs; returns how many
        events were handled."""
        env = self.env
        env.flush_all()  # this transaction's own events (tests run jobs in it)
        cr = env.cr
        table = self._sa_table
        total = 0
        deliveries = env["sys.webhook.delivery"].sudo().browse()
        while True:
            stmt = (
                sa.select(table.c.id, table.c.model, table.c.event, table.c.res_ids,
                          table.c.field_names, table.c.payload, table.c.user_id,
                          table.c.chain, table.c.create_date)
                .where(table.c.state == "new")
                .order_by(table.c.id)
                .limit(BATCH)
            )  # fmt: skip
            if cr.dialect == "postgresql":
                stmt = stmt.with_for_update(skip_locked=True)
            rows = cr.execute(stmt).all()
            if not rows:
                break
            deliveries |= self._fan_out(rows)
            if "sys.automation_rule" in env.registry:
                env["sys.automation_rule"].sudo()._from_events(rows)
            ids = [row.id for row in rows]
            cr.execute(
                sa.update(table).where(table.c.id.in_(ids))
                .values(state="done", write_date=fields.Datetime.now())
            )  # fmt: skip
            total += len(rows)
        if deliveries:
            deliveries.with_delay(priority=10, description="Send webhooks")._send()
        return total

    @api.private
    def _fan_out(self, rows: list[Any]) -> Any:
        """Create the deliveries of event ``rows`` for every active webhook."""
        env = self.env
        deliveries = env["sys.webhook.delivery"].sudo()
        webhooks = env["sys.webhook"].sudo().search([("active", "=", True)])
        payloads = {row.id: _loads(row.payload) for row in rows}
        for webhook in webhooks:
            write_fields = ev.parse_names(webhook.write_fields)
            custom = ev.parse_names(webhook.custom_events)
            entries: list[dict[str, Any]] = []
            for row in rows:
                names = _loads(row.field_names) or []
                if row.model != webhook.model or not ev.matches(
                    row.event, names, webhook.on_create, webhook.on_write, write_fields,
                    webhook.on_unlink, custom,
                ):  # fmt: skip
                    continue
                for res_id in _loads(row.res_ids) or []:
                    entry = {
                        "id": f"{row.id}-{res_id}", "event": row.event, "model": row.model,
                        "record_id": res_id, "date": _iso(row.create_date),
                        "user_id": row.user_id,
                    }  # fmt: skip
                    if names:
                        entry["fields"] = names
                    if payloads[row.id] is not None:
                        entry["payload"] = payloads[row.id]
                    entries.append(entry)
            deliveries |= webhook._deliveries(entries)
        return deliveries

    # ------------------------------------------------------------ clean-up
    @api.private
    def _gc(self) -> int:
        """Delete handled events older than ``events.retention_days`` (default 7)."""
        days = self.env["sys.config"].sudo().get_param("events.retention_days")
        try:
            keep = max(int(days or RETENTION_DAYS), 1)
        except ValueError:
            keep = RETENTION_DAYS
        table = self._sa_table
        limit = fields.Datetime.now() - timedelta(days=keep)
        stmt = sa.delete(table).where(table.c.state == "done", table.c.create_date < limit)
        return int(self.env.cr.execute(stmt).rowcount or 0)  # type: ignore[attr-defined]

    @view(id="event_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("create_date", string="Date"), ui.field("model"), ui.field("event"),
            ui.field("field_names"), ui.field("user_id"), ui.field("state", widget="badge"),
            create=False,
        )  # fmt: skip

    @view(id="event_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.sheet(
                ui.group(
                    ui.group(ui.field("model"), ui.field("event"), ui.field("state")),
                    ui.group(ui.field("create_date", string="Date"), ui.field("user_id")),
                ),
                ui.group(ui.field("res_ids"), ui.field("field_names"), ui.field("payload")),
            ),
            create=False,
        )

    @view(id="event_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("model"), ui.field("event"),
            ui.filter("new", "Not sent", domain=[("state", "=", "new")]),
            ui.group_by("model"), ui.group_by("event"),
        )  # fmt: skip


class SysWebhook(models.Model):
    _name = "sys.webhook"
    _description = "Webhook"
    _order = "name, id"

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    url = fields.Char("URL", required=True)
    model = fields.Selection(_models, required=True, index=True)
    on_create = fields.Boolean("Created")
    on_write = fields.Boolean("Changed")
    write_fields = fields.Char(
        "Changed fields", help="Comma-separated field names; empty: a change of any field."
    )
    on_unlink = fields.Boolean("Deleted")
    custom_events = fields.Char(help="Comma-separated names of custom events to send.")
    field_names = fields.Char(
        "Values sent", help="Comma-separated fields whose current values each event carries."
    )
    secret = fields.Char(
        default=lambda self: secrets.token_urlsafe(32), copy=False, groups=ADMIN,
        help="Key of the HMAC-SHA256 signature in the Modora-Signature header.",
    )  # fmt: skip
    batch_size = fields.Integer(default=50, help="Events sent in one request at most.")
    max_attempts = fields.Integer(default=6, help="Tries before a delivery is marked failed.")
    timeout = fields.Integer("Timeout (seconds)", default=10)
    delivery_ids = fields.One2many("sys.webhook.delivery", "webhook_id", string="Deliveries")

    @api.constrains("url", "model", "write_fields", "field_names", "custom_events", "batch_size")
    def _check_webhook(self) -> None:
        for hook in self:
            _check_url(hook.url)
            if hook.model not in self.env.registry:
                raise ValidationError(_("Unknown model {model}.", model=hook.model))
            model = self.env[hook.model]
            for label, text in (("Changed fields", hook.write_fields),
                                ("Values sent", hook.field_names)):  # fmt: skip
                unknown = [n for n in ev.parse_names(text) if n not in model._fields]
                if unknown:
                    raise ValidationError(
                        _(
                            "{label}: {unknown} not found on {model}.",
                            label=label,
                            unknown=", ".join(unknown),
                            model=hook.model,
                        )
                    )
            if any(name in ev.KINDS for name in ev.parse_names(hook.custom_events)):
                raise ValidationError(_("Custom events cannot be named create, write or unlink."))
            if hook.batch_size < 1 or hook.max_attempts < 1 or hook.timeout < 1:
                raise ValidationError(_("Batch size, attempts and timeout are at least 1."))

    # subscriptions change what the ORM records: in this registry now, elsewhere after commit
    def create(self, vals_list: Any) -> Any:
        hooks = super().create(vals_list)
        self._subscriptions_changed()
        return hooks

    def write(self, vals: Any) -> bool:
        result = super().write(vals)
        self._subscriptions_changed()
        return result

    def unlink(self) -> bool:
        result = super().unlink()
        self._subscriptions_changed()
        return result

    @api.private
    def _subscriptions_changed(self) -> None:
        subscriptions_changed(self)

    @api.private
    def _deliveries(self, entries: list[dict[str, Any]]) -> Any:
        """Create the deliveries of ``entries`` (event dicts) for this webhook, in batches,
        with the values it sends; they are sent by the caller (``_send``)."""
        self.ensure_one()
        Delivery = self.env["sys.webhook.delivery"].sudo()
        if not entries:
            return Delivery
        _add_values(self, entries)
        size = max(self.batch_size or 1, 1)
        now = fields.Datetime.now()
        return Delivery.create([
            {"webhook_id": self.id, "events": entries[start : start + size],
             "event_count": len(entries[start : start + size]), "next_try": now}
            for start in range(0, len(entries), size)
        ])  # fmt: skip

    def action_new_secret(self) -> bool:
        """Replace the signing secret (receivers must use the new one)."""
        for hook in self:
            hook.secret = secrets.token_urlsafe(32)
        return True

    @view(id="webhook_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("name"), ui.field("model"), ui.field("url"), ui.field("on_create"),
            ui.field("on_write"), ui.field("on_unlink"), ui.field("active", optional="hide"),
        )  # fmt: skip

    @view(id="webhook_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(ui.button("action_new_secret", string="New secret",
                                confirm="Receivers will have to use the new secret.")),
            ui.sheet(
                ui.group(
                    ui.group(ui.field("name"), ui.field("url"), ui.field("model"),
                             ui.field("active"), name="main"),
                    ui.group(ui.field("on_create"), ui.field("on_write"),
                             ui.field("write_fields", invisible="not on_write"),
                             ui.field("on_unlink"), ui.field("custom_events"),
                             string="Send when records are", name="events"),
                ),
                ui.group(
                    ui.group(ui.field("field_names"), ui.field("secret", readonly=True),
                             name="payload"),
                    ui.group(ui.field("batch_size"), ui.field("max_attempts"),
                             ui.field("timeout"), name="delivery"),
                ),
                ui.notebook(
                    ui.page("Deliveries", ui.field("delivery_ids", ui.list(
                        ui.field("create_date", string="Date"), ui.field("event_count"),
                        ui.field("state", widget="badge"), ui.field("attempts"),
                        ui.field("status_code"), ui.field("error"),
                    ), readonly=True), name="deliveries"),
                ),
            ),
        )  # fmt: skip

    @view(id="webhook_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(ui.field("name"), ui.field("model"), ui.field("url"), ui.group_by("model"))


class SysWebhookDelivery(models.Model):
    _name = "sys.webhook.delivery"
    _description = "Webhook Delivery"
    _order = "id desc"

    webhook_id = fields.Many2one("sys.webhook", required=True, ondelete="cascade", index=True)
    events = fields.Json()
    event_count = fields.Integer("Events")
    state = fields.Selection(
        [("pending", "Pending"), ("done", "Sent"), ("failed", "Failed")],
        default="pending", required=True, index=True,
    )  # fmt: skip
    attempts = fields.Integer()
    next_try = fields.Datetime()
    last_try = fields.Datetime()
    status_code = fields.Integer("Status")
    error = fields.Text()
    duration_ms = fields.Integer("Duration (ms)")

    @api.private
    def _send(self) -> int:
        """POST the pending deliveries; failures are tried again later (a job each) or,
        after the webhook's ``max_attempts``, marked failed. Returns how many were sent."""
        sent = 0
        for delivery in self.sudo().filtered(lambda d: d.state == "pending"):
            hook = delivery.webhook_id
            body = fast_json.dumps(
                {"webhook": hook.name, "delivery": delivery.id, "events": delivery.events or []}
            )
            headers = {
                "Content-Type": "application/json", "User-Agent": "Modora-Webhooks/1",
                SIGNATURE_HEADER: sign(hook.secret or "", body),
                "Modora-Delivery": str(delivery.id),
            }  # fmt: skip
            url, timeout = hook.url, float(hook.timeout or 10)
            started = time.monotonic()
            status: int | None = None
            try:
                with self.env.cr.outside():
                    status, text = post(url, body, headers, timeout)
                error = "" if 200 <= status < 300 else f"HTTP {status}: {text[:500]}"
            except (OSError, ValueError) as exc:
                error = str(getattr(exc, "reason", None) or exc) or type(exc).__name__
            attempts = delivery.attempts + 1
            now = fields.Datetime.now()
            vals: dict[str, Any] = {
                "attempts": attempts, "last_try": now, "status_code": status or 0,
                "duration_ms": int((time.monotonic() - started) * 1000), "error": error or False,
            }  # fmt: skip
            if not error:
                vals.update(state="done", next_try=False)
                sent += 1
            elif attempts >= hook.max_attempts:
                vals.update(state="failed", next_try=False)
            else:
                when = now + timedelta(seconds=retry_delay(attempts))
                vals["next_try"] = when
                delivery.with_delay(
                    eta=when, priority=10, description="Send webhooks (retry)"
                )._send()
            delivery.write(vals)
            self.env.cr.checkpoint()  # a later failure does not send it again
        return sent

    def action_retry(self) -> bool:
        """Send failed or pending deliveries again now, with a fresh count of attempts."""
        self.check_access("write")
        todo = self.filtered(lambda d: d.state != "done")
        if not todo:
            raise UserError(_("These deliveries were sent already."))
        todo.write({"state": "pending", "attempts": 0, "next_try": fields.Datetime.now()})
        todo.sudo().with_delay(priority=10, description="Send webhooks")._send()
        return True

    @api.private
    def _gc(self) -> int:
        """Delete sent deliveries older than 30 days."""
        table = self._sa_table
        limit = fields.Datetime.now() - timedelta(days=30)
        stmt = sa.delete(table).where(table.c.state == "done", table.c.create_date < limit)
        return int(self.env.cr.execute(stmt).rowcount or 0)  # type: ignore[attr-defined]

    @view(id="webhook_delivery_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("create_date", string="Date"), ui.field("webhook_id"),
            ui.field("event_count"), ui.field("state", widget="badge"), ui.field("attempts"),
            ui.field("status_code"), ui.field("next_try"), ui.field("error"),
            create=False,
        )  # fmt: skip

    @view(id="webhook_delivery_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(ui.button("action_retry", string="Send again", invisible="state == 'done'")),
            ui.sheet(
                ui.group(
                    ui.group(ui.field("webhook_id"), ui.field("state"), ui.field("event_count")),
                    ui.group(ui.field("attempts"), ui.field("last_try"), ui.field("next_try"),
                             ui.field("status_code"), ui.field("duration_ms")),
                ),
                ui.group(ui.field("error"), ui.field("events")),
            ),
            create=False,
        )  # fmt: skip

    @view(id="webhook_delivery_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("webhook_id"),
            ui.filter("failed", "Failed", domain=[("state", "=", "failed")]),
            ui.filter("pending", "Pending", domain=[("state", "=", "pending")]),
            ui.group_by("webhook_id"), ui.group_by("state"),
        )  # fmt: skip


class SysWebhookInbound(models.Model):
    _name = "sys.webhook.inbound"
    _description = "Inbound Webhook"
    _order = "name, id"

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    model = fields.Selection(_models, required=True)
    method = fields.Char(required=True, help="A method of the model marked @api.automatable.")
    user_id = fields.Many2one(
        "auth.user", "Run as", required=True, ondelete="restrict",
        default=lambda self: self.env.uid,
    )  # fmt: skip
    token = fields.Char(default=lambda self: secrets.token_urlsafe(18), copy=False, readonly=True,
                        groups=ADMIN)  # fmt: skip
    secret = fields.Char(default=lambda self: secrets.token_urlsafe(32), copy=False, groups=ADMIN)
    url = fields.Char("URL", compute="_compute_url")
    call_count = fields.Integer("Calls", readonly=True)
    last_call = fields.Datetime(readonly=True)

    _token_unique = models.UniqueIndex("token", message="Two inbound webhooks share a token.")

    @api.depends("token")
    def _compute_url(self) -> None:
        base = (self.env["sys.config"].sudo().get_param("web.base_url") or "").rstrip("/")
        database = quote(self.env.registry.database.name or "", safe="")
        for hook in self:
            path = f"/web/hooks/{hook.token}?db={database}" if hook.token else ""
            hook.url = f"{base}{path}" if path else False

    @api.constrains("model", "method")
    def _check_method(self) -> None:
        for hook in self:
            if hook.model not in self.env.registry:
                raise ValidationError(_("Unknown model {model}.", model=hook.model))
            if not api.is_automatable(type(self.env[hook.model]), hook.method or ""):
                raise ValidationError(
                    _(
                        "{model}.{method} is not a method marked @api.automatable.",
                        model=hook.model,
                        method=hook.method,
                    )
                )

    @api.private
    def _receive(self, payload: Any) -> Any:
        """Call the hook's method with ``payload`` as its user; returns its result."""
        self.ensure_one()
        user = self.user_id
        target = self.env[self.model].with_user(user.id)
        result = getattr(target, self.method)(payload)
        self.sudo().write({"call_count": self.call_count + 1,
                           "last_call": fields.Datetime.now()})  # fmt: skip
        if isinstance(result, models.BaseModel):
            return result.ids
        return result

    @view(id="webhook_inbound_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("name"), ui.field("model"), ui.field("method"), ui.field("user_id"),
            ui.field("call_count"), ui.field("last_call"),
        )  # fmt: skip

    @view(id="webhook_inbound_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.sheet(
                ui.group(
                    ui.group(ui.field("name"), ui.field("model"), ui.field("method"),
                             ui.field("user_id"), ui.field("active"), name="main"),
                    ui.group(ui.field("url"), ui.field("secret", readonly=True),
                             ui.field("call_count"), ui.field("last_call"), name="calls"),
                ),
            )
        )  # fmt: skip
