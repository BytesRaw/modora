# SPDX-License-Identifier: Apache-2.0
"""Views of the mail models (Settings > Technical > Email)."""

from __future__ import annotations

from typing import Any

from modora import models, ui, view


class MessageViews(models.Model):
    _inherit = "mail.message"

    @view(id="message_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("date"), ui.field("record_name"), ui.field("subject"),
            ui.field("author_id"), ui.field("message_type"),
            ui.field("email_state", widget="badge"), create=False,
        )  # fmt: skip

    @view(id="message_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(ui.button("retry_send", string="Send again",
                                invisible="email_state != 'failed'")),
            ui.sheet(
                ui.group(
                    ui.group(ui.field("subject"), ui.field("res_model"), ui.field("res_id"),
                             ui.field("record_name"), ui.field("message_type"), name="message"),
                    ui.group(ui.field("date"), ui.field("author_id"), ui.field("email_from"),
                             ui.field("email_to"), ui.field("email_state"),
                             ui.field("message_id"), name="email"),
                ),
                ui.notebook(
                    ui.page("Body", ui.field("body", nolabel=True), name="body"),
                    ui.page("Recipients", ui.field("recipient_ids", widget="many2many_tags",
                                                   nolabel=True), name="recipients"),
                    ui.page("Attachments", ui.field("attachment_ids", widget="many2many_tags",
                                                    nolabel=True), name="attachments"),
                    ui.page("Error", ui.field("email_error", nolabel=True), name="error"),
                ),
            ),
            create=False,
        )  # fmt: skip

    @view(id="message_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("subject"), ui.field("record_name"), ui.field("res_model"),
            ui.filter("outgoing", "Outgoing", domain=[("email_state", "=", "outgoing")]),
            ui.filter("failed", "Failed", domain=[("email_state", "=", "failed")]),
            ui.group_by("message_type"), ui.group_by("email_state"),
        )  # fmt: skip


class TemplateViews(models.Model):
    _inherit = "mail.template"

    @view(id="template_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("name"), ui.field("model"), ui.field("subject"))

    @view(id="template_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.sheet(
                ui.group(
                    ui.group(ui.field("name"), ui.field("model"), ui.field("active"), name="main"),
                    ui.group(ui.field("email_from"), ui.field("email_to"),
                             ui.field("recipient_field"), ui.field("report"), name="addresses"),
                ),
                ui.group(ui.field("subject"), name="subject"),
                ui.notebook(
                    ui.page("Body", ui.field("body_html", nolabel=True), name="body"),
                ),
            )
        )  # fmt: skip

    @view(id="template_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(ui.field("name"), ui.field("model"))


class ActivityViews(models.Model):
    _inherit = "mail.activity"

    @view(id="activity_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("date_deadline"), ui.field("summary"), ui.field("res_model"),
            ui.field("user_id"), ui.field("state", widget="badge"), create=False,
        )  # fmt: skip

    @view(id="activity_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(ui.button("action_done", string="Mark done")),
            ui.sheet(ui.group(
                ui.group(ui.field("summary"), ui.field("user_id"), ui.field("date_deadline"),
                         name="main"),
                ui.group(ui.field("res_model"), ui.field("res_id"), ui.field("state"),
                         name="record"),
            ), ui.group(ui.field("note"), name="note")),
            create=False,
        )  # fmt: skip

    @view(id="activity_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("summary"), ui.field("user_id"),
            ui.filter("mine", "My activities", domain="[('user_id', '=', uid)]"),
            ui.group_by("user_id"),
        )  # fmt: skip
