# SPDX-License-Identifier: Apache-2.0
"""The catalogue of models Ora may call: their protocol, limits, prices and capabilities."""

from __future__ import annotations

import time
from typing import Any

from modora import _, ui, view
from modora.ai import Capabilities, ProviderError, Request, Response, Usage
from modora.exceptions import UserError
from modora.orm import api, fields, models

from .provider import KINDS

PURPOSES = [("agent", "Assistant"), ("fast", "Quick tasks")]
#: ``sys.config`` parameters naming the default model of each purpose.
PURPOSE_PARAMS = {"agent": "ai.llm_agent", "fast": "ai.llm_fast"}


class AiLlm(models.Model):
    _name = "ai.llm"
    _description = "AI model"
    _order = "sequence, id"

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    model_id = fields.Char(
        "Model id", required=True, help="The model's name in the provider's API."
    )
    kind = fields.Selection(KINDS, string="Protocol", required=True)
    provider_id = fields.Many2one(
        "ai.provider", string="Provider", ondelete="set null",
        help="Empty: the first active provider of the same protocol for the company.",
    )  # fmt: skip
    context_window = fields.Integer("Context window (tokens)")
    max_output = fields.Integer("Longest answer (tokens)")
    price_input = fields.Float("Input price", digits=(12, 4), help="US dollars per million tokens.")
    price_output = fields.Float("Output price", digits=(12, 4),
                                help="US dollars per million tokens.")  # fmt: skip
    price_cache_read = fields.Float("Cached input price", digits=(12, 4),
                                    help="US dollars per million tokens read from the cache.")  # fmt: skip
    price_cache_write = fields.Float("Cache write price", digits=(12, 4),
                                     help="US dollars per million tokens written to the cache.")  # fmt: skip
    supports_tools = fields.Boolean("Tools", default=True)
    supports_images = fields.Boolean("Images", default=True)
    supports_pdf = fields.Boolean("PDF documents")
    supports_structured_output = fields.Boolean("Structured output")
    supports_prompt_caching = fields.Boolean("Prompt caching")
    active = fields.Boolean(default=True)
    company_ids = fields.Many2many(
        "org.company", string="Companies",
        help="The companies whose users Ora may run on this model (empty: every company).",
    )  # fmt: skip
    note = fields.Char(help="Where the figures come from, and when they were checked.")

    # ------------------------------------------------------------ choosing
    @api.model
    @api.private
    def _for_purpose(self, purpose: str = "agent") -> Any:
        """The model chosen in the settings for ``purpose`` (``agent`` or ``fast``), else the
        first active model with a provider; raises a :class:`UserError` when there is none."""
        param = PURPOSE_PARAMS.get(purpose, PURPOSE_PARAMS["agent"])
        value = self.env["sys.config"].sudo().get_param(param)
        llm = self.browse()
        if value and str(value).isdigit():
            llm = self.sudo().browse(int(value)).exists().filtered("active")
        if llm and not llm._allowed():
            llm = self.browse()
        if not llm:
            for candidate in self.sudo().search([]):
                if candidate._allowed() and candidate._provider(raise_if_none=False):
                    llm = candidate
                    break
        if not llm:
            raise UserError(_("Ora is not set up yet: an administrator adds an AI provider and a "
                            "model in Settings."))  # fmt: skip
        return llm.with_env(self.env)

    @api.private
    def _allowed(self) -> bool:
        """Whether the current company lets Ora use this model."""
        self.ensure_one()
        companies = self.sudo().company_ids
        return not companies or self.env.company in companies

    @api.private
    def _check_allowed(self) -> None:
        if not self._allowed():
            raise UserError(_("{sudo} is not one of the models {company} lets Ora use.", sudo=self.sudo().name, company=self.env.company.name))  # fmt: skip

    @api.private
    def _provider(self, raise_if_none: bool = True) -> Any:
        """The provider that runs the model for the current company."""
        self.ensure_one()
        llm = self.sudo()
        company = self.env.company.id
        own = llm.provider_id
        if own and own.active and (not own.company_id or own.company_id.id == company):
            return own
        provider = self.env["ai.provider"].sudo().search(
            [("kind", "=", llm.kind), "|", ("company_id", "=", False),
             ("company_id", "=", company)], limit=1,
        )  # fmt: skip
        if not provider and raise_if_none:
            raise UserError(_("No active AI provider runs {llm}.", llm=llm.name))
        return provider

    @api.private
    def _capabilities(self) -> Capabilities:
        self.ensure_one()
        return Capabilities(
            tools=self.supports_tools, images=self.supports_images, pdf=self.supports_pdf,
            structured_output=self.supports_structured_output,
            prompt_caching=self.supports_prompt_caching,
        )  # fmt: skip

    @api.private
    def _cost(self, usage: Usage) -> float:
        """The price of ``usage`` in US dollars."""
        self.ensure_one()
        return (
            usage.input_tokens * (self.price_input or 0.0)
            + usage.output_tokens * (self.price_output or 0.0)
            + usage.cache_read_tokens * (self.price_cache_read or self.price_input or 0.0)
            + usage.cache_write_tokens * (self.price_cache_write or self.price_input or 0.0)
        ) / 1_000_000

    # ------------------------------------------------------------ calling
    @api.private
    def _complete(
        self, request: Request, purpose: str = "agent", chat: Any = None, client: Any = None
    ) -> Response:
        """Call the model once as the current user: budgets are checked first and the call is
        recorded as an ``ai.run`` (tokens, cost, duration, outcome). Raises
        :class:`UserError` over budget and :class:`ProviderError` when the call fails.
        A request or job is committed before the call: no connection waits for the answer
        (:meth:`modora.db.Cursor.outside`).
        ``client``: the :class:`modora.ai.Provider` to call (default: the model's provider's)."""
        self.ensure_one()
        self._check_allowed()
        client = client or self._provider()._client()
        run = self.env["ai.run"]._begin(self, purpose, chat=chat)
        request = request.with_(model=self.sudo().model_id)
        started = time.monotonic()
        try:
            with self.env.cr.outside():
                response = client.complete(request)
        except ProviderError as error:
            run._finish(Usage(), "error", time.monotonic() - started, error=str(error))
            raise
        outcome = "done" if response.stop_reason != "error" else "error"
        run._finish(response.usage, outcome, time.monotonic() - started)
        return response

    @view(id="llm_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("sequence", widget="handle"), ui.field("name"), ui.field("model_id"),
            ui.field("kind"), ui.field("provider_id"), ui.field("context_window"),
            ui.field("price_input"), ui.field("price_output"), ui.field("active"),
        )  # fmt: skip

    @view(id="llm_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(ui.sheet(
            ui.group(
                ui.group(ui.field("name"), ui.field("model_id"), ui.field("kind"),
                         ui.field("provider_id"), ui.field("active"), name="model"),
                ui.group(ui.field("context_window"), ui.field("max_output"),
                         ui.field("price_input"), ui.field("price_output"),
                         ui.field("price_cache_read"), ui.field("price_cache_write"),
                         name="limits"),
            ),
            ui.group(
                ui.group(ui.field("supports_tools"), ui.field("supports_images"),
                         ui.field("supports_pdf"), name="accepts"),
                ui.group(ui.field("supports_structured_output"),
                         ui.field("supports_prompt_caching"), ui.field("note"),
                         name="features"),
                string="Capabilities",
            ),
            ui.group(ui.field("company_ids", widget="many2many_tags"), name="companies"),
        ))  # fmt: skip
