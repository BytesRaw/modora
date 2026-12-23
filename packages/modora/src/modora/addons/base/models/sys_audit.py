# SPDX-License-Identifier: Apache-2.0
"""The audit log: security-relevant events, kept apart from the records they concern.

Events are appended in the transaction of the change they describe (a request that fails
leaves none, except failed sign-ins, which are committed with the throttle's count). What is
recorded:

=================  ==========================================================================
``login``          a session opened (password, code, passkey or provider)
``login_failed``   a wrong password, code or passkey (with the login that was tried)
``logout``         a session ended by its user
``password``       a password set or changed
``two_factor``     two-factor sign-in turned on or off, a passkey added
``group``          a user's groups changed, a group's members or implied groups changed
``access``         access rules and API keys created, changed or deleted
``setting``        a system parameter set, changed or removed (secret values are masked)
``export``         records exported (model, count and fields)
``delete``         records deleted, on models with ``_audit = True``
``script``         a script written, changed, restored or tried (its version)
=================  ==========================================================================

Changes made while modules are installed or updated are not recorded. The
``cron_audit_gc`` scheduled action deletes events older than ``audit.retention_days``
(system parameter, default 365).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import timedelta
from typing import Any

import sqlalchemy as sa

from modora import ui, view
from modora.orm import api, fields, models

EVENTS = [
    ("login", "Sign-in"),
    ("login_failed", "Failed sign-in"),
    ("logout", "Sign-out"),
    ("password", "Password"),
    ("two_factor", "Two-factor sign-in"),
    ("group", "Groups"),
    ("access", "Access"),
    ("setting", "Setting"),
    ("export", "Export"),
    ("delete", "Deletion"),
    ("merge", "Merge"),
    ("erase", "Erasure"),
    ("script", "Script"),
]
RETENTION_DAYS = 365
_SECRET_WORDS = ("secret", "password", "token", "api_key", "private")


def masked(key: str, value: Any) -> Any:
    """``value``, or ``"***"`` when the parameter ``key`` looks like a secret."""
    if value is None or not any(word in key.lower() for word in _SECRET_WORDS):
        return value
    return "***"


def audit(env: Any, *rows: Mapping[str, Any]) -> None:
    """Append events to the audit log of ``env``'s database (when ``sys.audit`` exists)."""
    if rows and "sys.audit" in env.registry:
        env["sys.audit"]._log_many(rows)


def _address() -> str | None:
    from modora.http import request

    try:
        return request.remote_addr if request else None
    except RuntimeError:
        return None


class SysAudit(models.Model):
    _name = "sys.audit"
    _description = "Audit Event"
    _order = "date desc, id desc"
    _rec_name = "description"
    _log_access = False

    date = fields.Datetime(required=True, default=fields.Datetime.now, readonly=True)
    event = fields.Selection(EVENTS, required=True, readonly=True)
    user_id = fields.Many2one("auth.user", string="User", ondelete="set null", readonly=True)
    login = fields.Char(readonly=True, help="The login of the user, or the one tried.")
    address = fields.Char(readonly=True, help="The network address of the request.")
    model = fields.Char(readonly=True)
    res_id = fields.Integer(string="Record id", readonly=True)
    description = fields.Char(readonly=True)
    values = fields.Json(readonly=True, help="What changed (old and new values).")

    _date_index = models.Index("date", "id")

    @api.model
    @api.private
    def _enabled(self) -> bool:
        """Whether changes of this environment are audited (not while loading modules)."""
        from modora.modules.loader import LOADING

        return not self.env.context.get(LOADING)

    @api.model
    @api.private
    def _log(self, event: str, description: str, **values: Any) -> None:
        """Append one event (``model``, ``res_id``, ``values``, ``user_id``, ``login``)."""
        self._log_many([{"event": event, "description": description, **values}])

    @api.model
    @api.private
    def _log_many(self, rows: Iterable[Mapping[str, Any]]) -> None:
        """Append events in one statement. The user defaults to the environment's, the
        address to the current request's."""
        rows = list(rows)
        if not rows or not self._enabled():
            return
        address = _address()
        uid = self.env.uid
        users: dict[int, str] = {}
        wanted = {row.get("user_id", uid) for row in rows if not row.get("login")}
        wanted.discard(None)
        if wanted:
            found = self.env["auth.user"].sudo().with_context(active_test=False)
            rows_ = found.search_read([("id", "in", sorted(wanted))], ["login"])
            users = {row["id"]: row["login"] for row in rows_}
        records = []
        for row in rows:
            user_id = row.get("user_id", uid)
            records.append({
                "event": row["event"], "description": str(row.get("description") or "")[:500],
                "user_id": user_id or None, "login": row.get("login") or users.get(user_id),
                "address": row.get("address", address), "model": row.get("model"),
                "res_id": row.get("res_id"), "values": row.get("values"),
            })  # fmt: skip
        self.sudo().create(records)

    @api.model
    @api.private
    def _log_deletion(self, records: models.BaseModel) -> None:
        """Before ``records`` are deleted: one event per record, with its name."""
        if not records or not self._enabled():
            return
        names = {record.id: record.display_name for record in records.sudo()}
        label = records._description or records._name
        self._log_many(
            {"event": "delete", "model": records._name, "res_id": id_,
             "description": f"Deleted {label} {name!r}", "values": {"name": name}}
            for id_, name in names.items()
        )  # fmt: skip

    @api.model
    @api.private
    def _gc(self) -> int:
        """Delete events older than ``audit.retention_days``; returns how many."""
        days = self.env["sys.config"].sudo().get_param("audit.retention_days")
        try:
            keep = max(int(days or RETENTION_DAYS), 1)
        except ValueError:
            keep = RETENTION_DAYS
        table = self._sa_table
        limit = fields.Datetime.now() - timedelta(days=keep)
        result = self.env.cr.execute(sa.delete(table).where(table.c.date < limit))
        return int(result.rowcount or 0)  # type: ignore[attr-defined]

    @view(id="audit_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("date"), ui.field("event"), ui.field("user_id"), ui.field("login"),
            ui.field("address"), ui.field("model"), ui.field("description"),
            create=False, delete=False,
        )  # fmt: skip

    @view(id="audit_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(ui.sheet(
            ui.group(
                ui.group(ui.field("date"), ui.field("event"), ui.field("description"),
                         name="event"),
                ui.group(ui.field("user_id"), ui.field("login"), ui.field("address"),
                         ui.field("model"), ui.field("res_id"), name="who"),
            ),
            ui.group(ui.field("values"), name="values"),
        ), create=False, edit=False, delete=False)  # fmt: skip

    @view(id="audit_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("description"), ui.field("login"), ui.field("user_id"),
            ui.field("address"), ui.field("model"),
            *(ui.filter(key, label, domain=[("event", "=", key)]) for key, label in EVENTS),
            ui.group_by("event"), ui.group_by("user_id"), ui.group_by("model"),
        )  # fmt: skip
