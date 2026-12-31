# SPDX-License-Identifier: Apache-2.0
"""Teams: groups of users who share work, with each member's role, capacity and whether they
take part in assignments (apps assign records to teams and their members)."""

from __future__ import annotations

from typing import Any

from modora import ui, view
from modora.orm import api, fields, models

ROLES = [("member", "Member"), ("lead", "Lead")]


def _default_company(model: Any) -> Any:
    return model.env.company.id or False


class OrgTeam(models.Model):
    _name = "org.team"
    _description = "Team"
    _custom_fields = True
    _order = "sequence, name, id"

    name = fields.Char(required=True, translate=True)
    active = fields.Boolean(default=True)
    sequence = fields.Integer(default=10)
    company_id = fields.Many2one("org.company", string="Company", default=_default_company)
    leader_id = fields.Many2one("auth.user", string="Leader")
    schedule_id = fields.Many2one("org.schedule", string="Working schedule",
                                  help="Empty: the company's schedule.")  # fmt: skip
    member_ids = fields.One2many("org.team.member", "team_id", string="Members", copy=True)
    member_count = fields.Integer(string="Members", compute="_compute_member_count")
    description = fields.Text()

    @api.depends("member_ids")
    def _compute_member_count(self) -> None:
        for team in self:
            team.member_count = len(team.member_ids)

    @api.model
    @api.private
    def _teams_of(self, user_ids: Any) -> dict[int, int]:
        """``{user id: team id}``: the first team each user is in, else the first they lead."""
        users = list(user_ids)
        if not users:
            return {}
        teams = self.sudo().search(
            ["|", ("member_ids.user_id", "in", users), ("leader_id", "in", users)]
        )  # fmt: skip
        result: dict[int, int] = {}
        for team in teams:
            for member in team.member_ids:
                result.setdefault(member.user_id.id, team.id)
        for team in teams:
            result.setdefault(team.leader_id.id, team.id)
        return {user: result[user] for user in users if user in result}

    @api.private
    def _schedule(self) -> Any:
        """The team's working schedule, else its company's, else the standard one."""
        self.ensure_one()
        if self.schedule_id:
            return self.schedule_id
        schedules = self.env["org.schedule"]
        if self.company_id:
            schedules = schedules.with_company(self.company_id)
        return schedules._default_schedule()

    @api.private
    def _assignable_members(self) -> Any:
        """Members taking part in assignments, with a capacity, in team order."""
        return self.mapped("member_ids").filtered(
            lambda m: m.active_assignment and m.capacity > 0 and m.user_id.active
        )

    @view(id="team_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("sequence", widget="handle"), ui.field("name"),
                       ui.field("leader_id"), ui.field("member_count"),
                       ui.field("company_id"), ui.custom_fields())  # fmt: skip

    @view(id="team_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.sheet(
                ui.group(
                    ui.group(ui.field("name"), ui.field("leader_id"), ui.custom_fields(), name="main"),
                    ui.group(ui.field("company_id"), ui.field("schedule_id"), name="settings"),
                ),
                ui.notebook(
                    ui.page("Members", ui.field("member_ids", ui.list(
                        ui.field("user_id"), ui.field("role"), ui.field("capacity"),
                        ui.field("active_assignment"), ui.custom_fields(), editable="bottom",
                    ), nolabel=True), name="members"),
                    ui.page("Description", ui.field("description", nolabel=True),
                            name="description"),
                ),
            )
        )  # fmt: skip

    @view(id="team_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("name"), ui.field("leader_id"),
            ui.filter("archived", "Archived", domain=[("active", "=", False)]),
            ui.group_by("company_id"), ui.custom_fields(),
        )  # fmt: skip


class OrgTeamMember(models.Model):
    _name = "org.team.member"
    _description = "Team member"
    _custom_fields = True
    _order = "team_id, id"
    _rec_name = "user_id"

    team_id = fields.Many2one("org.team", string="Team", required=True, ondelete="cascade",
                              index=True)  # fmt: skip
    user_id = fields.Many2one("auth.user", string="User", required=True, ondelete="cascade",
                              index=True)  # fmt: skip
    role = fields.Selection(ROLES, default="member", required=True)
    capacity = fields.Float(default=1.0, help="Share of the team's assignments: 1 is a full "
                            "share, 0.5 half of one, 0 none.")  # fmt: skip
    active_assignment = fields.Boolean(string="Takes assignments", default=True)

    _unique = models.UniqueIndex("team_id", "user_id", message="The user is already a member.")
    _capacity = models.Constraint("capacity >= 0", "A capacity cannot be negative.")
