# SPDX-License-Identifier: Apache-2.0
"""Checks of the chains: whether what is posted is still what was posted."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import sqlalchemy as sa

from modora import _, _for, ui, view
from modora.exceptions import UserError
from modora.orm import api, fields, models
from modora.tools.amounts import add

from . import chain

STATES = [("waiting", "Waits"), ("fine", "As posted"), ("broken", "Changed")]
AT_ONCE = 20_000
"""More entries than this are checked by a job."""
PAGE = 1_000
MAX_PROBLEMS = 20


class AccountingCheck(models.Model):
    _name = "accounting.check"
    _description = "Check of a journal"
    _order = "date desc, id desc"

    date = fields.Datetime(string="Checked on", required=True, readonly=True,
                           default=fields.Datetime.now)  # fmt: skip
    journal_id = fields.Many2one("accounting.journal", string="Journal", required=True,
                                 readonly=True, index=True, ondelete="cascade")  # fmt: skip
    company_id = fields.Many2one(related="journal_id.company_id", store=True, string="Company")
    user_id = fields.Many2one("auth.user", string="Checked by", readonly=True,
                              ondelete="set null", help="Empty: by the schedule.")  # fmt: skip
    state = fields.Selection(STATES, string="Result", default="waiting", required=True,
                             readonly=True)  # fmt: skip
    entries = fields.Integer(readonly=True)
    last_number = fields.Char(string="Last entry", readonly=True)
    last_hash = fields.Char(string="Last hash", readonly=True,
                            help="Write it down outside the system: as long as it is the one of "
                                 "this entry, nothing before it was changed.")  # fmt: skip
    problems = fields.Text(string="What does not fit", readonly=True)

    def _compute_display_name(self) -> None:
        for check in self:
            check.display_name = check.journal_id.sudo().display_name or ""

    def write(self, vals: Any) -> bool:
        if any(check.state != "waiting" for check in self.sudo()):
            raise UserError(_("The result of a check stays as it is."))
        return super().write(vals)

    # ------------------------------------------------------------ running
    @api.model
    @api.private
    def _order_check(self, journals: Any, by_schedule: bool = False) -> Any:
        """Check ``journals``, at once or, when they are long, by a job."""
        checks = self.sudo().create([
            {"journal_id": journal.id, "user_id": not by_schedule and self.env.uid}
            for journal in journals
        ])  # fmt: skip
        for check in checks:
            if check.journal_id.last_position > AT_ONCE:
                check.with_delay(description="Check a journal")._run()
            else:
                check._run()
        return checks

    @api.model
    @api.private
    def _cron_check(self) -> None:
        """Every journal with posted entries; the managers hear of what does not fit."""
        journals = self.env["accounting.journal"].sudo().with_context(active_test=False)
        self._order_check(journals.search([("last_position", ">", 0)]), by_schedule=True)

    @api.private
    def _run(self) -> None:
        for check in self.filtered(lambda check: check.state == "waiting"):
            journal = check.journal_id.sudo()
            journal.invalidate_recordset(["last_position", "last_hash"])
            found = check._problems()
            problems: list[str] = []
            for problem in found["problems"]:
                if len(problems) == MAX_PROBLEMS:
                    problems.append("…")
                    break
                problems.append(problem)
            check.write({
                "entries": found["entries"], "last_number": found["number"],
                "last_hash": found["hash"], "problems": "\n".join(problems) or False,
                "state": "broken" if problems else "fine",
            })  # fmt: skip
            if problems:
                check._tell()

    @api.private
    def _problems(self) -> dict[str, Any]:
        """Go along the chain of the journal: how many entries, the last one, and what is not
        as it was posted. A changed entry is told once: the next ones are compared with the hash
        it has."""
        journal = self.journal_id.sudo()
        found: dict[str, Any] = {"entries": 0, "number": False, "hash": False, "problems": []}
        problems = found["problems"]
        place, before = 0, None
        for entry, lines in self._posted(journal):
            name = entry["number"] or f"#{entry['id']}"
            place += 1
            if entry["position"] != place:
                problems.append(_("{entry}: an entry before it is missing.", entry=name))
                place = entry["position"] or place
            if entry["hash"] != chain.digest(before, entry, lines):
                problems.append(_("{entry}: what was booked is not what was posted.", entry=name))
            if not lines or add([x["debit"] for x in lines] + [-x["credit"] for x in lines]):
                problems.append(_("{entry}: debit and credit are not equal.", entry=name))
            if any(line[key] != entry[key] for line in lines for key in chain.COPIES):
                problems.append(_("{entry}: a line says another day, journal, company or status.",
                                  entry=name))  # fmt: skip
            before = entry["hash"]
            found |= {"entries": found["entries"] + 1, "number": entry["number"], "hash": before}
        if (place, before or None) != (journal.last_position, journal.last_hash or None):
            problems.append(_("The last entries are missing: {number} were posted.",
                              number=journal.last_position))  # fmt: skip
        return found

    @api.private
    def _posted(self, journal: Any) -> Iterator[tuple[Any, list[Any]]]:
        """The posted entries of ``journal`` with their lines, in their order, as the database
        has them."""
        self.env.flush_all()
        table = self.env["accounting.entry"]._sa_table
        columns = [table.c[name] for name in ("id", "state", "hash", *chain.ENTRY)]
        place, seen = sa.func.coalesce(table.c.position, 0), (-1, 0)
        while True:
            stmt = (
                sa.select(*columns)
                .where(table.c.journal_id == journal.id, table.c.state == "posted",
                       sa.or_(place > seen[0], sa.and_(place == seen[0], table.c.id > seen[1])))
                .order_by(place, table.c.id)
                .limit(PAGE)
            )  # fmt: skip
            page = self.env.cr.execute(stmt).mappings().all()
            lines = chain.lines_of(self.env, [entry["id"] for entry in page]) if page else {}
            for entry in page:
                yield entry, lines.get(entry["id"], [])
            if len(page) < PAGE:
                return
            seen = (page[-1]["position"] or 0, page[-1]["id"])

    @api.private
    def _tell(self) -> None:
        """Tell those who manage the books of the company."""
        group = self.env.ref("accounting.group_manager").id
        users = self.env["auth.user"].sudo().search([("company_ids", "in", self.company_id.ids)])
        users = users.filtered(lambda user: group in user._effective_group_ids())
        self.env["mail.inbox"]._notify(
            {"user_id": user.id, "kind": "warning", "res_model": self._name, "res_id": self.id,
             "record_name": self.journal_id.name,
             "summary": _for(user.lang, "Posted entries of {journal} were changed",
                             journal=self.journal_id.name)}
            for user in users
        )  # fmt: skip

    # ------------------------------------------------------------ views
    @view(id="check_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("date"), ui.field("journal_id"), ui.field("state", widget="badge"),
            ui.field("entries"), ui.field("last_number"), ui.field("last_hash", optional="show"),
            ui.field("problems"), ui.field("user_id", optional="hide"),
            create=False, delete=False,
        )  # fmt: skip

    @view(id="check_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.sheet(
                ui.group(
                    ui.group(ui.field("journal_id"), ui.field("date"),
                             ui.field("user_id", invisible="not user_id"), name="what"),
                    ui.group(ui.field("state", widget="badge"), ui.field("entries"),
                             ui.field("last_number"), name="result"),
                ),
                ui.field("last_hash"),
                ui.field("problems", invisible="not problems"),
            ),
            create=False, delete=False, edit=False,
        )  # fmt: skip

    @view(id="check_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("journal_id"), ui.field("date"),
            ui.filter("broken", "Changed", domain=[("state", "=", "broken")]),
            ui.group_by("journal_id"), ui.group_by("state"),
        )  # fmt: skip
