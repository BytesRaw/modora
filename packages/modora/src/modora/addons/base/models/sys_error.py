# SPDX-License-Identifier: Apache-2.0
"""What went wrong, for administrators (*Errors* in Settings): failed requests, failed jobs and
errors of the browser, equal ones as one row with a count.

Rows are written by :mod:`modora.error_log`, which listens to the server log. *Done* puts an
error aside; when it happens again it is back. Rows are deleted 30 days after the error was
seen last."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from modora import _, ui, view
from modora.orm import api, fields, models

SOURCES = [("server", "Server"), ("job", "Job"), ("client", "Browser")]
KEEP_DAYS = 30


class SysError(models.Model):
    _name = "sys.error"
    _description = "Error"
    _order = "last_date desc, id desc"
    _rec_name = "message"

    message = fields.Text(readonly=True)
    kind = fields.Char(readonly=True, help="The class of the exception.")
    source = fields.Selection(SOURCES, "Where from", readonly=True)
    place = fields.Char("Doing what", readonly=True,
                        help="The request, the job or the page, the last time.")  # fmt: skip
    module = fields.Char(readonly=True, help="The module whose code failed, when it is in one.")
    line = fields.Char("In the code", readonly=True)
    traceback = fields.Text("Details", readonly=True)
    count = fields.Integer("Times", default=1, readonly=True)
    first_date = fields.Datetime("First", readonly=True)
    last_date = fields.Datetime("Last", readonly=True, index=True)
    user_id = fields.Many2one("auth.user", string="User", ondelete="set null", readonly=True,
                              help="Who ran into it last.")  # fmt: skip
    advice = fields.Text("What to do", compute="_compute_advice")
    fingerprint = fields.Char(required=True, readonly=True)
    active = fields.Boolean("Open", default=True, readonly=True)

    _fingerprint_unique = models.UniqueIndex("fingerprint", message="An error is one row.")

    @api.depends("source", "module", "kind")
    def _compute_advice(self) -> None:
        for error in self:
            if error.source == "client":
                text = _("It happened in the browser. Open the page and do the same again.")
            elif error.source == "job":
                text = _("The job stopped trying. Once the cause is gone, start it again in "
                         "Technical, Jobs.")  # fmt: skip
            elif error.kind in (
                "OperationalError",
                "ConnectionLost",
                "Unreachable",
                "TimeoutError",
            ):
                text = _("The database or another server did not answer. See if it runs.")
            else:
                text = _("Nothing was saved. Doing the same again will probably fail again.")
            if error.module:
                text += " " + _("The code is in the module {module}: send its author the details.",
                                module=error.module)  # fmt: skip
            error.advice = text

    @api.batch_action("Done", icon="check", access="read")
    def action_done(self) -> bool:
        """Put the errors aside until they happen again."""
        self.check_access("read")
        self.sudo().write({"active": False})
        return True

    @api.model
    @api.private
    def _gc(self) -> int:
        limit = fields.Datetime.now() - timedelta(days=KEEP_DAYS)
        old = self.with_context(active_test=False).search([("last_date", "<", limit)])
        old.unlink()
        return len(old)

    @view(id="error_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("last_date"), ui.field("source"), ui.field("message"), ui.field("place"),
            ui.field("count"), ui.field("user_id"), ui.field("module", optional="hide"),
            ui.field("first_date", optional="hide"), create=False,
        )  # fmt: skip

    @view(id="error_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(ui.button("action_done", string="Done", invisible="not active")),
            ui.sheet(
                ui.group(ui.field("advice"), name="what"),
                ui.group(
                    ui.group(ui.field("source"), ui.field("place"), ui.field("user_id"),
                             *(ui.field(name, invisible=f"not {name}")
                               for name in ("module", "line", "kind")),
                             name="where"),
                    ui.group(ui.field("count"), ui.field("first_date"), ui.field("last_date"),
                             name="when"),
                ),
                ui.notebook(ui.page("Details", ui.field("traceback", nolabel=True),
                                    name="details")),
            ),
            create=False, edit=False,
        )  # fmt: skip

    @view(id="error_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("message"), ui.field("place"), ui.field("user_id"), ui.field("module"),
            *(ui.filter(key, label, domain=[("source", "=", key)]) for key, label in SOURCES),
            ui.separator(),
            ui.filter("done", "Done", domain=[("active", "=", False)]),
            ui.group_by("source"), ui.group_by("module"),
        )  # fmt: skip
