# SPDX-License-Identifier: Apache-2.0
# pyright: reportAttributeAccessIssue=false
"""Ora's toolbox, and pending actions: tool calls that change data or send something out wait
here until their user approves or declines them."""

from __future__ import annotations

from typing import Any

from modora import _, _for, ui, view
from modora.addons.ai.actions import action_tools
from modora.addons.ai.tools import AiTool, base_tools, builder_tools, method_tools, search_tools
from modora.exceptions import UserError
from modora.orm import api, fields, models

STATES = [
    ("pending", "Waiting for approval"),
    ("approved", "Approved"),
    ("declined", "Declined"),
    ("done", "Done"),
    ("failed", "Failed"),
]


class AiToolbox(models.AbstractModel):
    _name = "ai.toolbox"
    _description = "Ora's tools"

    @api.private
    def _tools(self) -> list[AiTool]:
        """The tools offered to the model (extend with ``super()``): the base set, what the
        user's screens offer (:mod:`modora.addons.ai.actions`), saving searches, the methods marked ``@api.tool`` on models the user may read, and for
        administrators the tools that build without code (custom fields, automation rules)."""
        tools = [*base_tools(), *action_tools(self.env), *search_tools(), *method_tools(self.env)]
        if self.env.user.has_group("base.group_admin"):
            tools.extend(builder_tools())
        return tools


class AiAction(models.Model):
    _name = "ai.action"
    _description = "Action proposed by Ora"
    _order = "id"

    run_id = fields.Many2one("ai.run", string="Run", required=True, ondelete="cascade",
                             index=True)  # fmt: skip
    chat_id = fields.Many2one("ai.chat", string="Chat", ondelete="cascade", index=True)
    user_id = fields.Many2one("auth.user", string="User", required=True, ondelete="cascade",
                              index=True)  # fmt: skip
    tool = fields.Char(required=True)
    call_id = fields.Char(required=True, help="The model's id of the tool call.")
    arguments = fields.Json()
    summary = fields.Text(help="The exact change, as shown to the user.")
    state = fields.Selection(STATES, required=True, default="pending")
    result = fields.Text()
    date_done = fields.Datetime("Decided on")

    def approve(self) -> bool:
        """Run the actions (Ora continues once every action of its turn is decided)."""
        return self._decide("approved")

    def decline(self) -> bool:
        """Do not run the actions; Ora is told so and continues."""
        return self._decide("declined")

    @api.private
    def _push(self, user_ids: list[int]) -> int:
        """Tell the devices of these users of what still waits for their approval (a job)."""
        waiting = (
            self.sudo()
            .exists()
            .filtered(lambda action: action.state == "pending" and action.user_id.id in user_ids)
        )
        by_run: dict[int, list[Any]] = {}
        for action in waiting:
            by_run.setdefault(action.run_id.id, []).append(action)
        return self.env["mail.device"]._send(
            {
                "user_id": actions[0].user_id.id,
                "kind": "approval",
                "tag": f"approval-{run_id}",
                "who": _for(actions[0].user_id.lang, "Something waits for your approval"),
                "title": _for(
                    actions[0].user_id.lang,
                    "{name} waits for your approval",
                    name=actions[0].chat_id._ora_name(),
                ),
                "body": " · ".join(action.summary or action.tool for action in actions),
                "url": "/web?ora=open",
            }
            for run_id, actions in by_run.items()
        )

    @api.private
    def _decide(self, state: str) -> bool:
        self.check_access("read")  # the owner's only (record rule)
        if any(action.user_id.id != self.env.uid for action in self) and not self.env.su:
            raise UserError(_("Only the user Ora works for decides its actions."))
        pending = self.filtered(lambda action: action.state == "pending")
        if not pending:
            return False
        pending.sudo().write({"state": state, "date_done": fields.Datetime.now()})
        for run in pending.mapped("run_id"):
            run.with_env(self.env)._resume_when_decided()
        return True

    @view(id="action_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("create_date"), ui.field("tool"), ui.field("summary"),
                       ui.field("state"), create=False, delete=False)  # fmt: skip

    @view(id="action_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(
                ui.button("approve", string="Approve", invisible="state != 'pending'"),
                ui.button("decline", string="Decline", invisible="state != 'pending'"),
                ui.field("state", widget="statusbar"),
            ),
            ui.sheet(
                ui.group(ui.group(ui.field("tool"), ui.field("chat_id"), name="action"),
                         ui.group(ui.field("date_done"), name="dates")),
                ui.field("summary"), ui.field("arguments"), ui.field("result"),
            ),
            create=False, edit=False, delete=False,
        )  # fmt: skip


class MailDeviceAi(models.Model):
    _inherit = "mail.device"

    @api.private
    def _push_kinds(self) -> list[tuple[str, str]]:
        return [*super()._push_kinds(), ("approval", _("What Ora wants you to approve"))]


class SysAuditAi(models.Model):
    _inherit = "sys.audit"

    event = fields.Selection(selection_add=[("ai", "Change made by Ora")])
