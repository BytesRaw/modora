# SPDX-License-Identifier: Apache-2.0
"""When somebody is asked, and who."""

from __future__ import annotations

from dataclasses import dataclass
from html import escape
from typing import Any

from modora import _, ui, view
from modora.exceptions import UserError, ValidationError
from modora.orm import Command, api, fields, models
from modora.tools import amounts
from modora.tools.formatting import format_amount

WHO = [("leader", "The leader of the team"), ("people", "One of these people")]


@dataclass(frozen=True, slots=True)
class Part:
    """One line of what is approved: its category, its amount in the company's currency, and
    how much less than usual it costs (percent)."""

    category_id: int
    amount: float
    discount: float = 0.0


def _models(model: Any) -> list[tuple[str, str]]:
    """The documents that ask for approval."""
    return sorted(
        (name, cls._description or name) for name, cls in model.env.registry.models.items()
        if "approval_state" in cls._fields and not cls._abstract
    )  # fmt: skip


class ApprovalRule(models.Model):
    _name = "approval.rule"
    _inherit = "mail.thread"
    _description = "Approval rule"
    _order = "sequence, id"

    name = fields.Char(required=True, tracking=True, help="Shown to whoever has to wait for it.")
    active = fields.Boolean(default=True, tracking=True)
    sequence = fields.Integer(default=10, help="Who is asked first, when several rules fit.")
    model = fields.Selection(_models, string="For", required=True, index=True, tracking=True)
    company_id = fields.Many2one("org.company", string="Company", required=True,
                                 default=lambda self: self.env.company.id or False,
                                 ondelete="cascade")  # fmt: skip
    currency_id = fields.Many2one(related="company_id.currency_id", string="Currency")
    amount_from = fields.Monetary(string="From amount", tracking=True,
                                  help="Without taxes. 0: any amount.")  # fmt: skip
    discount_from = fields.Float(string="From discount (%)", digits=(6, 2), tracking=True,
                                 help="On any line, also as a lower price typed by hand. "
                                      "0: with or without one.")  # fmt: skip
    category_ids = fields.Many2many("catalog.category", string="Product categories",
                                    help="Only what is bought or sold of these, and of those "
                                         "below them, counts. Empty: everything.")  # fmt: skip
    team_ids = fields.Many2many("org.team", string="Teams", help="Empty: all teams.")
    who = fields.Selection(WHO, string="Approved by", default="people", required=True,
                           tracking=True)  # fmt: skip
    user_ids = fields.Many2many("auth.user", string="People",
                                help="Any one of them decides. For a leader: who is asked when "
                                     "the leader asks, or the team has none.")  # fmt: skip
    summary = fields.Char(string="When", compute="_compute_summary")

    _amount_positive = models.Constraint("amount_from >= 0", "An amount is not less than zero.")
    _discount_range = models.Constraint("discount_from >= 0 AND discount_from <= 100",
                                        "A discount is between 0 and 100%.")  # fmt: skip

    @api.depends("amount_from", "discount_from", "category_ids", "team_ids", "currency_id")
    def _compute_summary(self) -> None:
        for rule in self:
            parts = []
            if rule.amount_from:
                amount = format_amount(rule.amount_from, rule.currency_id.sudo(), self.env.lang)
                parts.append(_("from {amount}", amount=amount))
            if rule.discount_from:
                parts.append(_("from {percent}% discount", percent=f"{rule.discount_from:g}"))
            parts += [", ".join(rule[name].mapped("name")) for name in ("category_ids", "team_ids")
                      if rule[name]]  # fmt: skip
            rule.summary = "; ".join(parts) or _("Always")

    @api.constrains("who", "user_ids")
    def _check_people(self) -> None:
        for rule in self:
            if rule.who == "people" and not rule.user_ids:
                raise ValidationError(_("{rule}: say who approves.", rule=rule.name))

    def create(self, vals_list: Any) -> Any:
        """The first rule shows the app to everybody."""
        rules = super().create(vals_list)
        app, users = (
            self.env.ref(name).sudo() for name in ("approvals.group_app", "base.group_user")
        )
        if rules and app not in users.implied_ids:
            users.write({"implied_ids": [Command.link(app.id)]})
        return rules

    def write(self, vals: Any) -> bool:
        """Who approves is logged, as the other limits of a rule are."""
        before = {rule.id: set(rule.user_ids.ids) for rule in self} if "user_ids" in vals else {}
        result = super().write(vals)
        self._message_log_many({
            rule.id: f"<p>{escape(_('Approved by: {names}', names=names))}</p>"
            for rule in self if rule.id in before and set(rule.user_ids.ids) != before[rule.id]
            for names in [", ".join(rule.user_ids.sudo().mapped("name")) or "\u2013"]
        })  # fmt: skip
        return result

    # ------------------------------------------------------------ used by the mixin
    @api.private
    def _fitting(self, records: Any) -> dict[int, Any]:
        """``{record id: the rules that fit it}``, in their order. The number of queries does
        not grow with the records."""
        if not self:
            return {}
        parts = records._approval_parts(discounts=any(self.mapped("discount_from")))
        below = {
            rule.id: set(self.env["catalog.category"].sudo().search(
                [("id", "child_of", rule.category_ids.ids)]).ids)
            for rule in self if rule.category_ids
        }  # fmt: skip
        found: dict[int, Any] = {}
        for record in records:
            fits = [
                rule.id for rule in self
                if rule.company_id == record.company_id
                and (not rule.team_ids or record._approval_team() in rule.team_ids)
                and rule._fits(parts[record.id], below.get(rule.id))
            ]  # fmt: skip
            if fits:
                found[record.id] = self.browse(fits)
        return found

    @api.private
    def _fits(self, parts: list[Part], categories: set[int] | None) -> bool:
        if categories is not None:
            parts = [part for part in parts if part.category_id in categories]
            if not parts:
                return False
        if self.amount_from and amounts.add([part.amount for part in parts]) < self.amount_from:
            return False
        return not self.discount_from or any(
            round(part.discount, 2) >= self.discount_from for part in parts
        )

    @api.private
    def _approvers(self, record: Any, nobody: Any) -> Any:
        """Who may approve ``record`` by this rule; never one of ``nobody``."""
        self.ensure_one()
        leader = record._approval_team().leader_id if self.who == "leader" else self.user_ids
        for people in (leader, self.user_ids):
            left = people.filtered("active") - nobody
            if left:
                return left
        raise UserError(
            _("{record} needs an approval by the rule “{rule}”, and nobody else than who asks is "
              "left to give it. Ask an administrator to add somebody to the rule.",
              record=record.display_name, rule=self.name)
        )  # fmt: skip

    # ------------------------------------------------------------ views
    @view(id="rule_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("sequence", widget="handle"), ui.field("name"), ui.field("model"),
            ui.field("summary"), ui.field("who"),
            ui.field("user_ids", widget="many2many_tags", optional="show"),
            ui.field("company_id", optional="hide"),
        )  # fmt: skip

    @view(id="rule_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.sheet(
                ui.group(
                    ui.group(
                        ui.field("name", placeholder="Orders over 1,000"), ui.field("model"),
                        ui.field("company_id"), ui.field("active"), name="main",
                    ),
                    ui.group(
                        ui.field("who"),
                        ui.field("user_ids", widget="many2many_tags",
                                 required="who == 'people'"),
                        string="Who approves", name="who",
                    ),
                ),
                ui.group(
                    ui.group(ui.field("amount_from"), ui.field("discount_from"),
                             string="From", name="limits"),
                    ui.group(ui.field("category_ids", widget="many2many_tags"),
                             ui.field("team_ids", widget="many2many_tags"),
                             string="Only for", name="scope"),
                ),
            ),
            ui.chatter(),
        )  # fmt: skip

    @view(id="rule_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("name"), ui.field("model"), ui.field("user_ids"),
            ui.filter("archived", "Archived", domain=[("active", "=", False)]),
            ui.group_by("model"),
        )  # fmt: skip
