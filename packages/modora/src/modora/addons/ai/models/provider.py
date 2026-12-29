# SPDX-License-Identifier: Apache-2.0
"""Model providers: where Ora's models run (a vendor's API or a server of the company's own)."""

from __future__ import annotations

import json
import os
import time
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa

from modora import _, ui, view
from modora.ai import PROTOCOLS, Message, Provider, ProviderError, Request, make_provider
from modora.db.errors import LockNotAvailable
from modora.exceptions import UserError
from modora.orm import api, fields, models

KINDS = [
    ("anthropic", "Anthropic Messages API"),
    ("openai", "OpenAI-compatible (chat completions)"),
    ("gemini", "Google Gemini API"),
    ("fake", "Scripted (tests and demos)"),
]
#: Server environment variables a provider may take its key from.
KEY_ENV_PREFIX = "MODORA_AI_"
#: How long a built provider (and its HTTP connection pool) is kept per process.
CLIENT_SECONDS = 600
#: The longest wait of a check (Test, Load models): one try, so the form answers in time.
CHECK_SECONDS = 30


class AiProvider(models.Model):
    _name = "ai.provider"
    _description = "AI provider"
    _order = "sequence, id"

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    kind = fields.Selection(KINDS, string="Protocol", required=True, default="anthropic")
    base_url = fields.Char(
        "Base URL",
        help="Leave empty for the vendor's API; set it for a compatible server of your own "
        "(e.g. http://localhost:8080/v1).",
    )
    api_key = fields.Char("Stored API key", private=True, copy=False)
    new_api_key = fields.Char(
        "API key", compute="_compute_new_api_key", inverse="_inverse_new_api_key",
        help="Never shown again once saved; leave empty to keep the current key.",
    )  # fmt: skip
    has_key = fields.Boolean("Key set", compute="_compute_has_key")
    key_env = fields.Char(
        "Key from environment",
        help=f"The name of a server environment variable holding the key (it must start with "
        f"{KEY_ENV_PREFIX}); used when no key is stored.",
    )
    timeout = fields.Integer("Timeout (seconds)", default=300)
    company_id = fields.Many2one(
        "org.company", string="Company", ondelete="cascade",
        help="Empty: every company may use the provider.",
    )  # fmt: skip
    active = fields.Boolean(default=True)
    fake_script = fields.Json(
        "Script",
        help="(Scripted providers) the answers in order: texts, or objects such as "
        '{"tool": "search", "arguments": {...}}. The last answer repeats.',
    )
    llm_ids = fields.One2many("ai.llm", "provider_id", string="Models")
    last_test = fields.Text("Last check", readonly=True)

    @api.depends("api_key")
    def _compute_has_key(self) -> None:
        rows = {row["id"]: row["api_key"] for row in self.sudo().read(["api_key"])}
        for provider in self:
            provider.has_key = bool(rows.get(provider.id))

    @api.constrains("key_env")
    def _check_key_env(self) -> None:
        for provider in self:
            if provider.key_env and not provider.key_env.startswith(KEY_ENV_PREFIX):
                raise UserError(
                    _(
                        "The key's environment variable must start with {KEY_ENV_PREFIX}.",
                        KEY_ENV_PREFIX=KEY_ENV_PREFIX,
                    )
                )

    # ------------------------------------------------------------ the key
    def _compute_new_api_key(self) -> None:
        for provider in self:
            provider.new_api_key = False  # write-only

    def _inverse_new_api_key(self) -> None:
        for provider in self:
            if provider.new_api_key and provider.new_api_key.strip():
                provider.sudo().api_key = _clean_key(provider.new_api_key)
        self.invalidate_recordset(["new_api_key"])  # never echoed back, even to its writer

    @api.private
    def _key(self) -> str | None:
        self.ensure_one()
        found = self.sudo().api_key
        if not found and self.key_env and self.key_env.startswith(KEY_ENV_PREFIX):
            found = os.environ.get(self.key_env)
        return _clean_key(found, self.name) if found and found.strip() else None

    # ------------------------------------------------------------ the client
    @api.private
    def _client(self, check: bool = False) -> Provider:
        """The :class:`modora.ai.Provider` of this record, kept per process while its configuration
        stays the same (it holds the HTTP connection pool). ``check``: a new one for a check
        made while the user waits, which tries once and waits at most :data:`CHECK_SECONDS`
        (close it after use)."""
        self.ensure_one()
        provider = self.sudo()
        if provider.kind not in PROTOCOLS:
            raise UserError(_("Unknown AI protocol {kind!r}.", kind=provider.kind))
        capabilities = {
            llm.model_id: llm._capabilities()
            for llm in provider.with_context(active_test=False).llm_ids
        }
        key_value = provider._key() if provider.kind != "fake" else None
        stamp = (provider.kind, provider.base_url, key_value, provider.timeout,
                 json.dumps(provider.fake_script, sort_keys=True, default=str),
                 repr(sorted(capabilities.items())))  # fmt: skip
        cache = self.env.registry.cache
        key = f"ai.provider:{provider.id}"
        found = cache.get(key)
        if found and found[0] == stamp and found[1] > time.monotonic() and not check:
            return found[2]
        if provider.kind == "fake":
            client = make_provider("fake", script=list(provider.fake_script or []),
                                   repeat_last=True, capabilities=capabilities or None)  # fmt: skip
        else:
            if not key_value and not provider.base_url:
                raise UserError(
                    _("The AI provider {provider} has no API key.", provider=provider.name)
                )
            timeout = float(provider.timeout or 300)
            client = make_provider(
                provider.kind,
                api_key=key_value,
                base_url=provider.base_url or None,
                capabilities=capabilities or None,
                timeout=min(timeout, CHECK_SECONDS) if check else timeout,
                **({"max_retries": 0} if check else {}),
            )
        if not check:
            cache[key] = (stamp, time.monotonic() + CLIENT_SECONDS, client)
        return client

    @api.private
    def _lock_for_check(self) -> None:
        """Raise a :class:`UserError` when a save of the providers is still running: the check
        would use the values from before it."""
        if self.env.cr.dialect != "postgresql":
            return  # SQLite has one writer at a time anyway
        table = self._sa_table
        stmt = sa.select(table.c.id).where(table.c.id.in_(self.ids)).with_for_update(nowait=True)
        try:
            with self.env.cr.savepoint(flush=False):
                self.env.cr.execute(stmt)
        except LockNotAvailable:
            raise UserError(
                _("This provider is busy: a save of it is still running. Try again in a moment.")
            ) from None

    def action_test(self) -> bool:
        """Send a short request to the provider's first model and note the answer. A provider
        without models yet is checked by listing its models (no tokens spent)."""
        self.check_access("write")
        self._lock_for_check()
        for provider in self:
            llm = provider.llm_ids.filtered("active")[:1]
            client = provider._client(check=True)
            if not llm:
                try:
                    with self.env.cr.outside():
                        listed = client.models()
                except ProviderError as error:
                    provider.sudo().last_test = f"Failed: {error}"
                    continue
                finally:
                    client.close()
                chat = len({info.id for info in listed if info.chat})
                provider.sudo().last_test = _(
                    "Connected: {name} lists {count} chat models. Load models to add them, then "
                    "test again to ask the first one.", name=provider.name, count=chat,
                )  # fmt: skip
                continue
            request = Request(llm.model_id, [Message.user("Reply with the word OK.")],
                              max_tokens=16, cache=False)  # fmt: skip
            try:
                response = llm._complete(request, purpose="test", client=client)
            except ProviderError as error:
                provider.sudo().last_test = f"Failed: {llm.name}: {error}"
                continue
            finally:
                client.close()
            provider.sudo().last_test = (
                f"OK, {llm.name} answered {response.message.text.strip()[:80]!r} "
                f"({response.usage.total} tokens)."
            )
        return True

    def action_load_models(self) -> bool:
        """Add the chat models the provider lists that it doesn't run yet (a catalogue entry
        of the same protocol and id that no provider runs is linked instead), and note what
        was done. Listing costs no tokens and checks the key and the address too."""
        self.check_access("write")
        self._lock_for_check()
        llms = self.env["ai.llm"].with_context(active_test=False)
        for provider in self:
            client = provider._client(check=True)
            try:
                with self.env.cr.outside():
                    listed = client.models()
            except ProviderError as error:
                provider.sudo().last_test = _("Loading the models failed: {error}", error=error)
                continue
            finally:
                client.close()
            chat, seen = [], set()  # once each, as first listed
            for info in listed:
                if info.chat and info.id not in seen:
                    seen.add(info.id)
                    chat.append(info)
            skipped = len({info.id for info in listed if not info.chat})
            known = llms.search([("kind", "=", provider.kind),
                                 ("model_id", "in", [info.id for info in chat])])  # fmt: skip
            runs = {llm.model_id for llm in known if llm.provider_id == provider}
            free = {llm.model_id: llm for llm in known if not llm.provider_id}
            linked = llms.browse([free[info.id].id for info in chat
                                  if info.id not in runs and info.id in free])  # fmt: skip
            linked.write({"provider_id": provider.id})
            caps = PROTOCOLS[provider.kind].default_capabilities
            last = max([0, *provider.with_context(active_test=False).llm_ids.mapped("sequence")])
            today = datetime.now(UTC).date().isoformat()
            new = [
                {
                    "name": info.name or info.id, "model_id": info.id, "kind": provider.kind,
                    "provider_id": provider.id, "sequence": last + 10 * (index + 1),
                    "context_window": info.context_window or 0,
                    "max_output": info.max_output or 0,
                    "supports_tools": caps.tools, "supports_images": caps.images,
                    "supports_pdf": caps.pdf,
                    "supports_structured_output": caps.structured_output,
                    "supports_prompt_caching": caps.prompt_caching,
                    "company_ids": [provider.company_id.id] if provider.company_id else [],
                    "note": _("Listed by {name} on {date}: set its prices, and check its "
                              "capabilities.", name=provider.name, date=today),
                }
                for index, info in enumerate(
                    i for i in chat if i.id not in runs and i.id not in free)
            ]  # fmt: skip
            if new:
                llms.create(new)
            said = [
                _("New models: {count}.", count=len(new)),
                _("Linked to the catalogue: {count}.", count=len(linked)) if linked else "",
                _("Already there: {count}.", count=len(runs)),
                _("Left out, not chat models: {count}.", count=skipped) if skipped else "",
            ]
            provider.sudo().last_test = " ".join(filter(None, said))  # fmt: skip
        return True

    @view(id="provider_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("sequence", widget="handle"), ui.field("name"), ui.field("kind"),
                       ui.field("base_url"), ui.field("company_id"), ui.field("has_key"),
                       ui.field("active"))  # fmt: skip

    @view(id="provider_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(ui.button("action_load_models", string="Load models", type="object"),
                      ui.button("action_test", string="Test", type="object")),
            ui.sheet(
                ui.group(
                    ui.group(ui.field("name"), ui.field("kind"), ui.field("base_url"),
                             ui.field("company_id"), ui.field("active"), name="provider"),
                    ui.group(ui.field("new_api_key", options={"password": True},
                                      placeholder="Unchanged when empty"),
                             ui.field("has_key"), ui.field("key_env"), ui.field("timeout"),
                             ui.field("last_test"), name="connection"),
                ),
                ui.field("fake_script", invisible="kind != 'fake'"),
                ui.field("llm_ids"),
            ),
        )  # fmt: skip


def _clean_key(value: str, provider: str | None = None) -> str:
    """``value`` without the blanks around it; raises a :class:`UserError` when what is left
    cannot be a key: a space or a character outside printable ASCII (HTTP headers carry ASCII
    only), as when more than the key was pasted."""
    key = value.strip()
    for position, char in enumerate(key, 1):
        if not ("!" <= char <= "~"):
            of = f" of {provider}" if provider else ""
            kind = "a space" if char.isspace() else "a character that is not plain ASCII"
            raise UserError(
                _(
                    "The API key{of} has {kind} at character {position}: it looks like more than the key was pasted. Paste only the key again.",
                    of=of,
                    kind=kind,
                    position=position,
                )
            )
    return key
