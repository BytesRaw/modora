# SPDX-License-Identifier: Apache-2.0
"""Manual check of a model server: the two-tool conversation of the protocol tests.

    uv run python tools/ai_check.py --base-url http://localhost:8080/v1 --model qwen2.5
    uv run python tools/ai_check.py --protocol anthropic --model claude-haiku-5-5   # key from env

The API key is read from ``MODORA_AI_KEY`` (never pass it on the command line). Prints each
step and exits with 1 when the model did not call both tools and answer.
"""

from __future__ import annotations

import argparse
import os
import sys

from modora.ai import Capabilities, Message, Request, Tool, make_provider, run_tools

TOOLS = [
    Tool("find_order", "Find a sales order by its reference. Returns its total and currency.",
         {"type": "object", "properties": {"reference": {"type": "string"}},
          "required": ["reference"]}),
    Tool("convert_currency", "Convert an amount from one currency to another.",
         {"type": "object", "properties": {"amount": {"type": "number"},
                                           "source": {"type": "string"},
                                           "target": {"type": "string"}},
          "required": ["amount", "source", "target"]}),
]  # fmt: skip


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--protocol", default="openai", choices=["openai", "anthropic", "gemini"])
    parser.add_argument("--base-url")
    parser.add_argument("--model", required=True)
    parser.add_argument("--no-tools", action="store_true", help="test the prompt fallback")
    args = parser.parse_args()
    called: list[str] = []

    def find(arguments: dict) -> dict:
        called.append("find_order")
        return {"reference": arguments.get("reference"), "amount_total": 120.0, "currency": "USD"}

    def convert(arguments: dict) -> dict:
        called.append("convert_currency")
        return {"amount": round(float(arguments.get("amount", 0)) * 0.92, 2),
                "currency": arguments.get("target")}  # fmt: skip

    caps = Capabilities(tools=not args.no_tools, images=False, pdf=False)
    provider = make_provider(args.protocol, base_url=args.base_url,
                             api_key=os.environ.get("MODORA_AI_KEY"), capabilities=caps)  # fmt: skip
    request = Request(
        args.model,
        [Message.user("How much is order S00042 in euros? Use the tools.")],
        system="You answer questions about a shop. Use the tools to look things up.",
        tools=TOOLS, max_tokens=1024,
    )  # fmt: skip
    result = run_tools(provider, request, {"find_order": find, "convert_currency": convert})
    for message in result.messages[1:]:
        for part in message.parts:
            print(f"{message.role:>9}: {part}")
    print(f"usage: {result.usage}; tools called: {called}")
    ok = called == ["find_order", "convert_currency"] and "110" in result.response.text
    print("OK" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
