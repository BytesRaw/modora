# SPDX-License-Identifier: Apache-2.0
"""Backups of the database (:mod:`modora.backup`): when they are made, how many are kept, and
what became of each. Set in Settings or with ``modora backup schedule``; where they go is up to
the server (``backup_to``)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from modora import _, backup, ui, view
from modora.orm import api, fields, models

_logger = logging.getLogger(__name__)

INTERVALS = [("never", "Never"), ("daily", "Every day"), ("weekly", "Every week")]
DEFAULTS = {"interval": "never", "hour": "2", "tz": "UTC", "keep": "7"}
"""Of the parameters ``backup.<name>``."""
AGAIN = timedelta(hours=1)
"""After a backup that failed the next one is tried sooner."""
WARN_EVERY = timedelta(hours=20)
KEEP_FAILED = timedelta(days=90)


class SysBackup(models.Model):
    _name = "sys.backup"
    _description = "Backup"
    _order = "date desc, id desc"

    name = fields.Char("File", readonly=True)
    date = fields.Datetime("Begun", readonly=True, required=True, index=True)
    date_done = fields.Datetime("Finished", readonly=True)
    state = fields.Selection(
        [("running", "Running"), ("done", "Done"), ("failed", "Failed")],
        default="running", required=True, readonly=True,
    )  # fmt: skip
    scheduled = fields.Boolean(readonly=True)
    size_mb = fields.Float("Size (MB)", readonly=True)
    place = fields.Char("Where", readonly=True)
    error = fields.Text("What went wrong", readonly=True)
    warned = fields.Boolean(readonly=True)
    date_checked = fields.Datetime("Restored and compared", readonly=True,
                                   help="With `modora backup verify`.")  # fmt: skip
    problems = fields.Text("What did not match", readonly=True)

    # ------------------------------------------------------------ the schedule
    @api.model
    @api.private
    def _schedule(self) -> dict[str, str]:
        """The parameters ``backup.<name>``; the usual one for what is empty or makes no sense."""
        rows = self.env["sys.config"].sudo().search_read(
            [("key", "in", [f"backup.{name}" for name in DEFAULTS])], ["key", "value"]
        )  # fmt: skip
        found = {row["key"].partition(".")[2]: row["value"] for row in rows if row["value"]}
        if not found.get("hour", "").isdecimal() or int(found["hour"]) > 23:
            found.pop("hour", None)
        if not found.get("keep", "").isdecimal() or int(found["keep"]) < 1:
            found.pop("keep", None)  # 0 is what an emptied field gives: not "remove them all"
        return {**DEFAULTS, **found}

    @api.model
    @api.private
    def _next_backup(self) -> datetime | None:
        """When the next scheduled backup is due (``None``: never). The first one is due now."""
        schedule = self._schedule()
        if schedule["interval"] not in ("daily", "weekly"):
            return None
        last = self.sudo().search([("scheduled", "=", True)], limit=1)
        if not last:
            return fields.Datetime.now()
        if last.state != "done":  # or it was interrupted: only one runs at a time
            return last.date + AGAIN
        try:
            zone = ZoneInfo(schedule["tz"])
        except (ZoneInfoNotFoundError, ValueError):
            zone = ZoneInfo("UTC")
        # the first time it is that hour after the last one, or after six more days
        after = last.date + timedelta(days=6 if schedule["interval"] == "weekly" else 0)
        local = after.replace(tzinfo=UTC).astimezone(zone)
        due = local.replace(hour=int(schedule["hour"]), minute=0, second=0, microsecond=0)
        if due <= local:
            due += timedelta(days=1)
        return due.astimezone(UTC).replace(tzinfo=None)

    @api.model
    @api.private
    @api.needed("_next_backup")
    def _cron_run(self) -> str | None:
        due = self._next_backup()
        if due is None or due > fields.Datetime.now():
            return None
        return self._run(scheduled=True).state

    # ------------------------------------------------------------ making one
    @api.model
    @api.private
    def _run(self, *, scheduled: bool = False) -> Any:
        """Make a backup, a scheduled one in place of the oldest; returns its record. A failure is on the record,
        in the log, and told to the administrators."""
        su = self.sudo()
        cr = self.env.cr
        begun = fields.Datetime.now() - (AGAIN if scheduled else timedelta(days=1))
        su.search([("state", "=", "running"), ("scheduled", "=", scheduled),
                   ("date", "<=", begun)]).write(
            {"state": "failed", "error": "The server stopped while it was made."}
        )  # fmt: skip
        loader = self.env.registry.loader
        keep = int(su._schedule()["keep"])
        row = su.create({"date": fields.Datetime.now(), "scheduled": scheduled})
        done: backup.BackupFile | None = None
        gone: list[str] = []
        error = place = ""
        with cr.outside():  # it takes minutes: no transaction waits for it
            try:
                if loader is None:
                    raise RuntimeError("the database was not opened by a loader")
                place = str(backup.place_of(loader.storage, loader.database))
                done = backup.make(loader, scheduled=scheduled)
            except Exception as exc:
                error = str(exc) or type(exc).__name__
                _logger.exception("the backup failed")
            else:
                try:
                    gone = backup.prune(loader, keep) if scheduled else []
                except OSError:
                    _logger.exception("old backups cannot be removed")
        if done is None:
            row.write({"state": "failed", "error": error, "date_done": fields.Datetime.now()})
            su._warn(row)
            return row
        row.write({"state": "done", "name": done.name, "place": place,
                   "size_mb": round(done.size / 1_000_000, 2),
                   "date_done": fields.Datetime.now()})  # fmt: skip
        if gone:
            su.search([("name", "in", gone), ("state", "=", "done")]).unlink()
        old = fields.Datetime.now() - KEEP_FAILED
        su.search([("state", "=", "failed"), ("date", "<", old)]).unlink()
        return row

    @api.private
    def _warn(self, row: Any) -> None:
        """Tell the administrators of a failure, once a day while it goes on."""
        since = fields.Datetime.now() - WARN_EVERY
        if self.search_count([("warned", "=", True), ("date", ">", since)], limit=1):
            return
        row.warned = True
        admins = self.env.ref("base.group_admin").sudo()
        users = self.env["auth.user"].sudo().search([("group_ids", "in", admins.ids)])
        row._tell(users)

    @api.private
    def _tell(self, users: Any) -> None:
        """Tell ``users`` that this backup failed. Without another module it is among the errors
        in Settings; ``mail`` puts it in their inbox."""

    @api.model
    @api.private
    def _queue_run(self) -> None:
        """Make a backup now, in a job."""
        self.sudo().with_delay(priority=5, description="Back up the database")._run()

    @api.private
    def _summary(self) -> str:
        """In a few words, for the settings page."""
        zone = ZoneInfo(self.env.user.tz or "UTC")
        when = self.date.replace(tzinfo=UTC).astimezone(zone).strftime("%Y-%m-%d %H:%M")
        return (
            f"{when}, {self.size_mb:g} MB"
            if self.state == "done"
            else _("{when}: failed", when=when)
        )

    @api.private
    def _checked(self, report: backup.Report) -> None:
        """Remember what ``modora backup verify`` found."""
        self.sudo().search([("name", "=", report.name)]).write({
            "date_checked": fields.Datetime.now(),
            "problems": "\n".join(report.problems) or False,
        })  # fmt: skip

    # ------------------------------------------------------------ views
    @view(id="backup_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("date"), ui.field("state", widget="badge"), ui.field("size_mb"),
            ui.field("scheduled"), ui.field("date_checked"), ui.field("error"),
            string="Backups", create=False, delete=False,
        )  # fmt: skip

    @view(id="backup_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.sheet(
                ui.group(
                    ui.group(ui.field("state", widget="badge"), ui.field("date"),
                             ui.field("date_done"), ui.field("scheduled")),
                    ui.group(ui.field("name"), ui.field("place"), ui.field("size_mb"),
                             ui.field("date_checked")),
                    ui.field("error", invisible="not error"),
                    ui.field("problems", invisible="not problems"),
                ),
            ),
            string="Backup", create=False, edit=False, delete=False,
        )  # fmt: skip
