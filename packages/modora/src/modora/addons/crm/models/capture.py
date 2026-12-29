# SPDX-License-Identifier: Apache-2.0
"""What comes in from outside: by a web form, the API or email.

``crm.deal._capture(entries)`` is the one way in. It finds who wrote (by email address, else by
phone number) and the open deal about them, and adds to that deal instead of making another; for
any number of entries with the same number of statements. An entry of somebody already known never
changes their contact: anybody can write anything in a form. What they wrote is in the entry and
on the thread of the deal.
"""

from __future__ import annotations

import re
import secrets
from collections import defaultdict
from collections.abc import Iterable, Mapping
from html import escape
from typing import Any

import sqlalchemy as sa

from modora import _, ui, view
from modora.addons.base.models.sys_privacy import scrub
from modora.addons.contact.models.checks import normalize_phone
from modora.exceptions import UserError, ValidationError
from modora.orm import Command, api, fields, models
from modora.orm.duplicates import normalize, records_by_key
from modora.tools.html import text_to_html

VIA = [("form", "Web form"), ("api", "API"), ("email", "Email"), ("ora", "Ora")]
RESULTS = [("new", "New deal"), ("added", "Added to a deal")]
TEXTS = {"name": 120, "email": 254, "phone": 40, "organization": 120, "subject": 200,
         "message": 10_000, "url": 500, "referrer": 500}  # fmt: skip
"""What an entry says, and the characters kept of it."""
ASKED = [("name", "Name"), ("email", "Email"), ("phone", "Phone"),
         ("organization", "Organization"), ("subject", "Subject"), ("message", "Message"),
         ("other", "Another question")]  # fmt: skip
INPUTS = [("text", "One line"), ("long", "Several lines"), ("choice", "One of a list"),
          ("check", "Yes or no")]  # fmt: skip
MAX_ANSWER = 2000
MAX_ANSWERS = 50
EMAIL = re.compile(r"[^@\s<>\"]+@[^@\s<>\"]+\.[^@\s<>\"]+")


def _token(model: Any) -> str:
    return secrets.token_urlsafe(16)


def _default_pipeline(model: Any) -> Any:
    return model.env["crm.pipeline"].search([], limit=1).id


def _default_fields(model: Any) -> list[Any]:
    asked = [("name", "Your name", True), ("email", "Email", True), ("phone", "Phone", False),
             ("organization", "Organization", False),
             ("message", "How can we help?", True)]  # fmt: skip
    return [Command.create({"asks": asks, "label": label, "required": required, "sequence": 10 * i})
            for i, (asks, label, required) in enumerate(asked, 1)]  # fmt: skip


def cleaned(value: Any, limit: int, *, lines: bool = False) -> str:
    """A text from outside, on one line unless ``lines``, at most ``limit`` characters."""
    text = value.replace("\x00", "") if isinstance(value, str) else ""
    return (text.strip() if lines else " ".join(text.split()))[:limit]


class CrmCaptureForm(models.Model):
    _name = "crm.capture_form"
    _description = "Web form"
    _order = "name, id"

    name = fields.Char(string="Title", required=True, translate=True)
    active = fields.Boolean(default=True)
    token = fields.Char(default=_token, required=True, readonly=True, copy=False)
    intro = fields.Text(string="Introduction", translate=True)
    button = fields.Char(string="Button", default="Send", required=True, translate=True)
    thanks = fields.Text(string="Thank you text", required=True, translate=True,
                         default="Thank you. We will answer you soon.")  # fmt: skip
    consent = fields.Text(string="Consent text", translate=True,
                          help="Visitors must tick it, and it is kept with what they send. "
                          "Empty: nothing to tick.")  # fmt: skip
    pipeline_id = fields.Many2one("crm.pipeline", string="Pipeline", required=True,
                                  default=_default_pipeline, ondelete="restrict")  # fmt: skip
    team_id = fields.Many2one("org.team", string="Team", ondelete="set null",
                              help="Empty: the pipeline's.")  # fmt: skip
    user_id = fields.Many2one("auth.user", string="Owner", ondelete="set null",
                              help="Of the new deals. Empty: nobody, for the assignment "
                              "rules.")  # fmt: skip
    label_ids = fields.Many2many("crm.deal.label", string="Labels")
    source_id = fields.Many2one("attribution.source", string="Source", ondelete="set null",
                                help="When the visitor's link names none.")  # fmt: skip
    campaign_id = fields.Many2one("attribution.campaign", string="Campaign", ondelete="set null",
                                  help="When the visitor's link names none.")  # fmt: skip
    field_ids = fields.One2many("crm.capture_field", "form_id", string="Questions", copy=True,
                                default=_default_fields)  # fmt: skip
    entry_count = fields.Integer(string="Entries", compute="_compute_entry_count")
    url = fields.Char(string="Address", compute="_compute_url")
    embed = fields.Text(string="For your website", compute="_compute_url",
                        help="Paste it where the form should be.")  # fmt: skip

    _token_unique = models.UniqueIndex("token")

    @api.constrains("field_ids")
    def _check_questions(self) -> None:
        for form in self:
            asked = [field.asks for field in form.field_ids]
            if "email" not in asked and "phone" not in asked:
                raise ValidationError(_("%s has to ask for an email address or a phone number.",
                                        form.name))  # fmt: skip
            if any(asked.count(name) > 1 for name in TEXTS):
                raise ValidationError(_("%s asks for the same thing twice.", form.name))

    def _compute_entry_count(self) -> None:
        rows = self.env["crm.capture_entry"].read_group(
            [("form_id", "in", self.ids)], ["form_id"], ["__count"]
        )  # fmt: skip
        counts = {row["form_id"]: row["__count"] for row in rows}
        for form in self:
            form.entry_count = counts.get(form.id, 0)

    @api.depends("token")
    def _compute_url(self) -> None:
        base, suffix = self.env.user._base_url(), _database_suffix()
        for form in self:
            address = f"{base}/crm/form/{form.token}"
            form.url = f"{address}{suffix}"
            form.embed = f'<script async src="{escape(f"{address}.js{suffix}")}"></script>'

    @api.readonly
    def action_open_page(self) -> dict[str, Any]:
        """Show the form as visitors see it."""
        self.ensure_one()
        return {"type": "url", "url": self.url, "target": "new"}

    @api.private
    def _problems(self, values: Mapping[str, Any]) -> dict[str, str]:
        """``{input: what is wrong}`` with what a visitor sent."""
        self.ensure_one()
        problems = {}
        for field in self.field_ids:
            value = cleaned(values.get(field._input()), TEXTS["message"], lines=True)
            if not value:
                if field.required:
                    problems[field._input()] = _("Please fill this in.")
            elif field.asks == "email" and not EMAIL.fullmatch(value):
                problems[field._input()] = _("This is not an email address.")
            elif field.kind == "choice" and field._shown() == "choice" and (
                value not in field._choices()
            ):  # fmt: skip
                problems[field._input()] = _("Please choose one of the list.")
        if self.consent and not values.get("consent"):
            problems["consent"] = _("Please tick this box.")
        ways = [field._input() for field in self.field_ids if field.asks in ("email", "phone")]
        if not problems and not any(cleaned(values.get(name), 254) for name in ways):
            problems[ways[0]] = _("How can we reach you?")
        return problems

    @api.private
    def _submit(self, values: Mapping[str, Any]) -> Any:
        """Capture what a visitor sent (without :meth:`_problems`); returns the entry."""
        self.ensure_one()
        entry: dict[str, Any] = {"url": values.get("url"), "referrer": values.get("referrer")}
        answers = {}
        for field in self.field_ids:
            value = values.get(field._input())
            if field.asks != "other":
                entry[field.asks] = value
            elif field.kind == "check":
                answers[field.label] = _("Yes") if value else _("No")
            elif cleaned(value, MAX_ANSWER):
                answers[field.label] = value
        entry.update(
            form_id=self.id, answers=answers, consent=self.consent, user_id=self.user_id.id,
            pipeline_id=self.pipeline_id.id, company_id=self.pipeline_id.company_id.id,
            values={"team_id": self.team_id.id} if self.team_id else {},
            defaults={"source_id": self.source_id.id, "campaign_id": self.campaign_id.id},
        )  # fmt: skip
        if self.label_ids:
            entry["values"]["label_ids"] = [Command.set(self.label_ids.ids)]
        return self.env["crm.deal"]._capture([entry], "form")

    @view(id="capture_form_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("name"), ui.field("pipeline_id"), ui.field("team_id"),
                       ui.field("user_id"), ui.field("entry_count"))  # fmt: skip

    @view(id="capture_form_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(ui.button("action_open_page", string="Open the form",
                                invisible="not id")),
            ui.sheet(
                ui.stat_buttons(ui.stat_button(
                    "crm.action_form_entries", type="action", string="Entries", icon="mail",
                    count="entry_count",
                )),
                ui.group(
                    ui.group(ui.field("name"), ui.field("intro"), ui.field("button"),
                             ui.field("thanks"), ui.field("consent"), name="texts"),
                    ui.group(ui.field("pipeline_id"),
                             ui.field("team_id", placeholder="The pipeline's"),
                             ui.field("user_id", placeholder="Nobody yet"),
                             ui.field("label_ids"), ui.field("source_id"),
                             ui.field("campaign_id"), ui.field("active"), name="deals"),
                ),
                ui.notebook(
                    ui.page("Questions", ui.field("field_ids", ui.list(
                        ui.field("sequence", widget="handle"), ui.field("label"),
                        ui.field("asks"), ui.field("kind", readonly="asks != 'other'"),
                        ui.field("choices", readonly="kind != 'choice'"), ui.field("required"),
                        editable="bottom",
                    ), nolabel=True), name="questions"),
                    ui.page("Your website", ui.group(ui.field("url"), ui.field("embed")),
                            name="website"),
                ),
            ),
        )  # fmt: skip

    @view(id="capture_form_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("name"), ui.field("pipeline_id"), ui.field("team_id"),
            ui.filter("archived", "Archived", domain=[("active", "=", False)]),
            ui.group_by("pipeline_id"),
        )  # fmt: skip


class CrmCaptureField(models.Model):
    _name = "crm.capture_field"
    _description = "Question of a web form"
    _order = "form_id, sequence, id"
    _rec_name = "label"

    form_id = fields.Many2one("crm.capture_form", string="Form", required=True, index=True,
                              ondelete="cascade")  # fmt: skip
    sequence = fields.Integer(default=10)
    label = fields.Char(string="Question", required=True, translate=True)
    asks = fields.Selection(ASKED, string="Asks for", default="other", required=True)
    kind = fields.Selection(INPUTS, string="Answer", default="text", required=True,
                            help="Of another question.")  # fmt: skip
    choices = fields.Text(translate=True, help="One per line, for “One of a list”.")
    required = fields.Boolean()

    @api.private
    def _input(self) -> str:
        """The name of the input in the page."""
        return self.asks if self.asks != "other" else f"question_{self.id}"

    @api.private
    def _shown(self) -> str:
        """How the page asks: ``text``, ``email``, ``tel``, ``long``, ``choice``, ``check``."""
        known = {"email": "email", "phone": "tel", "message": _("long")}
        if self.asks == "other":
            return "text" if self.kind == "choice" and not self._choices() else self.kind
        return known.get(self.asks, "text")

    @api.private
    def _choices(self) -> list[str]:
        return [line for text in (self.choices or "").splitlines() if (line := text.strip())]


class CrmCaptureEntry(models.Model):
    _name = "crm.capture_entry"
    _description = "Captured entry"
    _order = "id desc"

    via = fields.Selection(VIA, string="By", required=True, readonly=True)
    form_id = fields.Many2one("crm.capture_form", string="Form", ondelete="set null", index=True,
                              readonly=True)  # fmt: skip
    result = fields.Selection(RESULTS, required=True, readonly=True)
    deal_id = fields.Many2one("crm.deal", string="Deal", ondelete="cascade", index=True,
                              required=True, readonly=True)  # fmt: skip
    contact_id = fields.Many2one("contact.contact", string="Contact", ondelete="set null",
                                 index=True, readonly=True)  # fmt: skip
    date = fields.Datetime(default=fields.Datetime.now, required=True, readonly=True, index=True)
    name = fields.Char(readonly=True)
    email = fields.Char(readonly=True)
    phone = fields.Char(readonly=True)
    organization = fields.Char(readonly=True)
    subject = fields.Char(readonly=True)
    message = fields.Text(readonly=True)
    answers = fields.Json(readonly=True)
    consent = fields.Text(string="Agreed to", readonly=True)
    url = fields.Char(string="Page", readonly=True)
    referrer = fields.Char(string="Came from", readonly=True)

    @api.depends("name", "email", "phone", "subject")
    def _compute_display_name(self) -> None:
        for entry in self:
            who = entry.name or entry.email or entry.phone or _("Somebody")
            entry.display_name = f"{who}: {entry.subject}" if entry.subject else who

    @api.private
    def _erase_references(self, model_name: str, ids: list[int], texts: list[str]) -> None:
        """Erased contacts: what they wrote goes; that something came in stays."""
        if model_name != "contact.contact":
            return
        entries = self.search([("contact_id", "in", ids)])
        said = {name for name, field in self._fields.items()
                if field.type in ("char", "text") and field.entered}  # fmt: skip
        entries.write({**dict.fromkeys(said, False), "answers": False})
        deals = self.env["crm.deal"]
        scrub(self.env.cr, deals._sa_table, ["name", "description", "close_note"], texts, sa.true())

    @view(id="capture_entry_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("date"), ui.field("via"), ui.field("form_id"), ui.field("name"),
            ui.field("email"), ui.field("subject"), ui.field("result", widget="badge"),
            ui.field("deal_id"), create=False, delete=False,
        )  # fmt: skip

    @view(id="capture_entry_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(ui.sheet(
            ui.group(
                ui.group(ui.field("date"), ui.field("via"), ui.field("form_id"),
                         ui.field("result"), ui.field("deal_id"), ui.field("contact_id"),
                         name="what"),
                ui.group(ui.field("name"), ui.field("email"), ui.field("phone"),
                         ui.field("organization"), ui.field("url"), ui.field("referrer"),
                         ui.field("consent"), name="who"),
            ),
            ui.group(ui.field("subject"), ui.field("message"), name="message"),
        ), create=False, edit=False, delete=False)  # fmt: skip

    @view(id="capture_entry_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("name"), ui.field("email"), ui.field("subject"), ui.field("deal_id"),
            ui.filter("new", "New deals", domain=[("result", "=", "new")]),
            ui.filter("added", "Added to a deal", domain=[("result", "=", "added")]),
            ui.group_by("via"), ui.group_by("form_id"), ui.group_by("result"),
            ui.group_by("date"),
        )  # fmt: skip


class CrmDealCapture(models.Model):
    _inherit = "crm.deal"

    entry_ids = fields.One2many("crm.capture_entry", "deal_id", string="Entries", readonly=True)

    @api.model
    @api.private
    def _capture(self, entries: Iterable[Mapping[str, Any]], via: str) -> Any:
        """Take in ``entries`` and return their ``crm.capture_entry`` records, in order.

        An entry says who wrote and what: ``name``, ``email``, ``phone``, ``organization``,
        ``subject``, ``message``, ``answers`` (a dict of texts), and where they came from
        (``url``, ``referrer``, ``utm_*``). The caller adds ``form_id``, ``consent``, where new
        deals go (``pipeline_id``, ``company_id``, ``user_id``), more ``values`` for them, and
        ``defaults`` that the attribution may replace. Without a pipeline, any open deal about
        the contact takes the entry.

        This is code of the server on behalf of strangers: it checks no access.
        """
        rows = [_clean(entry) for entry in entries]
        if any(not (row["email"] or row["phone"]) for row in rows):
            raise UserError(_("An entry needs an email address or a phone number."))
        deals = self.sudo()
        for row in rows:
            row["company_id"] = row["company_id"] or deals.env.company.id
        deals._capture_contacts(rows)
        deals._capture_deals(rows)
        if via != "email":  # the email itself comes on the thread
            deals._capture_messages(rows)
        saved = ("name", "email", "phone", "organization", "subject", "message", "url",
                 "referrer", "answers", "consent", "form_id", "contact_id", "deal_id",
                 "result")  # fmt: skip
        return deals.env["crm.capture_entry"].create(
            [{**{name: row[name] or False for name in saved}, "via": via} for row in rows]
        )

    @api.private
    def _capture_contacts(self, rows: list[dict[str, Any]]) -> None:
        """Give each row its ``contact_id`` and ``organization_id``: people known by email, else
        by phone number, unless their contact has another email address; the others are new."""
        env = self.env
        contacts = env["contact.contact"]
        companies = env["org.company"].browse(sorted({row["company_id"] for row in rows}))
        regions = {company.id: company.country_id.code or None for company in companies}
        for row in rows:
            row["phone"] = normalize_phone(row["phone"], regions[row["company_id"]]) or ""
        by_email = records_by_key(contacts, "email", (row["email"] for row in rows))
        by_phone = records_by_key(contacts, "phone", (row["phone"] for row in rows))
        everybody = contacts.browse(
            sorted({id_ for ids in (*by_email.values(), *by_phone.values()) for id_ in ids})
        )
        known = {contact.id: contact for contact in everybody}
        organizations = self._capture_organizations(rows)

        new: list[dict[str, Any]] = []
        seen: dict[tuple[str, str], int] = {}  # who is new already in these rows
        places: list[int | None] = []
        for row in rows:
            email = normalize("email", row["email"])
            phone = normalize("phone", row["phone"])
            row["organization_id"] = organizations.get(row["organization"], False)
            place = None
            found = next(iter(by_email.get(email or "", ())), None)
            for id_ in by_phone.get(phone or "", ()) if found is None else ():
                contact = known[id_]
                if not contact.is_company and not (email and contact.email):
                    found = id_
                    break
            if found is not None:
                contact = known[found]
                row["contact_id"] = found
                row["organization_id"] = (
                    contact.id if contact.is_company else contact.parent_id.id
                ) or row["organization_id"]  # fmt: skip
            else:
                keys = [("email", email)] if email else [("phone", phone or "")]
                place = next((seen[key] for key in keys if key in seen), None)
                if place is None:
                    place = len(new)
                    new.append({
                        "name": row["name"] or row["email"] or row["phone"],
                        "email": row["email"] or False, "phone": row["phone"] or False,
                        "parent_id": row["organization_id"],
                    })  # fmt: skip
                for key in keys:
                    seen[key] = place
            places.append(place)
        created = contacts.create(new).ids if new else []
        for row, place in zip(rows, places, strict=True):
            if place is not None:
                row["contact_id"] = created[place]

    @api.private
    def _capture_organizations(self, rows: list[dict[str, Any]]) -> dict[str, int]:
        """``{name: id}`` of the organizations that ``rows`` name, new ones included."""
        names = sorted({row["organization"] for row in rows if row["organization"]})
        if not names:
            return {}
        contacts = self.env["contact.contact"]
        found: dict[str, int] = {}
        for company in contacts.search_read(
            [("name", "in", names), ("is_company", "=", True)], ["name"], order="id"
        ):
            found.setdefault(company["name"], company["id"])
        new = [name for name in names if name not in found]
        if new:
            created = contacts.create([{"name": name, "is_company": True} for name in new])
            found.update(zip(new, created.ids, strict=True))
        return found

    @api.private
    def _capture_deals(self, rows: list[dict[str, Any]]) -> None:
        """Give each row its ``deal_id``: the latest open deal about the contact in the company
        (and the pipeline, when it names one), else a new one."""
        open_deals: dict[tuple[int, int], list[tuple[int, int]]] = defaultdict(list)
        for deal in self.search_read(
            [("contact_id", "in", sorted({row["contact_id"] for row in rows})),
             ("kind", "=", "open")],
            ["contact_id", "company_id", "pipeline_id"], order="id desc",
        ):  # fmt: skip
            key = (deal["contact_id"], deal["company_id"])
            open_deals[key].append((deal["pipeline_id"], deal["id"]))
        new: list[dict[str, Any]] = []
        started: dict[tuple[int, int], list[tuple[Any, int]]] = defaultdict(list)
        places: list[int | None] = []
        for row in rows:
            key, wanted = (row["contact_id"], row["company_id"]), row["pipeline_id"]
            row["result"], place = "added", None
            row["deal_id"] = next(
                (id_ for pipeline, id_ in open_deals[key] if wanted in (None, pipeline)), None
            )
            if row["deal_id"] is None:
                place = next(
                    (at for pipeline, at in started[key] if wanted in (None, pipeline)), None
                )
                if place is None:
                    row["result"], place = "new", len(new)
                    started[key].append((wanted, place))
                    new.append(row)
            places.append(place)
        if not new:
            return
        attributions = self._attribution_values(new)
        # strangers cannot be told what a stage needs: they come in as they are
        created = self.with_context(crm_gate=False).create([
            {
                "name": row["subject"] or row["organization"] or row["name"] or row["email"]
                or row["phone"],
                "contact_id": row["contact_id"], "organization_id": row["organization_id"],
                "company_id": row["company_id"], "user_id": row["user_id"] or False,
                **({"pipeline_id": row["pipeline_id"]} if row["pipeline_id"] else {}),
                **{name: value for name, value in row["defaults"].items() if value},
                **attribution, **row["values"],
            }
            for row, attribution in zip(new, attributions, strict=True)
        ])  # fmt: skip
        for row, place in zip(rows, places, strict=True):
            if place is not None:
                row["deal_id"] = created.ids[place]

    @api.private
    def _capture_messages(self, rows: list[dict[str, Any]]) -> None:
        """What was written, on the threads; owners learn of what was added to their deals."""
        bodies: dict[int, list[str]] = defaultdict(list)
        for row in rows:
            bodies[row["deal_id"]].append(_as_html(row))
        self._message_log_many({id_: "<hr>".join(parts) for id_, parts in bodies.items()})
        items = []
        for row in rows:
            if row["result"] != "added":
                continue
            deal = self.browse(row["deal_id"])
            who = row["name"] or row["email"] or row["phone"]
            items.append({
                "user_id": deal.user_id.id, "kind": "message", "res_model": self._name,
                "res_id": deal.id, "record_name": deal.name, "body": text_to_html(row["message"]),
                "summary": _("%s wrote again on %s", who, deal.name),
            })  # fmt: skip
        if items:
            self.env["mail.inbox"]._notify(items)

    @api.model
    @api.private
    def _message_new(self, msg: Any, route: Any) -> Any:
        """An email to a route of deals is an entry like the others: a known person with an open
        deal goes on in it."""
        from email.utils import parseaddr

        values = route._defaults()
        name, address = parseaddr(str(msg.get("From") or ""))
        if not address:
            return super()._message_new(msg, route)  # type: ignore[misc]
        user = values.pop("user_id", None) or route.user_id.id
        entry = {
            "name": name, "email": address, "subject": str(msg.get("Subject") or ""),
            "pipeline_id": values.pop("pipeline_id", None), "user_id": user,
            "company_id": values.pop("company_id", None), "values": values,
        }  # fmt: skip
        return self._capture([entry], "email").deal_id

    @api.model
    @api.tool(confirm=True)
    def record_inquiry(self, email: str = "", phone: str = "", name: str = "",
                       organization: str = "", subject: str = "", message: str = "",
                       amount: float = 0.0) -> dict[str, Any]:  # fmt: skip
        """Note that somebody asked for something, for example in an email the user pastes: finds
        the person (by email address, else phone number) and their open deal, or creates them.
        ``subject`` names a new deal and ``message`` is what they wrote."""
        self.check_access("create")
        entry = self._capture([{
            "email": email, "phone": phone, "name": name, "organization": organization,
            "subject": subject, "message": message, "user_id": self.env.uid,
            "values": {"amount": amount} if amount else {},
        }], "ora")  # fmt: skip
        return {"deal_id": entry.deal_id.id, "deal": entry.deal_id.name, "result": entry.result,
                "contact": entry.contact_id.name}  # fmt: skip

    @view(id="deal_form_entries", inherit_id="crm.deal_form")
    def _view_form_entries(self) -> Any:
        return ui.inherit(ui.inside(ui.notebook(), ui.page(
            "Entries", ui.field("entry_ids", ui.list(
                ui.field("date"), ui.field("via"), ui.field("form_id"), ui.field("name"),
                ui.field("subject"), ui.field("message"), create=False, delete=False,
            ), nolabel=True), name="entries", invisible="not entry_ids",
        )))  # fmt: skip


def _clean(entry: Mapping[str, Any]) -> dict[str, Any]:
    """An entry with every key, its texts trimmed."""
    row: dict[str, Any] = {key: value for key, value in entry.items() if key.startswith("utm_")}
    for name, limit in TEXTS.items():
        row[name] = cleaned(entry.get(name), limit, lines=name == "message")
    if row["email"] and not EMAIL.fullmatch(row["email"]):
        raise UserError(_("%s is not an email address.", row["email"]))
    answers = entry.get("answers") or {}
    row["answers"] = {
        cleaned(str(question), 200): cleaned(str(answer), MAX_ANSWER, lines=True)
        for question, answer in list(answers.items())[:MAX_ANSWERS]
    }
    for name in ("form_id", "consent", "pipeline_id", "company_id", "user_id"):
        row[name] = entry.get(name) or None
    row["values"], row["defaults"] = dict(entry.get("values") or {}), entry.get("defaults") or {}
    return row


def _as_html(row: Mapping[str, Any]) -> str:
    """An entry as people read it on the thread."""
    who = [row[name] for name in ("name", "organization", "email", "phone") if row[name]]
    parts = [f"<p><strong>{escape(', '.join(who))}</strong></p>"]
    if row["subject"]:
        parts.append(f"<p>{escape(row['subject'])}</p>")
    if row["message"]:
        parts.append(text_to_html(row["message"]))
    if row["answers"]:
        lines = (f"<li>{escape(q)}: {escape(a)}</li>" for q, a in row["answers"].items())
        parts.append(f"<ul>{''.join(lines)}</ul>")
    return "".join(parts)


def _database_suffix() -> str:
    """``?db=`` when a visitor's browser would not be sent to this database by itself."""
    from urllib.parse import quote

    from modora.http import request

    try:
        if request.server.databases.default == request.db:
            return ""
        return f"?db={quote(request.db or '', safe='')}"
    except (RuntimeError, LookupError, AttributeError):
        return ""
