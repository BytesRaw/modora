# SPDX-License-Identifier: Apache-2.0
# pyright: reportAttributeAccessIssue=false
"""Automation actions of the ``mail`` addon (PLAN P11.12): post a message, plan an activity,
start a cadence or send an email template, on records of models with a thread."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from modora import _, ui, view
from modora.exceptions import ValidationError
from modora.orm import fields, models

MAIL_KINDS = ("message", "activity", "cadence", "template")


class AutomationActionMail(models.Model):
    _inherit = "sys.automation_action"

    kind = fields.Selection(
        selection_add=[
            ("message", "Post a message"),
            ("activity", "Plan an activity"),
            ("cadence", "Start a cadence"),
            ("template", "Send an email template"),
        ]
    )
    body = fields.Text("Message")
    message_type = fields.Selection(
        [("note", "Internal note"), ("comment", "Message to followers")], default="note"
    )
    activity_kind_id = fields.Many2one("mail.activity.kind", "Activity kind", ondelete="restrict")
    activity_summary = fields.Char("Activity summary")
    activity_days = fields.Integer("Due in (days)", help="Empty: from the activity kind.")
    activity_user_id = fields.Many2one(
        "auth.user", "Assigned to", ondelete="set null", help="Empty: the administrator."
    )
    cadence_id = fields.Many2one("mail.cadence", "Cadence", ondelete="restrict")
    template_id = fields.Many2one("mail.template", "Email template", ondelete="restrict")

    def _describe(self) -> str:
        if self.kind == "message":
            return (self.body or "")[:80]
        if self.kind == "activity":
            return self.activity_summary or self.activity_kind_id.display_name or ""
        if self.kind == "cadence":
            return self.cadence_id.display_name or ""
        if self.kind == "template":
            return self.template_id.display_name or ""
        return super()._describe()

    def _check_kind(self) -> None:
        if self.kind not in MAIL_KINDS:
            return super()._check_kind()
        model_name = self.model
        if model_name in self.env.registry and not hasattr(self.env[model_name], "message_post"):
            raise ValidationError(
                _("{model_name} records have no messages or activities.", model_name=model_name)
            )
        if self.kind == "message" and not (self.body or "").strip():
            raise ValidationError(_("Write the message to post."))
        if self.kind == "activity" and not (self.activity_summary or self.activity_kind_id):
            raise ValidationError(_("An activity needs a summary or a kind."))
        if self.kind == "cadence" and (
            not self.cadence_id or self.cadence_id.model != model_name
        ):  # fmt: skip
            raise ValidationError(
                _("Choose a cadence of {model_name} records.", model_name=model_name)
            )
        if self.kind == "template" and (
            not self.template_id or self.template_id.model != model_name
        ):  # fmt: skip
            raise ValidationError(
                _("Choose an email template of {model_name} records.", model_name=model_name)
            )
        return None

    def _apply(self, records: Any) -> str | None:
        if self.kind not in MAIL_KINDS or not records:
            return super()._apply(records)
        if self.kind == "message":
            for record in records:
                record.message_post(body=self.body or "", message_type=self.message_type)
        elif self.kind == "activity":
            deadline = None
            if self.activity_days:
                deadline = fields.Date.today(self) + timedelta(days=self.activity_days)
            records.activity_schedule(
                summary=self.activity_summary or None, date_deadline=deadline,
                user_id=self.activity_user_id.id or None,
                kind=self.activity_kind_id.id or None,
            )  # fmt: skip
        elif self.kind == "cadence":
            records.cadence_start(self.cadence_id.id)
        elif self.kind == "template":
            records.message_post_with_template(self.template_id.id)
        return None

    @view(id="automation_action_form_mail", inherit_id="base.automation_action_form")
    def _view_form_mail(self) -> Any:
        return ui.inherit(
            ui.inside(
                ui.group(name="settings"),
                ui.field("body", invisible="kind != 'message'"),
                ui.field("message_type", invisible="kind != 'message'"),
                ui.field("activity_kind_id", invisible="kind != 'activity'"),
                ui.field("activity_summary", invisible="kind != 'activity'"),
                ui.field("activity_days", invisible="kind != 'activity'"),
                ui.field("activity_user_id", invisible="kind != 'activity'"),
                ui.field("cadence_id", invisible="kind != 'cadence'"),
                ui.field("template_id", invisible="kind != 'template'"),
            )
        )


def _step_columns() -> list[Any]:
    """The columns of this addon's kinds in the steps of a rule or an action."""
    return [
        ui.field("body", invisible="kind != 'message'"),
        ui.field("activity_kind_id", invisible="kind != 'activity'"),
        ui.field("activity_summary", invisible="kind != 'activity'"),
        ui.field("activity_days", invisible="kind != 'activity'"),
        ui.field("cadence_id", invisible="kind != 'cadence'"),
        ui.field("template_id", invisible="kind != 'template'"),
    ]


class AutomationRuleMail(models.Model):
    _inherit = "sys.automation_rule"

    @view(id="automation_rule_form_mail", inherit_id="base.automation_rule_form")
    def _view_rule_form_mail(self) -> Any:
        steps = ui.xpath("//page[@name='actions']//list", position="inside")
        return ui.inherit(steps(*_step_columns()))


class ActionMail(models.Model):
    _inherit = "sys.action"

    @view(id="action_form_mail", inherit_id="base.action_form")
    def _view_action_form_mail(self) -> Any:
        steps = ui.xpath("//page[@name='steps']//list", position="inside")
        return ui.inherit(steps(*_step_columns()))
