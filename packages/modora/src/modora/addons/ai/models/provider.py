# SPDX-License-Identifier: Apache-2.0
"""Model providers: where Ora's models run (a vendor's API or a server of the company's own)."""

from __future__ import annotations

import json
import os
import time
from typing import Any

from modora import ui, view
from modora.ai import PROTOCOLS, Message, Provider, ProviderError, Request, make_provider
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
    last_test = fields.Text("Last test", readonly=True)

    @api.depends("api_key")
    def _compute_has_key(self) -> None:
        rows = {row["id"]: row["api_key"] for row in self.sudo().read(["api_key"])}
        for provider in self:
            provider.has_key = bool(rows.get(provider.id))

    @api.constrains("key_env")
    def _check_key_env(self) -> None:
        for provider in self:
            if provider.key_env and not provider.key_env.startswith(KEY_ENV_PREFIX):
                raise UserError(f"The key's environment variable must start with {KEY_ENV_PREFIX}.")

    # ------------------------------------------------------------ the key
    def _compute_new_api_key(self) -> None:
        for provider in self:
            provider.new_api_key = False  # write-only

    def _inverse_new_api_key(self) -> None:
        for provider in self:
            if provider.new_api_key:
                provider.sudo().api_key = provider.new_api_key
        self.invalidate_recordset(["new_api_key"])  # never echoed back, even to its writer

    @api.private
    def _key(self) -> str | None:
        self.ensure_one()
        stored = self.sudo().api_key
        if stored:
            return stored
        if self.key_env and self.key_env.startswith(KEY_ENV_PREFIX):
            return os.environ.get(self.key_env) or None
        return None

    # ------------------------------------------------------------ the client
    @api.private
    def _client(self) -> Provider:
        """The :class:`modora.ai.Provider` of this record, kept per process while its configuration
        stays the same (it holds the HTTP connection pool)."""
        self.ensure_one()
        provider = self.sudo()
        if provider.kind not in PROTOCOLS:
            raise UserError(f"Unknown AI protocol {provider.kind!r}.")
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
        if found and found[0] == stamp and found[1] > time.monotonic():
            return found[2]
        if provider.kind == "fake":
            client = make_provider("fake", script=list(provider.fake_script or []),
                                   repeat_last=True, capabilities=capabilities or None)  # fmt: skip
        else:
            if not key_value and not provider.base_url:
                raise UserError(f"The AI provider {provider.name} has no API key.")
            client = make_provider(
                provider.kind,
                api_key=key_value,
                base_url=provider.base_url or None,
                capabilities=capabilities or None,
                timeout=float(provider.timeout or 300),
            )
        cache[key] = (stamp, time.monotonic() + CLIENT_SECONDS, client)
        return client

    def action_test(self) -> bool:
        """Send a short request to the provider's first model and note the answer."""
        self.check_access("write")
        for provider in self:
            llm = provider.llm_ids.filtered("active")[:1]
            if not llm:
                raise UserError(f"Add a model to {provider.name} before testing it.")
            request = Request(llm.model_id, [Message.user("Reply with the word OK.")],
                              max_tokens=16, cache=False)  # fmt: skip
            try:
                response = llm._complete(request, purpose="test")
            except ProviderError as error:
                provider.sudo().last_test = f"Failed: {error}"
                continue
            provider.sudo().last_test = (
                f"OK, {llm.name} answered {response.message.text.strip()[:80]!r} "
                f"({response.usage.total} tokens)."
            )
        return True

    @view(id="provider_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(ui.field("sequence", widget="handle"), ui.field("name"), ui.field("kind"),
                       ui.field("base_url"), ui.field("company_id"), ui.field("has_key"),
                       ui.field("active"))  # fmt: skip

    @view(id="provider_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.header(ui.button("action_test", string="Test", type="object")),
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
