# SPDX-License-Identifier: Apache-2.0
"""Who works on the deals that come in, and how soon they are answered.

Rules take the open deals that nobody owns, in the order of the rules: each finds the deals of
its domain and shares them out among the members of its team, in proportion to their capacities.
The owners, the teams and the messages are written in batch, so the statements of a run depend
on the rules and the members and not on the deals.
"""

from __future__ import annotations

import heapq
from collections import defaultdict
from datetime import datetime
from typing import Any

from modora import _, ui, view
from modora.orm import api, fields, models

from ..domains import check_domains, read_domain

METHODS = [("turns", "By turns"), ("load", "To whom has the fewest open deals")]
BATCH = 10_000
"""Deals a rule shares out in one run; the next run goes on."""
OPEN = [("user_id", "=", False), ("kind", "=", "open")]
ANSWERS = ("call", "meeting", "email")
"""The categories of activities that answer a customer once they are done."""


class CrmAssignmentRule(models.Model):
    _name = "crm.assignment_rule"
    _description = "Assignment rule"
    _order = "sequence, id"

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10, help="The first rule that takes a deal has it.")
    active = fields.Boolean(default=True)
    domain = fields.Text(help="The deals it takes, e.g. [('value', '>', 10000)]. Empty: all "
                         "that nobody owns.")  # fmt: skip
    team_id = fields.Many2one("org.team", string="Team", required=True, ondelete="cascade")
    method = fields.Selection(METHODS, string="Shares out", default="turns", required=True)
    max_open = fields.Integer(string="At most open deals", help="Of one member; who has as many "
                              "gets no more. 0: no limit.")  # fmt: skip
    turns = fields.Json(readonly=True, copy=False)  # {user: what they were given / capacity}
    deal_count = fields.Integer(string="Deals", compute="_compute_deal_count")

    _max_open_positive = models.Constraint("max_open >= 0", "A limit cannot be negative.")

    @api.constrains("domain")
    def _check_domain(self) -> None:
        check_domains(self, "domain")

    def _compute_deal_count(self) -> None:
        rows = self.env["crm.deal"].read_group(
            [("assignment_rule_id", "in", self.ids)], ["assignment_rule_id"], ["__count"]
        )  # fmt: skip
        counts = {row["assignment_rule_id"]: row["__count"] for row in rows}
        for rule in self:
            rule.deal_count = counts.get(rule.id, 0)

    def create(self, vals_list: Any) -> Any:
        rules = super().create(vals_list)
        self.env["sys.cron"]._wake("crm.deal", "_cron_assign")  # it rests without a rule
        return rules

    def write(self, vals: Any) -> bool:
        result = super().write(vals)
        if vals.get("active"):
            self.env["sys.cron"]._wake("crm.deal", "_cron_assign")
        return result

    @api.model
    @api.private
    def _run(self, deal_ids: list[int] | None = None) -> int:
        """Assign the open deals that nobody owns (these, or all); returns how many were. Runs
        one at a time: two would count the same turns."""
        self.env.cr.take_turns("crm.assignment")
        total = 0
        for rule in self.sudo().search([]):
            total += rule._share_out(deal_ids)
        return total

    @api.private
    def _share_out(self, deal_ids: list[int] | None) -> int:
        self.ensure_one()
        members = [
            (member.user_id, member.capacity) for member in self.team_id._assignable_members()
            if member.user_id.has_group("crm.group_own")
        ]  # fmt: skip
        if not members or not self.team_id.active:
            return 0
        domain = [*OPEN, *read_domain(self.env, self.domain)]
        company = self.team_id.company_id
        if company:
            domain.append(("company_id", "=", company.id))
        if deal_ids is not None:
            domain.append(("id", "in", deal_ids))
        deals = self.env["crm.deal"].search(domain, order="id", limit=BATCH)
        if not deals:
            return 0
        shares = self._shares(deals.ids, members)
        now = fields.Datetime.now()
        for user_id, ids in shares.items():
            deals.browse(ids).write({
                "user_id": user_id, "team_id": self.team_id.id, "assignment_rule_id": self.id,
                "date_assigned": now,
            })  # fmt: skip
            deals.browse(ids)._hand_over(user_id)
        return sum(map(len, shares.values()))

    @api.private
    def _shares(self, ids: list[int], members: list[tuple[Any, float]]) -> dict[int, list[int]]:
        """``{user id: deal ids}``. The next deal goes to the member with the lowest
        ``(given + 1) / capacity``, where *given* is what they had of this rule (by turns) or
        their open deals (by load); of equals, to the first in the team."""
        capacity = {user.id: share for user, share in members}
        load: dict[int, int] = dict.fromkeys(capacity, 0)
        if self.method == "load" or self.max_open:
            for row in self.env["crm.deal"].read_group(
                [("user_id", "in", list(capacity)), ("kind", "=", "open")], ["user_id"], ["__count"]
            ):
                load[row["user_id"]] = row["__count"]
        if self.method == "load":
            had = {user: load[user] / capacity[user] for user in capacity}
        else:
            kept = {int(user): turn for user, turn in (self.turns or {}).items()}
            known = [kept[user] for user in capacity if user in kept]
            start = min(known, default=0.0)  # who joins does not have to catch up
            had = {user: kept.get(user, start) for user in capacity}
        order = {user: i for i, user in enumerate(capacity)}
        queue = [(had[user] + 1 / capacity[user], order[user], user) for user in capacity]
        heapq.heapify(queue)
        shares: dict[int, list[int]] = defaultdict(list)
        for id_ in ids:
            while queue and self.max_open and load[queue[0][2]] >= self.max_open:
                heapq.heappop(queue)
            if not queue:  # everybody has enough: the next rule, or the next run
                break
            turn, place, user = queue[0]
            shares[user].append(id_)
            load[user] += 1
            had[user] = turn
            heapq.heapreplace(queue, (turn + 1 / capacity[user], place, user))
        if self.method == "turns":
            low = min(had.values())
            self.turns = {str(user): round(turn - low, 6) for user, turn in had.items()}
        return shares

    @view(id="assignment_rule_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("sequence", widget="handle"), ui.field("name"), ui.field("team_id"),
            ui.field("method"), ui.field("max_open"), ui.field("deal_count"), ui.field("active"),
        )  # fmt: skip

    @view(id="assignment_rule_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(ui.sheet(ui.group(
            ui.group(ui.field("name"), ui.field("domain", placeholder="All that nobody owns"),
                     ui.field("active"), name="what"),
            ui.group(ui.field("team_id"), ui.field("method"), ui.field("max_open"),
                     ui.field("deal_count"), name="who"),
        )))  # fmt: skip


class OrgTeamAnswers(models.Model):
    _inherit = "org.team"

    response_hours = fields.Float(
        string="Answer within (hours)", help="Working hours of the team to answer a new deal that "
        "came in by a form, the API or email. 0: no deadline. For the deals from now on.",
    )  # fmt: skip

    _response_positive = models.Constraint(
        "response_hours >= 0", "A number of hours cannot be negative."
    )

    @view(id="team_form_answers", inherit_id="base.team_form")
    def _view_form_answers(self) -> Any:
        return ui.inherit(ui.after(ui.field("schedule_id"),
                                   ui.field("response_hours", widget="float_time")))  # fmt: skip


class CrmDealAssignment(models.Model):
    _inherit = "crm.deal"

    assignment_rule_id = fields.Many2one("crm.assignment_rule", string="Assigned by",
                                         ondelete="set null", index=True, readonly=True,
                                         copy=False)  # fmt: skip
    date_assigned = fields.Datetime(string="Assigned on", readonly=True, copy=False)
    date_inquiry = fields.Datetime(string="Came in on", readonly=True, copy=False)
    response_due = fields.Datetime(string="Answer due", compute="_compute_response_due",
                                   store=True, index=True)  # fmt: skip
    responded_at = fields.Datetime(string="Answered on", readonly=True, copy=False)
    response_time = fields.Float(string="Answered after (hours)", readonly=True, copy=False,
                                 help="Working hours of the team.")  # fmt: skip
    is_response_late = fields.Boolean(string="Answer late", compute="_compute_is_response_late",
                                      search="_search_is_response_late")  # fmt: skip

    def write(self, vals: Any) -> bool:
        if "user_id" in vals and "assignment_rule_id" not in vals:  # by hand
            vals = {**vals, "assignment_rule_id": False,
                    "date_assigned": fields.Datetime.now() if vals["user_id"] else False}  # fmt: skip
        return super().write(vals)

    @api.private
    def _assignment_needed(self) -> Any:
        found = self.env["crm.assignment_rule"].sudo().search_count([], limit=1)
        return fields.Datetime.now() if found else None

    @api.model
    @api.private
    @api.needed("_assignment_needed")
    def _cron_assign(self) -> int:
        return self.env["crm.assignment_rule"]._run()

    @api.private
    def _ask_assignment(self) -> None:
        """Have the rules look at the deals nobody owns soon: one job, whatever is waiting."""
        jobs = self.env["sys.job"].sudo()
        mine = [("model", "=", self._name), ("method", "=", "_cron_assign"),
                ("state", "=", "pending")]  # fmt: skip
        if self.env["crm.assignment_rule"].sudo().search_count([], limit=1) and not (
            jobs.search_count(mine, limit=1)
        ):
            self.browse().sudo().with_delay(priority=5, description="Assign deals")._cron_assign()

    @api.automatable
    @api.batch_action("Assign", icon="users", sequence=5, groups="crm.group_all")
    def action_assign(self) -> bool:
        """Let the assignment rules find an owner for those of the deals that have none."""
        self.check_access("write")
        self.env["crm.assignment_rule"]._run(self.ids)
        return True

    @api.private
    def _capture_deals(self, rows: list[dict[str, Any]]) -> None:
        super()._capture_deals(rows)  # type: ignore[misc]
        new = self.browse([row["deal_id"] for row in rows if row["result"] == "new"])
        if new:
            new._put({"date_inquiry": fields.Datetime.now()})
            if any(not deal.user_id for deal in new):
                new._ask_assignment()

    # ------------------------------------------------------------ answers
    @api.depends("date_inquiry", "team_id")
    def _compute_response_due(self) -> None:
        weeks: dict[Any, Any] = {}
        for deal in self:
            team = deal.team_id
            hours = team.response_hours
            if not deal.date_inquiry or not hours:
                deal.response_due = False
                continue
            if team not in weeks:
                weeks[team] = _week(team)
            deal.response_due = weeks[team].add_hours(deal.date_inquiry, hours)

    @api.depends("response_due", "responded_at", "kind")
    def _compute_is_response_late(self) -> None:
        now = fields.Datetime.now()
        for deal in self:
            deal.is_response_late = bool(
                deal.kind == "open" and not deal.responded_at and deal.response_due
                and deal.response_due < now
            )  # fmt: skip

    def _search_is_response_late(self, operator: str, value: Any) -> list[Any]:
        if operator != "=" or not value:
            raise ValueError("is_response_late: only = True is supported")
        return [("kind", "=", "open"), ("responded_at", "=", False),
                ("response_due", "<", fields.Datetime.now())]  # fmt: skip

    @api.private
    def _answered(self) -> None:
        """A colleague wrote to, called or met the customer."""
        now = fields.Datetime.now()
        weeks: dict[Any, Any] = {}
        for deal in self.sudo().filtered(lambda d: d.date_inquiry and not d.responded_at):
            if deal.team_id not in weeks:
                weeks[deal.team_id] = _week(deal.team_id)
            hours = weeks[deal.team_id].hours_between(deal.date_inquiry, now)
            deal._put({"responded_at": now, "response_time": round(hours, 2)})

    @api.private
    def _message_post(self, **values: Any) -> Any:
        message = super()._message_post(**values)  # type: ignore[misc]
        # what automation and cadences send is no answer yet
        if values.get("message_type") in ("comment", "email") and not self.env.su:
            self._answered()
        return message

    @api.automatable
    def tell_answer_is_late(self) -> bool:
        """Tell the owner and the leader of the team that nobody answered yet."""
        self.check_access("write")
        self.env["mail.inbox"]._notify(
            {"user_id": user.id, "kind": "activity", "res_model": self._name, "res_id": deal.id,
             "record_name": deal.name, "summary": _("Nobody answered %s yet", deal.name)}
            for deal in self if deal.is_response_late
            for user in deal.user_id | deal.team_id.sudo().leader_id
        )  # fmt: skip
        return True

    @view(id="deal_form_assignment", inherit_id="crm.deal_form")
    def _view_form_assignment(self) -> Any:
        return ui.inherit(
            ui.after(ui.field("is_stale"), ui.field("is_response_late", widget="badge",
                     options={"tone": "red"}, invisible="not is_response_late")),
            ui.xpath("//group[@name='link']", "after")(ui.group(
                ui.field("date_inquiry"), ui.field("response_due"), ui.field("responded_at"),
                ui.field("response_time"), name="answer", invisible="not date_inquiry",
            )),
            ui.xpath("//group[@name='other']")(
                ui.field("assignment_rule_id"), ui.field("date_assigned"),
            ),
        )  # fmt: skip

    @view(id="deal_kanban_assignment", inherit_id="crm.deal_kanban")
    def _view_kanban_assignment(self) -> Any:
        return ui.inherit(
            ui.before(ui.field("is_stale"), ui.field(
                "is_response_late", widget="badge", options={"tone": "red"},
                invisible="not is_response_late",
            )),
            ui.xpath("//div[@class='md-card-tags']", "attributes",
                     invisible="not label_ids and not is_stale and not is_response_late"),
        )  # fmt: skip

    @view(id="deal_search_assignment", inherit_id="crm.deal_search")
    def _view_search_assignment(self) -> Any:
        return ui.inherit(ui.xpath("//filter[@name='stale']", "after")(
            ui.filter("waiting", "Waiting for an answer",
                      domain=[("date_inquiry", "!=", False), ("responded_at", "=", False),
                              ("kind", "=", "open")]),
            ui.filter("answer_late", "Answer late", domain=[("is_response_late", "=", True)]),
        ))  # fmt: skip


class MailActivityAnswers(models.Model):
    _inherit = "mail.activity"

    def action_done(self, feedback: str | None = None) -> bool:
        answers = self.sudo().filtered(
            lambda a: a.res_model == "crm.deal" and a.kind_id.category in ANSWERS
        )
        deals = self.env["crm.deal"].browse(sorted(set(answers.mapped("res_id"))))
        result = super().action_done(feedback)  # type: ignore[misc]
        deals.exists()._answered()
        return result


class _Always:
    """A team without any schedule works all the time."""

    @staticmethod
    def add_hours(start: datetime, hours: float) -> datetime:
        from datetime import timedelta

        return start + timedelta(hours=hours)

    @staticmethod
    def hours_between(start: datetime, end: datetime) -> float:
        return (end - start).total_seconds() / 3600


def _week(team: Any) -> Any:
    """The working week of a team (or none), for any number of moments."""
    schedule = team._schedule() if team else None
    return schedule._work_week() if schedule and schedule.hours_ids else _Always
