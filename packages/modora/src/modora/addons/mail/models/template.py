# SPDX-License-Identifier: Apache-2.0
"""Email templates rendered with minijinja (ARCHITECTURE §9.3).

Templates see ``object`` (the record), ``user`` (the sending user), ``ctx`` (the context) and
the helpers ``format_date``, ``format_datetime``, ``format_amount`` and ``format_number``.
Records are passed as :class:`TemplateRecord` proxies that expose field values only (never
methods), as the user rendering the template, so access rules apply; HTML bodies escape every
value unless the template marks it ``|safe``.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from modora import _, ui, view
from modora.exceptions import UserError
from modora.orm import api, fields, models
from modora.tools import formatting

FUEL = 200_000
"""Instructions a template may run (stops runaway loops)."""


class TemplateRecord:
    """A read-only view of one record (or of an empty one) for templates."""

    __slots__ = ("_record",)

    def __init__(self, record: Any) -> None:
        object.__setattr__(self, "_record", record)

    def __getattr__(self, name: str) -> Any:
        record = object.__getattribute__(self, "_record")
        field = record._fields.get(name)
        if field is None or name.startswith("_") or field.private:
            raise AttributeError(name)
        if not record:
            return None
        if field.groups and not record._user_in_groups(field.groups):
            raise AttributeError(name)
        value = record[name]
        return _template_value(field, value)

    def __getitem__(self, name: str) -> Any:
        try:
            return self.__getattr__(name)
        except AttributeError:
            raise KeyError(name) from None

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError("templates cannot change records")

    def __bool__(self) -> bool:
        return bool(object.__getattribute__(self, "_record"))

    def __str__(self) -> str:
        record = object.__getattribute__(self, "_record")
        return record.display_name or "" if record else ""

    def __repr__(self) -> str:
        return f"<TemplateRecord {object.__getattribute__(self, '_record')!r}>"


def _template_value(field: Any, value: Any) -> Any:
    if field.type == "many2one":
        return TemplateRecord(value)
    if field.type in ("one2many", "many2many"):
        return [TemplateRecord(record) for record in value]
    if field.type == "binary":
        return None
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    return value


def render_template(source: str | None, env: Any, values: dict[str, Any], *, html: bool) -> str:
    """Render minijinja ``source`` with ``values`` and the formatting helpers of ``env``'s
    language (``html``: escape values)."""
    if not source:
        return ""
    import minijinja

    lang = env.lang
    tz = env.context.get("tz")

    def _unwrap(value: Any) -> Any:
        if isinstance(value, TemplateRecord):
            return object.__getattribute__(value, "_record")
        return value

    def format_amount(amount: Any, currency: Any = None) -> str:
        return formatting.format_amount(amount, _unwrap(currency) or None, lang)

    def format_date(value: Any, format: str = "medium") -> str:
        return formatting.format_date(value, lang, format)

    def format_datetime(value: Any, format: str = "medium") -> str:
        return formatting.format_datetime(value, lang, tz, format)

    def format_number(value: Any, digits: int | None = None) -> str:
        return formatting.format_number(value, digits, lang)

    renderer = minijinja.Environment(
        auto_escape_callback=lambda _name: html,
        fuel=FUEL,
        globals={
            "format_amount": format_amount,
            "format_date": format_date,
            "format_datetime": format_datetime,
            "format_number": format_number,
        },
    )
    try:
        return renderer.render_str(source, **values)
    except minijinja.TemplateError as exc:
        raise UserError(_("The template could not be rendered: {exc}", exc=exc)) from None


class MailTemplate(models.Model):
    _name = "mail.template"
    _description = "Email template"
    _order = "name, id"

    name = fields.Char(required=True)
    model = fields.Char(required=True, help="Model of the records the template is sent for.")
    subject = fields.Char(help="minijinja template, e.g. Order {{ object.name }}")
    body_html = fields.Text(string="Body", help="minijinja template of the HTML body.")
    email_to = fields.Char(string="To", help="Addresses (a template), comma-separated.")
    email_from = fields.Char(string="From", help="Sender address (a template).")
    recipient_field = fields.Char(
        help="Many2one or x2many field of the record holding the contacts to email, e.g. "
        "customer_id."
    )
    report = fields.Char(help="External id of a report attached as PDF.")
    active = fields.Boolean(default=True)

    @api.private
    def _render(self, record: Any) -> dict[str, Any]:
        """Subject, body, addresses and recipients of the template for ``record``."""
        self.ensure_one()
        record.ensure_one()
        if record._name != self.model:
            raise UserError(
                _(
                    "Template {value} is for {model}, not {record}.",
                    value=self.name,
                    model=self.model,
                    record=record._name,
                )
            )
        values = {
            "object": TemplateRecord(record),
            "user": TemplateRecord(self.env.user.with_env(record.env)),
            "ctx": {
                k: v
                for k, v in record.env.context.items()
                if isinstance(v, str | int | float | bool)
            },
        }
        env = record.env
        recipients = []
        if self.recipient_field:
            if self.recipient_field not in record._fields:
                raise UserError(
                    _(
                        "{record} has no field {recipient_field!r}.",
                        record=record._name,
                        recipient_field=self.recipient_field,
                    )
                )
            target = record[self.recipient_field]
            if getattr(target, "_name", None) != "contact.contact":
                raise UserError(
                    _(
                        "{recipient_field} does not hold contacts.",
                        recipient_field=self.recipient_field,
                    )
                )
            recipients = target.ids
        return {
            "subject": render_template(self.subject, env, values, html=False).strip(),
            "body_html": render_template(self.body_html, env, values, html=True),
            "email_to": render_template(self.email_to, env, values, html=False).strip(),
            "email_from": render_template(self.email_from, env, values, html=False).strip(),
            "recipient_ids": recipients,
        }

    @api.private
    def _post(self, record: Any) -> Any:
        """Render the template for ``record`` and post it as an email (queued for sending)."""
        rendered = self._render(record)
        attachments = []
        if self.report:
            action = record.env["sys.action"]._by_report(self.report)
            content, filename, _mimetype = action._render_report(record.ids, "pdf")
            attachments.append((filename, content))
        return record._message_post(
            body_html=rendered["body_html"],
            subject=rendered["subject"] or None,
            message_type="email",
            recipient_ids=rendered["recipient_ids"],
            email_to=rendered["email_to"] or None,
            email_from=rendered["email_from"] or None,
            attachments=attachments,
            notify_followers=False,
        )

    @api.readonly
    @api.tool(listed=True)
    def preview(self, res_id: int) -> dict[str, Any]:
        """The template rendered for record ``res_id`` (nothing is sent)."""
        self.ensure_one()
        record = self.env[self.model].browse(res_id)
        record.check_access("read")
        return self._render(record.exists().ensure_one())

    @api.tool(confirm=True, listed=True)
    def send_mail(self, res_id: int) -> int:
        """Render and send the template for record ``res_id``; returns the message id."""
        self.ensure_one()
        record = self.env[self.model].browse(res_id)
        if not hasattr(record, "_message_post"):
            raise UserError(_("{model} has no discussion thread (mail.thread).", model=self.model))
        return self._post(record).id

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
