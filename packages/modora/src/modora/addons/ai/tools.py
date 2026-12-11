# SPDX-License-Identifier: Apache-2.0
"""Ora's tools: what the model may ask the server to do.

Every tool runs as the signed-in user through the same entry point as RPC
(:func:`modora.http.rpc.call_method`): public methods only, the user's access rules, the
companies the user may use. Fields that are ``private`` or marked ``ai=False`` are never read,
searched, grouped, described or written by a tool, so their values never reach a provider.
Tools that change data or send something out have ``confirm`` set: the agent turns their calls
into pending actions (``ai.action``) that run only once the user approves them.

Addons add tools by extending ``ai.toolbox``, or mark public methods with
:func:`modora.orm.api.tool`::

    class Toolbox(models.AbstractModel):
        _inherit = "ai.toolbox"

        @api.private
        def _tools(self):
            return [*super()._tools(), AiTool("find_order", "…", {...}, run=find_order)]
"""

from __future__ import annotations

import inspect
import re
import typing
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any

import msgspec

from modora.ai import Tool
from modora.exceptions import AccessError, UserError
from modora.http.responses import RawJSON
from modora.http.rpc import call_method
from modora.http.server import READ_METHODS
from modora.orm import api
from modora.tools import json as fast_json

#: Most records a search tool returns.
MAX_RECORDS = 100
#: Most fields ``read_record`` returns when none are named.
DEFAULT_FIELDS = 40
_UNREADABLE_TYPES = frozenset({"binary"})
_TOOL_NAME = re.compile(r"[^A-Za-z0-9_]")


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
    model: str | None = None
    """The model the tool changes when it is not given in the arguments (``model``)."""
    read_only: bool | None = None
    """Whether the tool only reads (default: tools without ``confirm``); read-only API keys
    get these only (``/mcp``)."""
    destructive: bool | None = None
    """Whether a change may overwrite or delete data (default: ``confirm``), as opposed to
    only adding records."""

    @property
    def reads_only(self) -> bool:
        return (not self.confirm) if self.read_only is None else self.read_only

    @property
    def is_destructive(self) -> bool:
        return self.confirm if self.destructive is None else self.destructive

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


# ---------------------------------------------------------------- fields Ora may not see
def _model(env: Any, name: Any) -> Any:
    if not isinstance(name, str) or name not in env.registry:
        raise UserError(f"Unknown model {name!r}.")
    model = env[name]
    if model._abstract or model._transient:
        raise UserError(f"{name} holds no records.")
    if not model._access_info("read")[0]:
        raise AccessError(f"You are not allowed to read {model._description} records.")
    return model


def hidden(field: Any) -> bool:
    """Whether the assistant may not see the field."""
    return bool(field.private or not getattr(field, "ai", True))


def check_paths(model: Any, paths: Iterable[str]) -> None:
    """Refuse field paths (``customer_id.name``) through fields the assistant may not see."""
    for path in paths:
        current = model
        for part in str(path).split("."):
            name = part.partition(":")[0]  # group-by granularity, aggregate function
            field = current._fields.get(name)
            if field is None:
                if name in ("id", "__count", "display_name"):
                    break
                raise UserError(f"{current._name} has no field {name!r}.")
            if hidden(field):
                raise AccessError(f"{current._name}.{name} is not available to the assistant.")
            if not field.relational:
                break
            current = model.env[field.comodel_name]


def domain_paths(domain: Any) -> Iterator[str]:
    """The field paths a domain tests (``any`` sub-domains included)."""
    if not isinstance(domain, list | tuple):
        return
    for term in domain:
        if isinstance(term, list | tuple) and len(term) == 3 and isinstance(term[0], str):
            yield term[0]
            if str(term[1]).lower() in ("any", "not any"):
                yield from domain_paths(term[2])


def _spec(model: Any, names: Iterable[str]) -> dict[str, Any]:
    spec: dict[str, Any] = {}
    for name in names:
        field = model._fields.get(name)
        if field is not None and field.relational:
            sub: dict[str, Any] = {"fields": {"display_name": {}}}
            if field.type != "many2one":
                sub["limit"] = 20
            spec[name] = sub
        else:
            spec[name] = {}
    return spec


def _default_fields(model: Any) -> list[str]:
    readable = set(model._readable_fields())
    names = [name for name, field in model._fields.items()
             if name in readable and not hidden(field) and field.type not in _UNREADABLE_TYPES
             and name not in ("create_uid", "write_uid", "create_date", "write_date")]  # fmt: skip
    return names[:DEFAULT_FIELDS]


# ---------------------------------------------------------------- reading
def _list_models(env: Any, arguments: dict[str, Any]) -> Any:
    search = str(arguments.get("search") or "").lower()
    found = []
    for name in sorted(env.registry.models):
        model = env[name]
        if model._abstract or model._transient or not model._access_info("read")[0]:
            continue
        if search and search not in name.lower() and search not in model._description.lower():
            continue
        found.append({"model": name, "description": model._description})
    return found[:300]


def _describe_model(env: Any, arguments: dict[str, Any]) -> Any:
    model = _model(env, arguments.get("model"))
    attributes = ["type", "string", "help", "required", "readonly", "selection", "relation"]
    described = call(env, model._name, "fields_get", kwargs={"attributes": attributes})
    fields_ = {
        name: {k: v for k, v in values.items() if v not in (None, False, "")}
        for name, values in described.items()
        if not hidden(model._fields[name])
    }
    paths = env["sys.action"]._record_paths(model._name, [0])
    return {"model": model._name, "description": model._description, "fields": fields_,
            "opens_in_client": bool(paths)}  # fmt: skip


def _search_records(env: Any, arguments: dict[str, Any]) -> Any:
    model = _model(env, arguments.get("model"))
    domain = arguments.get("domain") or []
    names = list(arguments.get("fields") or ["display_name"])
    order = arguments.get("order") or None
    check_paths(model, [*names, *domain_paths(domain), *_order_paths(order)])
    limit = min(int(arguments.get("limit") or 20), MAX_RECORDS)
    return call(env, model._name, "search_read_spec", kwargs={
        "spec": _spec(model, names), "domain": domain, "limit": limit,
        "offset": int(arguments.get("offset") or 0), "order": order,
    })  # fmt: skip


def _order_paths(order: Any) -> list[str]:
    if not isinstance(order, str):
        return []
    return [part.split()[0] for part in order.split(",") if part.strip()]


def _group_records(env: Any, arguments: dict[str, Any]) -> Any:
    model = _model(env, arguments.get("model"))
    domain = arguments.get("domain") or []
    groupby = list(arguments.get("groupby") or [])
    aggregates = list(arguments.get("aggregates") or ["__count"])
    if not groupby:
        raise UserError("Group by at least one field.")
    check_paths(model, [*groupby, *aggregates, *domain_paths(domain)])
    result = call(env, model._name, "read_group_spec", kwargs={
        "domain": domain, "groupby": groupby, "aggregates": aggregates,
        "limit": min(int(arguments.get("limit") or 50), MAX_RECORDS),
    })  # fmt: skip
    for group in result.get("groups", []):
        group.pop("__domain", None)
    return result


def _find_records(env: Any, arguments: dict[str, Any]) -> Any:
    model = _model(env, arguments.get("model"))
    if model._rec_name:
        check_paths(model, [model._rec_name])
    found = call(env, model._name, "name_search", kwargs={
        "name": str(arguments.get("name") or ""),
        "limit": min(int(arguments.get("limit") or 10), MAX_RECORDS),
    })  # fmt: skip
    return [{"id": id_, "display_name": name} for id_, name in found]


def _read_record(env: Any, arguments: dict[str, Any]) -> Any:
    model = _model(env, arguments.get("model"))
    record_id = int(arguments["id"])
    names = list(arguments.get("fields") or _default_fields(model))
    check_paths(model, names)
    rows = call(env, model._name, "read_spec", ids=[record_id], args=[_spec(model, names)])
    if not rows:
        raise UserError(f"{model._name} {record_id} does not exist.")
    row = rows[0]
    url = env["sys.action"]._record_paths(model._name, [record_id]).get(record_id)
    if url:
        row["__url"] = url
    return row


def _open_record(env: Any, arguments: dict[str, Any]) -> Any:
    model = _model(env, arguments.get("model"))
    record_id = int(arguments.get("id") or 0)
    if record_id:
        call(env, model._name, "read", ids=[record_id], args=[["display_name"]])  # may read it
    paths = env["sys.action"]._record_paths(model._name, [record_id])
    if not paths:
        raise UserError(f"The web client has no screen for {model._description}.")
    url = paths[record_id]
    return {"open": url if record_id else url.rsplit("/", 1)[0]}


def _list_attachments(env: Any, arguments: dict[str, Any]) -> Any:
    model = _model(env, arguments.get("model"))
    record_id = int(arguments["id"])
    call(env, model._name, "read", ids=[record_id], args=[["display_name"]])
    return call(env, "sys.attachment", "search_read", kwargs={
        "domain": [("res_model", "=", model._name), ("res_id", "=", record_id)],
        "fields": ["name", "mimetype", "size"], "limit": 50,
    })  # fmt: skip


def _read_attachment(env: Any, arguments: dict[str, Any]) -> Any:
    attachment_id = int(arguments["id"])
    # reading it as the user checks the access (it follows the attached record)
    [row] = call(env, "sys.attachment", "read", ids=[attachment_id],
                 args=[["name", "mimetype", "size"]])  # fmt: skip
    attachment = env["sys.attachment"].browse(attachment_id)
    [part] = env["ai.document"]._parts(attachment)
    text = getattr(part, "text", None)
    if not text:
        return {"name": row["name"], "mimetype": row["mimetype"],
                "text": None, "note": "No text could be read from this file."}  # fmt: skip
    return {"name": row["name"], "mimetype": row["mimetype"], "text": text}


# ---------------------------------------------------------------- changing (confirmed)
def _values_of(model: Any, values: Any) -> dict[str, Any]:
    if not isinstance(values, dict) or not values:
        raise UserError("Give the new values by field name.")
    check_paths(model, values)
    return values


def _create_record(env: Any, arguments: dict[str, Any]) -> Any:
    model = _model(env, arguments.get("model"))
    [record_id] = call(
        env, model._name, "create", args=[[_values_of(model, arguments.get("values"))]]
    )
    url = env["sys.action"]._record_paths(model._name, [record_id]).get(record_id)
    return {"created": record_id, **({"url": url} if url else {})}


def _preview_create(env: Any, arguments: dict[str, Any]) -> str:
    model = _model(env, arguments.get("model"))
    values = _values_of(model, arguments.get("values"))
    if not model._access_info("create")[0]:
        raise AccessError(f"You are not allowed to create {model._description} records.")
    lines = [f"{_label(model, name)}: {_shown(value)}" for name, value in sorted(values.items())]
    return f"Create a {model._description} record:\n" + "\n".join(lines)


def _update_records(env: Any, arguments: dict[str, Any]) -> Any:
    model = _model(env, arguments.get("model"))
    ids = [int(i) for i in arguments["ids"]]
    call(env, model._name, "write", ids=ids, args=[_values_of(model, arguments.get("values"))])
    return {"updated": ids}


def _preview_update(env: Any, arguments: dict[str, Any]) -> str:
    model = _model(env, arguments.get("model"))
    ids = [int(i) for i in arguments["ids"]]
    values = _values_of(model, arguments.get("values"))
    if not model._access_info("write")[0]:
        raise AccessError(f"You are not allowed to change {model._description} records.")
    names = sorted(values)
    rows = call(env, model._name, "read", ids=ids, args=[["display_name", *names]])
    lines = []
    for row in rows:
        changes = ", ".join(f"{_label(model, name)}: {_shown(row.get(name))} → "
                            f"{_shown(values[name])}" for name in names)  # fmt: skip
        lines.append(f"{row.get('display_name') or row['id']}: {changes}")
    return f"Change {len(rows)} {model._description} record(s):\n" + "\n".join(lines)


def _delete_records(env: Any, arguments: dict[str, Any]) -> Any:
    model = _model(env, arguments.get("model"))
    ids = [int(i) for i in arguments["ids"]]
    call(env, model._name, "unlink", ids=ids)
    return {"deleted": ids}


def _preview_delete(env: Any, arguments: dict[str, Any]) -> str:
    model = _model(env, arguments.get("model"))
    ids = [int(i) for i in arguments["ids"]]
    rows = call(env, model._name, "read", ids=ids, args=[["display_name"]])
    if not model._access_info("unlink")[0]:
        raise AccessError(f"You are not allowed to delete {model._description} records.")
    names = ", ".join(str(row.get("display_name") or row["id"]) for row in rows)
    return f"Delete {len(rows)} {model._description} record(s): {names}"


def _label(model: Any, name: str) -> str:
    field = model._fields.get(name)
    return field.string if field is not None and field.string else name


def _shown(value: Any) -> str:
    if isinstance(value, list | tuple) and len(value) == 2 and isinstance(value[1], str):
        return value[1]  # a many2one as (id, name)
    if value is False or value is None:
        return "(empty)"
    return str(value)


# ---------------------------------------------------------------- the set
_MODEL = {"type": "string", "description": "The model's technical name, e.g. contact.contact."}
_DOMAIN = {"type": "array", "description": "Conditions such as [[\"state\", \"=\", \"draft\"]]; "
           "dotted paths follow relations."}  # fmt: skip
_FIELDS = {"type": "array", "items": {"type": "string"}}
_IDS = {"type": "array", "items": {"type": "integer"}}


def _object(properties: dict[str, Any], *required: str) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": list(required)}


def base_tools() -> list[AiTool]:
    """The tools every database offers (``ai.toolbox._tools``)."""
    return [
        AiTool(
            "list_models",
            "List the kinds of records (models) you may read; optionally filter by a word.",
            _object({"search": {"type": "string"}}),
            _list_models,
        ),
        AiTool(
            "describe_model",
            "Describe a model's fields: type, label, help, choices and "
            "related model. Read it before searching a model you do not know.",
            _object({"model": _MODEL}, "model"),
            _describe_model,
        ),
        AiTool(
            "search_records",
            "Search records and read some of their fields (a page of at "
            f"most {MAX_RECORDS}); returns the total count too.",
            _object(
                {
                    "model": _MODEL,
                    "domain": _DOMAIN,
                    "fields": _FIELDS,
                    "limit": {"type": "integer", "minimum": 1, "maximum": MAX_RECORDS},
                    "offset": {"type": "integer", "minimum": 0},
                    "order": {"type": "string", "description": 'e.g. "date desc"'},
                },
                "model",
            ),
            _search_records,
        ),
        AiTool(
            "group_records",
            "Count and total records by groups, e.g. groupby "
            '["state"] or ["date:month"], aggregates ["amount_total:sum"].',
            _object(
                {
                    "model": _MODEL,
                    "domain": _DOMAIN,
                    "groupby": _FIELDS,
                    "aggregates": _FIELDS,
                    "limit": {"type": "integer"},
                },
                "model",
                "groupby",
            ),
            _group_records,
        ),
        AiTool(
            "find_records",
            "Find records by name (returns ids and names).",
            _object(
                {"model": _MODEL, "name": {"type": "string"}, "limit": {"type": "integer"}},
                "model",
                "name",
            ),
            _find_records,
        ),
        AiTool(
            "read_record",
            "Read one record (named fields, or its main fields); includes "
            "its address in the web client when it has one.",
            _object({"model": _MODEL, "id": {"type": "integer"}, "fields": _FIELDS}, "model", "id"),
            _read_record,
        ),
        AiTool(
            "open_record",
            "Open a record (or the list of a model, without id) in the user's web client.",
            _object({"model": _MODEL, "id": {"type": "integer"}}, "model"),
            _open_record,
        ),
        AiTool(
            "list_attachments",
            "List the files attached to a record.",
            _object({"model": _MODEL, "id": {"type": "integer"}}, "model", "id"),
            _list_attachments,
        ),
        AiTool(
            "read_attachment",
            "Read the text of an attached file (PDF, spreadsheet, text).",
            _object({"id": {"type": "integer"}}, "id"),
            _read_attachment,
        ),
        AiTool(
            "create_record",
            "Create a record. The user approves it before it is made.",
            _object({"model": _MODEL, "values": {"type": "object"}}, "model", "values"),
            _create_record,
            confirm=True,
            preview=_preview_create,
            destructive=False,
        ),
        AiTool(
            "update_records",
            "Change field values of records. The user approves the change before it is made.",
            _object(
                {"model": _MODEL, "ids": _IDS, "values": {"type": "object"}},
                "model",
                "ids",
                "values",
            ),
            _update_records,
            confirm=True,
            preview=_preview_update,
        ),
        AiTool(
            "delete_records",
            "Delete records. The user approves it before they are deleted.",
            _object({"model": _MODEL, "ids": _IDS}, "model", "ids"),
            _delete_records,
            confirm=True,
            preview=_preview_delete,
        ),
    ]


# ---------------------------------------------------------------- methods marked @api.tool
def method_tools(env: Any) -> list[AiTool]:
    """Tools for the public methods marked :func:`modora.orm.api.tool` on models the user may
    read (found once per registry)."""
    registry = env.registry
    found = registry.cache.get("ai.method_tools")
    if found is None:
        found = []
        for model_name, cls in sorted(registry.models.items()):
            if cls._abstract or cls._transient:
                continue
            for method_name in sorted(dir(cls)):
                if method_name.startswith("_"):
                    continue
                options = api.tool_options(cls, method_name)
                if options is not None:
                    found.append((model_name, method_name, options))
        registry.cache["ai.method_tools"] = found
    tools = []
    for model_name, method_name, options in found:
        model = env[model_name]
        if not model._access_info("read")[0]:
            continue
        tools.append(_method_tool(model, method_name, options))
    return tools


def _method_tool(model: Any, method_name: str, options: dict[str, Any]) -> AiTool:
    function = getattr(type(model), method_name)
    on_model = getattr(function, "_api_model", False)
    struct = _arguments_struct(model._name, method_name, function)
    schema = _object_schema(struct)
    if not on_model:
        schema["properties"] = {"ids": {**_IDS, "description": "The records to run it on."},
                                **schema["properties"]}  # fmt: skip
        schema["required"] = ["ids", *schema.get("required", [])]
    doc = inspect.getdoc(function) or method_name.replace("_", " ")
    name = _TOOL_NAME.sub("_", f"{model._name}.{method_name}")[:64]
    model_name = model._name

    def arguments_of(arguments: dict[str, Any]) -> tuple[list[int] | None, dict[str, Any]]:
        values = dict(arguments)
        ids = [int(i) for i in values.pop("ids", [])] if not on_model else None
        try:
            converted = msgspec.convert(values, struct)
        except msgspec.ValidationError as exc:
            raise UserError(f"Invalid arguments: {exc}") from None
        return ids, {f: getattr(converted, f) for f in struct.__struct_fields__}

    def run(env: Any, arguments: dict[str, Any]) -> Any:
        ids, kwargs = arguments_of(arguments)
        return call(env, model_name, method_name, ids=ids, kwargs=kwargs)

    def preview(env: Any, arguments: dict[str, Any]) -> str:
        ids, kwargs = arguments_of(arguments)
        target = env[model_name]
        if ids:
            names = [r["display_name"] for r in call(env, model_name, "read", ids=ids,
                                                     args=[["display_name"]])]  # fmt: skip
            on = f" on {', '.join(str(n) for n in names)}"
        else:
            on = ""
        shown = ", ".join(f"{k}={_shown(v)}" for k, v in kwargs.items())
        first = doc.splitlines()[0]
        return f"{target._description}: {first}{on}" + (f" ({shown})" if shown else "")

    read_only = not options.get("confirm") and (
        getattr(function, "_api_readonly", False) or method_name in READ_METHODS)  # fmt: skip
    return AiTool(name, doc, schema, run, confirm=bool(options.get("confirm")),
                  preview=preview if options.get("confirm") else None,
                  model=model_name, read_only=read_only)  # fmt: skip


def _arguments_struct(model: str, method: str, function: Any) -> type[msgspec.Struct]:
    signature = inspect.signature(function)
    try:
        hints = typing.get_type_hints(function)
    except Exception:
        hints = {}
    fields_: list[Any] = []
    for name, parameter in list(signature.parameters.items())[1:]:
        if parameter.kind in (parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD):
            continue
        annotation = hints.get(name, Any)
        if parameter.default is parameter.empty:
            fields_.append((name, annotation))
        else:
            fields_.append((name, annotation, parameter.default))
    return msgspec.defstruct(_TOOL_NAME.sub("_", f"{model}_{method}"), fields_, kw_only=True)


def _object_schema(struct: type[msgspec.Struct]) -> dict[str, Any]:
    schema = msgspec.json.schema(struct)
    definitions = dict(schema.get("$defs", {}))
    main = definitions.pop(struct.__name__, schema)
    result = {"type": "object", "properties": dict(main.get("properties", {})),
              "required": list(main.get("required", []))}  # fmt: skip
    if definitions:
        result["$defs"] = definitions
    return result
