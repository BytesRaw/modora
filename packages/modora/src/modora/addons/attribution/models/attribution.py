# SPDX-License-Identifier: Apache-2.0
"""Campaigns, sources and channels, and the mixin that records them on any model::

    class CrmDeal(models.Model):
        _name = "crm.deal"
        _inherit = ["mail.thread", "attribution.mixin"]

    values = env["crm.deal"]._attribution_values([{"url": url, "referrer": referrer}])[0]

``utm_campaign``, ``utm_source`` and ``utm_medium`` of the address a visitor came to give the
campaign, the source and the channel; without them, the site named by the referrer is the
source. A name is matched by its ``key`` (lower case, one space between words), so ``Spring-Sale``
and ``spring-sale`` are one campaign, and the first link that names a new one creates it.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any
from urllib.parse import parse_qs, urlsplit

from modora import ui, view
from modora.db.errors import SerializationFailure, UniqueViolation
from modora.exceptions import ValidationError
from modora.orm import api, fields, models

MAX_NAME = 80
"""Characters of a campaign, source or channel named by a link."""
MAX_URL = 500
PARAMETERS = {
    "campaign_id": ("utm_campaign", "attribution.campaign"),
    "source_id": ("utm_source", "attribution.source"),
    "channel_id": ("utm_medium", "attribution.channel"),
}
SEARCH_SITES = ("google", "bing", "duckduckgo", "ecosia", "yahoo", "qwant", "brave", "startpage")


def key_of(name: str | None) -> str:
    """What names are compared by."""
    return " ".join((name or "").lower().split())[:MAX_NAME].strip()


def terms_of(entry: Mapping[str, Any]) -> dict[str, str]:
    """The ``utm_*`` parameters of an entry: its own (``{"utm_source": …}``), else those of its
    ``url``, else what its ``referrer`` tells."""
    url, referrer = _text(entry.get("url")), _text(entry.get("referrer"))
    try:
        query = parse_qs(urlsplit(url).query, max_num_fields=100)
    except ValueError:  # not an address
        query = {}
    found = {}
    for parameter in ("utm_campaign", "utm_source", "utm_medium", "utm_term", "utm_content"):
        value = _text(entry.get(parameter)) or next(iter(query.get(parameter, ())), "")
        if value := " ".join(value.split())[:MAX_NAME].strip():
            found[parameter] = value
    if "utm_source" not in found and referrer:
        site = _host(referrer)
        if site and site != _host(url):
            found["utm_source"] = site[:MAX_NAME]
            searched = any(label in SEARCH_SITES for label in site.split("."))
            found.setdefault("utm_medium", "organic" if searched else "referral")
    return found


def _text(value: Any) -> str:
    return value.replace("\x00", "") if isinstance(value, str) else ""


def _host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").removeprefix("www.")
    except ValueError:
        return ""


class AttributionTerm(models.AbstractModel):
    _name = "attribution.term"
    _description = "What a link names"

    name = fields.Char(required=True)
    key = fields.Char(help="How links name it, e.g. the utm_source of an address. Empty: the "
                      "name.")  # fmt: skip
    active = fields.Boolean(default=True)

    _key_unique = models.UniqueIndex("key", message="Another one is named the same in links.")

    def create(self, vals_list: Any) -> Any:
        return super().create(
            [{**vals, "key": key_of(vals.get("key") or vals.get("name"))} for vals in vals_list]
        )

    def write(self, vals: Any) -> bool:
        if "key" in vals:
            if not vals["key"]:  # emptied: the name again
                return all(
                    super(AttributionTerm, term).write(
                        {**vals, "key": key_of(vals.get("name") or term.name)}
                    )
                    for term in self
                )
            vals = {**vals, "key": key_of(vals["key"])}
        return super().write(vals)

    @api.model
    @api.private
    def _named(self, names: Iterable[str]) -> dict[str, int]:
        """``{key: id}`` of the terms called ``names``, archived ones included; those not known
        yet are created. Two statements at most."""
        wanted = {key_of(name): name for name in names if key_of(name)}
        if not wanted:
            return {}
        terms = self.sudo().with_context(active_test=False)
        found = {
            row["key"]: row["id"]
            for row in terms.search_read([("key", "in", sorted(wanted))], ["key"])
        }
        new = [key for key in wanted if key not in found]
        if new:
            try:
                created = terms.create([{"name": wanted[key], "key": key} for key in new])
            except ValidationError as exc:
                if not isinstance(exc.__cause__, UniqueViolation):
                    raise
                # another transaction made it since this one began, which therefore cannot see
                # it: the request or job runs again and finds it
                raise SerializationFailure(str(exc)) from exc
            found.update(zip(new, created.ids, strict=True))
        return found


class AttributionCampaign(models.Model):
    _name = "attribution.campaign"
    _inherit = "attribution.term"
    _description = "Campaign"
    _custom_fields = True
    _order = "name, id"

    user_id = fields.Many2one("auth.user", string="Responsible", ondelete="set null")
    date_from = fields.Date(string="From")
    date_to = fields.Date(string="Until")
    description = fields.Text()

    @view(id="campaign_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("name"), ui.field("user_id"), ui.field("date_from"),
                       ui.field("date_to"), ui.custom_fields())  # fmt: skip

    @view(id="campaign_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(ui.sheet(
            ui.group(
                ui.group(ui.field("name"), ui.field("user_id"), ui.field("active"), name="main"),
                ui.group(ui.field("date_from"), ui.field("date_to"), ui.field("key"),
                         name="dates"),
            ),
            ui.group(ui.field("description"), ui.custom_fields(), name="description"),
        ))  # fmt: skip

    @view(id="campaign_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field("name"), ui.field("user_id"),
            ui.filter("archived", "Archived", domain=[("active", "=", False)]),
            ui.group_by("user_id"), ui.custom_fields(),
        )  # fmt: skip


class AttributionSource(models.Model):
    _name = "attribution.source"
    _inherit = "attribution.term"
    _description = "Source"
    _custom_fields = True
    _order = "name, id"

    @view(id="source_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("name"), ui.field("key"), ui.custom_fields(), editable="bottom")


class AttributionChannel(models.Model):
    _name = "attribution.channel"
    _inherit = "attribution.term"
    _description = "Channel"
    _custom_fields = True
    _order = "name, id"

    @view(id="channel_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("name"), ui.field("key"), ui.custom_fields(), editable="bottom")


class AttributionMixin(models.AbstractModel):
    _name = "attribution.mixin"
    _description = "Records that come from somewhere"

    campaign_id = fields.Many2one("attribution.campaign", string="Campaign", ondelete="set null",
                                  index=True)  # fmt: skip
    source_id = fields.Many2one("attribution.source", string="Source", ondelete="set null",
                                index=True, help="The site, list or person it came from.")  # fmt: skip
    channel_id = fields.Many2one("attribution.channel", string="Channel", ondelete="set null",
                                 index=True, help="The kind of link or contact: email, search, "
                                 "phone…")  # fmt: skip
    attribution_term = fields.Char(string="Search words", copy=False)
    attribution_content = fields.Char(string="Link", copy=False,
                                      help="Which link or ad of the campaign.")  # fmt: skip
    attribution_url = fields.Char(string="Landing page", copy=False)
    attribution_referrer = fields.Char(string="Came from", copy=False)

    @api.model
    @api.private
    def _attribution_values(self, entries: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
        """The attribution of new records from what is known of each visit: ``url`` (the page
        with its ``utm_*`` parameters), ``referrer``, or ``utm_*`` keys. The statements do not
        depend on how many entries there are."""
        entries = list(entries)
        terms = [terms_of(entry) for entry in entries]
        ids = {
            field: self.env[model]._named(t[parameter] for t in terms if parameter in t)
            for field, (parameter, model) in PARAMETERS.items()
        }
        result = []
        for entry, found in zip(entries, terms, strict=True):
            values: dict[str, Any] = {
                field: ids[field][key_of(found[parameter])]
                for field, (parameter, _model) in PARAMETERS.items() if parameter in found
            }  # fmt: skip
            texts = {
                "attribution_term": found.get("utm_term"),
                "attribution_content": found.get("utm_content"),
                "attribution_url": _text(entry.get("url"))[:MAX_URL],
                "attribution_referrer": _text(entry.get("referrer"))[:MAX_URL],
            }
            values.update({name: text for name, text in texts.items() if text})
            result.append(values)
        return result
