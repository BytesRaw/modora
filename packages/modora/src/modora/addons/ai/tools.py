# SPDX-License-Identifier: Apache-2.0
"""Ora's tools: what the model may ask the server to do.

Every tool runs as the signed-in user through the same entry point as RPC
(:func:`modora.http.rpc.call_method`): public methods only, the user's access rules, the
companies the user may use. Tools that change data or send something out have ``confirm``
set: the agent turns their calls into pending actions (``ai.action``) that run only once the
user approves them.

Addons add tools by extending ``ai.toolbox``::

    class Toolbox(models.AbstractModel):
        _inherit = "ai.toolbox"

        @api.private
        def _tools(self):
            return [*super()._tools(), AiTool("find_order", "…", {...}, run=find_order)]
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from modora.ai import Tool
from modora.http.responses import RawJSON
from modora.http.rpc import call_method
from modora.tools import json as fast_json

#: Most records a search tool returns.
MAX_RECORDS = 100


@dataclass(frozen=True, slots=True)
class AiTool:
    """A tool: ``run(env, arguments)`` returns a JSON-friendly result. With ``confirm``,
    ``preview(env, arguments)`` describes the exact change for the user to approve."""

    name: str
    description: str
    parameters: Mapping[str, Any]
    run: Callable[[Any, dict[str, Any]], Any]
    confirm: bool = False
    preview: Callable[[Any, dict[str, Any]], str] | None = None

    def spec(self) -> Tool:
        return Tool(self.name, self.description, self.parameters)


def call(env: Any, model: str, method: str, ids: list[int] | None = None,
         args: list[Any] | None = None, kwargs: Mapping[str, Any] | None = None) -> Any:  # fmt: skip
    """Call a public model method as RPC does, with a JSON-friendly result."""
    result = call_method(env, model, method, ids=ids, args=args, kwargs=kwargs)
    if isinstance(result, RawJSON):
        return fast_json.loads(result.data)
    if hasattr(result, "_ids") and hasattr(result, "env"):
        return list(result.ids)
    return result


# ---------------------------------------------------------------- the base tools
def _search_records(env: Any, arguments: dict[str, Any]) -> Any:
    limit = min(int(arguments.get("limit") or 20), MAX_RECORDS)
    kwargs = {
        "domain": arguments.get("domain") or [],
        "fields": arguments.get("fields") or ["display_name"],
        "limit": limit,
    }
    if arguments.get("order"):
        kwargs["order"] = arguments["order"]
    return call(env, arguments["model"], "search_read", kwargs=kwargs)


def _update_records(env: Any, arguments: dict[str, Any]) -> Any:
    ids = [int(i) for i in arguments["ids"]]
    call(env, arguments["model"], "write", ids=ids, args=[arguments["values"]])
    return {"updated": ids}


def _preview_update(env: Any, arguments: dict[str, Any]) -> str:
    model, ids, values = arguments["model"], [int(i) for i in arguments["ids"]], arguments["values"]
    names = sorted(values)
    rows = call(env, model, "read", ids=ids, args=[["display_name", *names]])
    fields = env[model]._fields
    lines = []
    for row in rows:
        changes = ", ".join(
            f"{fields[name].string if name in fields else name}: "
            f"{_shown(row.get(name))} → {_shown(values[name])}"
            for name in names
        )
        lines.append(f"{row.get('display_name') or row['id']}: {changes}")
    return f"Change {len(rows)} {env[model]._description} record(s):\n" + "\n".join(lines)


def _shown(value: Any) -> str:
    if isinstance(value, list | tuple) and len(value) == 2 and isinstance(value[1], str):
        return value[1]  # a many2one as (id, name)
    if value is False or value is None:
        return "(empty)"
    return str(value)


_MODEL = {"type": "string", "description": "The model's technical name, e.g. contact.contact."}


def base_tools() -> list[AiTool]:
    """The tools every database offers (``ai.toolbox._tools``)."""
    return [
        AiTool(
            "search_records",
            "Search records of a model and read some of their fields. The domain is a list of "
            'conditions such as [["state", "=", "draft"]].',
            {
                "type": "object",
                "properties": {
                    "model": _MODEL,
                    "domain": {"type": "array", "description": "Search conditions."},
                    "fields": {"type": "array", "items": {"type": "string"}},
                    "limit": {"type": "integer", "minimum": 1, "maximum": MAX_RECORDS},
                    "order": {"type": "string", "description": 'e.g. "date desc"'},
                },
                "required": ["model"],
            },
            _search_records,
        ),
        AiTool(
            "update_records",
            "Change field values of records. The user approves the change before it is made.",
            {
                "type": "object",
                "properties": {
                    "model": _MODEL,
                    "ids": {"type": "array", "items": {"type": "integer"}},
                    "values": {"type": "object", "description": "New values by field name."},
                },
                "required": ["model", "ids", "values"],
            },
            _update_records,
            confirm=True,
            preview=_preview_update,
        ),
    ]
