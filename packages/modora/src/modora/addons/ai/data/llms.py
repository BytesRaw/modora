# SPDX-License-Identifier: Apache-2.0
"""The model catalogue shipped with the addon: limits and list prices (US dollars per million
tokens) as published by the vendors when checked. Administrators edit them, so the records are
loaded on install only; add models of your own servers the same way."""

from modora.data import record

NOUPDATE = True

CHECKED = "Vendor list price, checked 2026-12."


def _llm(xml_id: str, name: str, model_id: str, kind: str, sequence: int, **values):
    return record(xml_id, "ai.llm", name=name, model_id=model_id, kind=kind, sequence=sequence,
                  **values)  # fmt: skip


_ANTHROPIC = {"supports_tools": True, "supports_images": True, "supports_pdf": True,
              "supports_structured_output": True, "supports_prompt_caching": True,
              "context_window": 1_000_000, "note": CHECKED}  # fmt: skip
_OPENAI = {"supports_tools": True, "supports_images": True, "supports_pdf": False,
           "supports_structured_output": True, "supports_prompt_caching": False,
           "note": CHECKED + " Caching is automatic; set the context window."}  # fmt: skip

RECORDS = [
    _llm("llm_claude_opus", "Claude Opus 5.5", "claude-opus-5-5", "anthropic", 10,
         max_output=128_000, price_input=4.0, price_output=20.0, price_cache_read=0.2,
         price_cache_write=5.0, **_ANTHROPIC),
    _llm("llm_claude_sonnet", "Claude Sonnet 5.5", "claude-sonnet-5-5", "anthropic", 20,
         max_output=128_000, price_input=2.0, price_output=10.0, price_cache_read=0.1,
         price_cache_write=2.5, **_ANTHROPIC),
    _llm("llm_claude_haiku", "Claude Haiku 5.5", "claude-haiku-5-5", "anthropic", 30,
         price_input=0.1, price_output=0.5, price_cache_write=0.125, **_ANTHROPIC),
    _llm("llm_gpt_5_5", "GPT-5.5", "gpt-5.5", "openai", 40,
         price_input=5.0, price_output=30.0, price_cache_read=0.5, **_OPENAI),
    _llm("llm_gpt_5_4", "GPT-5.4", "gpt-5.4", "openai", 50,
         price_input=2.5, price_output=15.0, price_cache_read=0.25, **_OPENAI),
    _llm("llm_gpt_5_4_mini", "GPT-5.4 mini", "gpt-5.4-mini", "openai", 60,
         price_input=0.75, price_output=4.5, price_cache_read=0.075, **_OPENAI),
    _llm("llm_gemini_flash", "Gemini Flash", "gemini-3.7-flash", "gemini", 70, active=False,
         supports_tools=True, supports_images=True, supports_pdf=True,
         supports_structured_output=True, supports_prompt_caching=False,
         price_input=0.75, price_output=3.75,
         note="Check the model id and prices with the vendor before activating."),
]  # fmt: skip
