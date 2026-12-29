# SPDX-License-Identifier: Apache-2.0
"""``/mcp``: Ora's tools for external agents, over the Model Context Protocol.

The Streamable HTTP transport, stateless: each ``POST /mcp`` carries one JSON-RPC message and
gets one JSON answer (``initialize``, ``ping``, ``tools/list``, ``tools/call``); notifications
and responses get ``202 Accepted``. There is no server-to-client stream, so ``GET`` answers
``405``.

Agents sign in with an API key (``Authorization: Bearer …``) whose user must be allowed to use
the assistant. The tools are those Ora has (:mod:`modora.addons.ai.tools`), run with the key's
user's rights; the key's scope applies: a read-only key is offered the read-only tools only
(and refused the others), and a key limited to some models may use only those. Each tool is
annotated read-only or destructive, so clients can ask their user before a change: changes run
at once here, without Ora's approval cards, and are recorded in the audit log.
"""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import urlsplit

from starlette.responses import Response

from modora import _, __version__
from modora.addons.ai.agent import _as_text
from modora.addons.ai.tools import AiTool
from modora.addons.base.models.sys_audit import audit
from modora.exceptions import AccessError, UserError
from modora.http import Controller, api_scoped, check_api_scope, request, route
from modora.http.errors import Forbidden, HTTPError
from modora.tools import json as fast_json

_logger = logging.getLogger(__name__)

#: Protocol versions understood, newest first.
PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS = -32700, -32600, -32601, -32602
INSTRUCTIONS = (
    "Tools to read and change the records of this business database, with the rights of the "
    "API key's user. Start with list_models and describe_model to learn the models and their "
    "fields; tools marked destructive overwrite or delete data, so ask your user first."
)


class Mcp(Controller):
    @route("/mcp", type="http", auth="bearer", methods=["POST"], csrf=False)
    @api_scoped  # tools/call checks the key's scope itself
    def message(self) -> Response:
        """One JSON-RPC message from an MCP client."""
        _check_origin()
        version = request.headers.get("mcp-protocol-version")
        if version and version not in PROTOCOL_VERSIONS:
            return _error(None, INVALID_REQUEST, f"Unsupported protocol version {version}",
                          status=400)  # fmt: skip
        try:
            message = fast_json.loads(request.body or b"")
        except ValueError:
            return _error(None, PARSE_ERROR, "Parse error: send one JSON-RPC message")
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return _error(None, INVALID_REQUEST, "Send one JSON-RPC 2.0 message (no batches)")
        if "method" not in message or "id" not in message:
            return Response(status_code=202)  # a notification, or a response to us
        call_id = message["id"]
        params = message.get("params") or {}
        if not isinstance(params, dict):
            return _error(call_id, INVALID_PARAMS, "params must be an object")
        env = request.env
        if not env.user.has_group("ai.group_user"):
            raise Forbidden(_("This API key's user may not use the assistant."))
        method = message["method"]
        if method == "initialize":
            result = _initialize(env, params)
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": [_describe(tool) for tool in _tools(env)]}
        elif method == "tools/call":
            tool = next((t for t in _tools(env, every=True) if t.name == params.get("name")), None)
            if tool is None:
                return _error(call_id, INVALID_PARAMS, f"Unknown tool {params.get('name')!r}")
            arguments = params.get("arguments") or {}
            if not isinstance(arguments, dict):
                return _error(call_id, INVALID_PARAMS, "arguments must be an object")
            result = _call(env, tool, arguments)
        else:
            return _error(call_id, METHOD_NOT_FOUND, f"Method not found: {method}")
        return request.make_json_response({"jsonrpc": "2.0", "id": call_id, "result": result})

    @route("/mcp", type="http", auth="bearer", methods=["GET", "DELETE"], csrf=False)
    @api_scoped
    def stream(self) -> Response:
        """No server-to-client stream and no sessions to end."""
        return Response(status_code=405, headers={"Allow": "POST"})


def _check_origin() -> None:
    """Refuse requests a web page on another site makes (DNS rebinding)."""
    origin = request.headers.get("origin")
    if origin and urlsplit(origin).netloc != request.headers.get("host", ""):
        raise Forbidden(_("Cross-origin requests to /mcp are not allowed."))


def _error(call_id: Any, code: int, message: str, status: int = 200) -> Response:
    body = {"jsonrpc": "2.0", "id": call_id, "error": {"code": code, "message": message}}
    return request.make_json_response(body, status=status)


def _initialize(env: Any, params: dict[str, Any]) -> dict[str, Any]:
    asked = params.get("protocolVersion")
    version = asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
    name = env["ai.chat"]._ora_name()
    return {
        "protocolVersion": version,
        "capabilities": {"tools": {"listChanged": False}},
        "serverInfo": {"name": "modora", "title": f"{name} (Modora)", "version": __version__},
        "instructions": INSTRUCTIONS,
    }


def _tools(env: Any, every: bool = False) -> list[AiTool]:
    """The tools of the key: the read-only ones for a read-only key (``every``: all, so a call
    to another is refused with the reason rather than as unknown)."""
    tools = env["ai.toolbox"]._tools()
    if request.api_read_only and not every:
        tools = [tool for tool in tools if tool.reads_only]
    return tools


def _describe(tool: AiTool) -> dict[str, Any]:
    annotations: dict[str, Any] = {
        "title": tool.name.replace("_", " ").capitalize(),
        "readOnlyHint": tool.reads_only,
        "openWorldHint": False,
    }
    if not tool.reads_only:
        annotations["destructiveHint"] = tool.is_destructive
        annotations["idempotentHint"] = tool.name in ("update_records", "delete_records")
    return {"name": tool.name, "description": tool.description,
            "inputSchema": dict(tool.parameters), "annotations": annotations}  # fmt: skip


def _call(env: Any, tool: AiTool, arguments: dict[str, Any]) -> dict[str, Any]:
    """Run a tool as the key's user, within the key's scope; failures are results the agent
    reads (``isError``), not protocol errors."""
    try:
        _check_scope(env, tool, arguments)
        with env.cr.savepoint():
            value = tool.run(env, dict(arguments))
            if not tool.reads_only:
                model = arguments.get("model") or tool.model
                audit(env, {"event": "ai", "model": model if isinstance(model, str) else None,
                            "description": f"MCP: {tool.name}"[:500],
                            "values": {"via": "mcp", "tool": tool.name,
                                       "arguments": arguments}})  # fmt: skip
    except (UserError, HTTPError, ValueError, TypeError, KeyError) as exc:
        message = str(exc) or type(exc).__name__
        return {"content": [{"type": "text", "text": message}], "isError": True}
    except Exception as exc:  # reported to the agent; the details stay in the log
        _logger.exception("MCP tool %s failed", tool.name)
        return {"content": [{"type": "text", "text": f"The tool failed: {type(exc).__name__}"}],
                "isError": True}  # fmt: skip
    if isinstance(value, list) and tool.name == "list_models" and request.api_models is not None:
        value = [row for row in value if row.get("model") in request.api_models]
    result: dict[str, Any] = {"content": [{"type": "text", "text": _as_text(value)}],
                              "isError": False}  # fmt: skip
    if isinstance(value, dict):
        result["structuredContent"] = value
    return result


def _check_scope(env: Any, tool: AiTool, arguments: dict[str, Any]) -> None:
    """The key's scope: read-only keys only read, and keys limited to some models use only
    those (raises :class:`Forbidden`)."""
    write = not tool.reads_only
    if write and request.api_read_only:
        raise Forbidden(_("This API key may only read: {tool} changes data.", tool=tool.name))
    model = arguments.get("model") or tool.model
    if isinstance(model, str) and model:
        check_api_scope(model, write=write)
    elif tool.name == "read_attachment" and request.api_models is not None:
        attachment = env["sys.attachment"].sudo().browse(int(arguments.get("id") or 0)).exists()
        check_api_scope(attachment.res_model or "sys.attachment", write=False)
    elif write:
        check_api_scope("", write=True)  # a change with no model: only unrestricted keys
    if isinstance(model, str) and model and model not in env.registry:
        raise AccessError(_("Unknown model {model!r}.", model=model))
