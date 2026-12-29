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

import ast
import base64
import binascii
import functools
import inspect
import operator
import re
import types
import typing
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

import msgspec

from modora import _
from modora.ai import Tool
from modora.exceptions import AccessError, UserError
from modora.http.responses import RawJSON
from modora.http.rpc import READ_METHODS, call_method
from modora.orm import api, formulas
from modora.orm import custom_fields as cf
from modora.tools import json as fast_json
from modora.tools.images import describe_file, image_info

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
    personal: bool = False
    """Whether it acts on the user's own screen or may answer what only they may see: not
    offered where others read the answer (a chat room)."""

    def __post_init__(self) -> None:
        for name in ("run", "preview"):
            function = getattr(self, name)
            if function is not None:
                object.__setattr__(self, name, _unpacking(function, self.parameters))

    @property
    def reads_only(self) -> bool:
        return (not self.confirm) if self.read_only is None else self.read_only

    @property
    def is_destructive(self) -> bool:
        return self.confirm if self.destructive is None else self.destructive

    def spec(self) -> Tool:
        return Tool(self.name, self.description, self.parameters)


def _unpacking(function: Callable[..., Any], parameters: Mapping[str, Any]) -> Callable[..., Any]:
    def unpacked(env: Any, arguments: dict[str, Any]) -> Any:
        return function(env, unpack(arguments, parameters))

    return unpacked


def unpack(arguments: dict[str, Any], parameters: Mapping[str, Any]) -> dict[str, Any]:
    """The arguments with lists and objects that a model wrote as text (``"['name']"``, or a
    condition of a domain as ``'["state", "=", "draft"]'``) read as what they are."""
    known, result = parameters.get("properties") or {}, dict(arguments)
    for name, value in arguments.items():
        schema = known.get(name) or {}
        kind = {"array": list, "object": dict}.get(str(schema.get("type")))
        if kind is not None and isinstance(value, str):
            read = _literal(value)
            result[name] = value = read if isinstance(read, kind) else value
        if kind is list and "items" not in schema and isinstance(value, list):  # a domain
            result[name] = [term for item in value for term in _conditions(item)]
    return result


def _conditions(item: Any) -> list[Any]:
    read = _literal(f"[{item}]") if isinstance(item, str) and item.startswith("[") else None
    if isinstance(read, list) and all(isinstance(term, list) for term in read):
        return read
    return [item]


def _literal(text: str) -> Any:
    try:
        return fast_json.loads(text)
    except ValueError:
        try:
            return ast.literal_eval(text)  # literals only: nothing is run
        except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
            return None


def call(env: Any, model: str, method: str, ids: list[int] | None = None,
         args: list[Any] | None = None, kwargs: Mapping[str, Any] | None = None,
         context: Mapping[str, Any] | None = None) -> Any:  # fmt: skip
    """Call a public model method as RPC does, with a JSON-friendly result."""
    result = call_method(env, model, method, ids=ids, args=args, kwargs=kwargs, context=context)
    if isinstance(result, RawJSON):
        return fast_json.loads(result.data)
    if hasattr(result, "_ids") and hasattr(result, "env"):
        return list(result.ids)
    return result


# ---------------------------------------------------------------- fields Ora may not see
def _model(env: Any, name: Any) -> Any:
    if not isinstance(name, str) or name not in env.registry:
        raise UserError(_("Unknown model {value!r}.", value=name))
    model = env[name]
    if model._abstract or model._transient:
        raise UserError(_("{value} holds no records.", value=name))
    if not model._access_info("read")[0]:
        raise AccessError(
            _("You are not allowed to read {model} records.", model=model._description)
        )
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
                raise UserError(
                    _("{current} has no field {value!r}.", current=current._name, value=name)
                )
            if hidden(field):
                raise AccessError(
                    _(
                        "{current}.{value} is not available to the assistant.",
                        current=current._name,
                        value=name,
                    )
                )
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
    from modora.addons.ai.actions import listed_models

    without_records = [
        {"model": name, "description": env[name]._description, "only": "list_actions"}
        for name in listed_models(env)
        if not search or search in name.lower() or search in env[name]._description.lower()
    ]
    return found[:300] + without_records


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
        raise UserError(_("Group by at least one field."))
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
        raise UserError(
            _("{model} {record_id} does not exist.", model=model._name, record_id=record_id)
        )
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
        raise UserError(_("The web client has no screen for {model}.", model=model._description))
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
#: Images with fewer pixels than this are placeholders a model made up, not pictures.
MIN_IMAGE_PIXELS = 16 * 16
#: Largest image shown on a proposed change in the panel (bytes).
MAX_PREVIEW_IMAGE = 2 * 1024 * 1024


def _values_of(model: Any, values: Any) -> dict[str, Any]:
    """The values of a create or write, checked, with file contents as base64 text."""
    if not isinstance(values, dict) or not values:
        raise UserError(_("Give the new values by field name."))
    check_paths(model, values)
    result = dict(values)
    for name, value in values.items():
        field = model._fields.get(name)
        if field is not None and field.type == "binary" and value:
            result[name] = base64.b64encode(_file_content(model.env, name, value)).decode()
    return result


def _file_content(env: Any, name: str, value: Any) -> bytes:
    """The content of a file field's new value: base64 text (a data URL too) or
    ``{"attachment_id": id}``, a file the user may read. Tiny images are refused: a model
    cannot draw, and a placeholder pixel would replace a picture with nothing visible."""
    if isinstance(value, dict) and set(value) == {"attachment_id"}:
        attachment_id = int(value["attachment_id"])
        call(env, "sys.attachment", "read", ids=[attachment_id], args=[["name"]])
        content = env["sys.attachment"].browse(attachment_id).content or b""
        if not content:
            raise UserError(
                _("Attachment {attachment_id} has no content.", attachment_id=attachment_id)
            )
    elif isinstance(value, str):
        text = value.split(",", 1)[1] if value.startswith("data:") else value
        try:
            content = base64.b64decode(text, validate=True)
        except (binascii.Error, ValueError):
            raise UserError(_("{value}: not valid base64 content.", value=name)) from None
    else:
        raise UserError(
            _('{value}: give the file as base64 text or {{"attachment_id": id}}.', value=name)
        )
    info = image_info(content)
    if info is not None and info.width * info.height < MIN_IMAGE_PIXELS:
        raise UserError(
            _(
                '{value}: this is a {width}x{height} px placeholder, not a real image. You cannot draw or download pictures: tell the user so, and offer to set it from a file attached to the record or the chat ({{"attachment_id": id}}).',
                value=name,
                width=info.width,
                height=info.height,
            )
        )
    return content


def preview_images(env: Any, arguments: Mapping[str, Any]) -> list[dict[str, str]]:
    """The images a proposed create or write sets, as ``{"label", "src"}`` (data URLs), so
    the user sees the picture they approve rather than its bytes."""
    values = arguments.get("values")
    if not isinstance(values, dict) or str(arguments.get("model") or "") not in env.registry:
        return []
    model = env[str(arguments["model"])]
    images = []
    for name, value in values.items():
        field = model._fields.get(name)
        if field is None or field.type != "binary" or not value or hidden(field):
            continue
        try:
            content = _file_content(env, name, value)
        except (UserError, AccessError, ValueError):
            continue
        info = image_info(content)
        if info is None or len(content) > MAX_PREVIEW_IMAGE:
            continue
        src = f"data:{info.mimetype};base64,{base64.b64encode(content).decode()}"
        images.append({"label": _label(model, name), "src": src})
    return images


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
        raise AccessError(
            _("You are not allowed to create {model} records.", model=model._description)
        )
    lines = [f"{_label(model, name)}: {_shown(value, model, name)}"
             for name, value in sorted(values.items())]  # fmt: skip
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
        raise AccessError(
            _("You are not allowed to change {model} records.", model=model._description)
        )
    names = sorted(values)
    rows = call(env, model._name, "read", ids=ids, args=[["display_name", *names]])
    lines = []
    for row in rows:
        changes = ", ".join(f"{_label(model, name)}: {_shown(row.get(name), model, name)} → "
                            f"{_shown(values[name], model, name)}" for name in names)  # fmt: skip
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
        raise AccessError(
            _("You are not allowed to delete {model} records.", model=model._description)
        )
    names = ", ".join(str(row.get("display_name") or row["id"]) for row in rows)
    return f"Delete {len(rows)} {model._description} record(s): {names}"


def _label(model: Any, name: str) -> str:
    field = model._fields.get(name)
    return field.string if field is not None and field.string else name


def _shown(value: Any, model: Any = None, name: str = "") -> str:
    if isinstance(value, list | tuple) and len(value) == 2 and isinstance(value[1], str):
        return value[1]  # a many2one as (id, name)
    if value is False or value is None or value == b"":
        return "(empty)"
    field = model._fields.get(name) if model is not None else None
    if isinstance(value, bytes | bytearray):
        return describe_file(bytes(value))
    if field is not None and field.type == "binary" and isinstance(value, str):
        try:  # checked by _values_of already
            return describe_file(base64.b64decode(value.split(",", 1)[-1], validate=True))
        except (binascii.Error, ValueError):
            return "(not a file)"
    return str(value)


# ---------------------------------------------------------------- the set
_MODEL = {"type": "string", "description": "The model's technical name, e.g. contact.contact."}
_DOMAIN = {"type": "array", "description": "Conditions such as [[\"state\", \"=\", \"draft\"]]; "
           "dotted paths follow relations."}  # fmt: skip
_FIELDS = {"type": "array", "items": {"type": "string"}}
_IDS = {"type": "array", "items": {"type": "integer"}}
_VALUES = {"type": "object", "description": "Values by field name: the id of the linked record "
           "for many2one, YYYY-MM-DD for dates, YYYY-MM-DD HH:MM:SS (UTC) for datetimes, the "
           'technical value for selections; for one2many and many2many a list of ["create", 0, '
           '{values}], ["update", id, {values}], ["delete", id], ["link", id], ["unlink", id] or '
           '["set", 0, [ids]]; for files and images base64 content, or {"attachment_id": '
           "id} to use a file attached to a record or to the chat. You cannot draw or download "
           "pictures: never make up image data."}  # fmt: skip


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
            personal=True,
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
            _object({"model": _MODEL, "values": _VALUES}, "model", "values"),
            _create_record,
            confirm=True,
            preview=_preview_create,
            destructive=False,
        ),
        AiTool(
            "update_records",
            "Change field values of records. The user approves the change before it is made.",
            _object(
                {"model": _MODEL, "ids": _IDS, "values": _VALUES},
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


# ---------------------------------------------------------------- building without code
#: Action kinds Ora may put in an automation rule (none sends data out of the database).
RULE_ACTION_KEYS = {
    "set_values": ("values",),
    "call_method": ("method",),
    "message": ("body", "message_type"),
    "activity": ("activity_summary", "activity_days"),
    "ai": ("ai_task", "ai_prompt", "ai_sources", "ai_targets", "ai_batch_size"),
}
_FIELD_TYPES = [*cf.KINDS, cf.RELATED]
_TRIGGERS = ["create", "write", "create_or_write", "unlink", "time"]


def _field_values(env: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    model = _model(env, arguments.get("model"))
    if not getattr(type(model), "_custom_fields", False):
        raise UserError(_("{model} records take no custom fields.", model=model._description))
    kind = arguments.get("type")
    if kind not in _FIELD_TYPES:
        raise UserError(_("Field types: {FIELD_TYPES}.", FIELD_TYPES=", ".join(_FIELD_TYPES)))
    options = arguments.get("options") or []
    values: dict[str, Any] = {"model": model._name, "string": str(arguments.get("label") or ""),
                              "field_type": kind, "help": arguments.get("help") or False}  # fmt: skip
    if kind == "selection":
        values["selection"] = "\n".join(str(o) for o in options) if isinstance(
            options, list) else str(options)  # fmt: skip
    if kind in cf.RELATIONS:
        values["relation"] = arguments.get("linked_model")
    if kind == "one2many":
        values["inverse_name"] = arguments.get("linked_by")
    if kind == cf.RELATED:
        values["related"] = arguments.get("path")
    computed = bool(arguments.get("formula") or kind == cf.RELATED)
    for name in ("formula", "live") if computed else ("required", "readonly", "unique"):
        if arguments.get(name):
            values[name] = arguments[name]
    if not computed and arguments.get("default") not in (None, ""):
        values["default_value"] = str(arguments["default"])
    return values


def _check_field(env: Any, values: dict[str, Any]) -> None:
    """Tell what is wrong with a formula or a path before anybody is asked to confirm it."""
    source = values.get("formula") or values.get("related")
    if not source:
        return
    helped = call(env, "sys.custom_field", "formula_help",
                  args=[values["model"], source, None, {**values, "name": None}])  # fmt: skip
    if helped["problem"]:
        raise UserError(helped["problem"])


def _create_field(env: Any, arguments: dict[str, Any]) -> Any:
    [field_id] = call(env, "sys.custom_field", "create", args=[[_field_values(env, arguments)]])
    [row] = call(env, "sys.custom_field", "read", ids=[field_id], args=[["name", "model"]])
    return {"created": "custom field", "model": row["model"], "field": row["name"]}


def _preview_field(env: Any, arguments: dict[str, Any]) -> str:
    values = _field_values(env, arguments)
    if not env["sys.custom_field"]._access_info("create")[0]:
        raise AccessError(_("Only administrators add custom fields."))
    _check_field(env, values)
    detail = values["field_type"]
    if values.get("selection"):
        detail += ": " + values["selection"].replace("\n", ", ")
    if values.get("relation"):
        detail += f" to {values['relation']}"
    if source := values.get("formula") or values.get("related"):
        detail += f", computed: {source}"
    rules = [name for name in ("required", "readonly", "unique") if values.get(name)]
    if rules:
        detail += ", " + ", ".join(rules)
    return (f"Add the custom field \"{values['string']}\" ({detail}) to "
            f"{env[values['model']]._description} records.")  # fmt: skip


def _rule_values(env: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    from modora.data import Command

    model = _model(env, arguments.get("model"))
    trigger = arguments.get("trigger") or "create"
    if trigger not in _TRIGGERS:
        raise UserError(_("Triggers: {TRIGGERS}.", TRIGGERS=", ".join(_TRIGGERS)))
    actions = []
    for index, action in enumerate(arguments.get("actions") or []):
        kind = action.get("kind") if isinstance(action, dict) else None
        if kind not in RULE_ACTION_KEYS:
            raise UserError(
                _("Action kinds: {RULE_ACTION_KEYS}.", RULE_ACTION_KEYS=", ".join(RULE_ACTION_KEYS))
            )
        values = {"kind": kind, "sequence": index + 1}
        values.update({k: action[k] for k in RULE_ACTION_KEYS[kind] if k in action})
        actions.append(values)
    if not actions:
        raise UserError(_("A rule needs at least one action."))
    changed = arguments.get("changed_fields") or []
    condition = arguments.get("condition") or []
    check_paths(model, [*domain_paths(condition)])
    values = {"name": str(arguments.get("name") or "Rule by Ora"), "model": model._name,
              "trigger": trigger, "domain": condition or False,
              "write_fields": ",".join(changed) if isinstance(changed, list) else str(changed),
              "action_ids": [Command.create(a) for a in actions]}  # fmt: skip
    if trigger == "time":
        values.update({k: arguments[k] for k in ("date_field", "offset", "offset_unit")
                       if k in arguments})  # fmt: skip
    return values


def _create_rule(env: Any, arguments: dict[str, Any]) -> Any:
    [rule_id] = call(env, "sys.automation_rule", "create", args=[[_rule_values(env, arguments)]])
    return {"created": "automation rule", "id": rule_id}


def _preview_rule(env: Any, arguments: dict[str, Any]) -> str:
    values = _rule_values(env, arguments)
    if not env["sys.automation_rule"]._access_info("create")[0]:
        raise AccessError(_("Only administrators make automation rules."))
    when = {"create": "a record is created", "write": "a record changes",
            "create_or_write": "a record is created or changes", "unlink": "a record is deleted",
            "time": "a date is reached"}[values["trigger"]]  # fmt: skip
    if values["write_fields"]:
        when += f" ({values['write_fields']})"
    lines = [f"Create the automation rule \"{values['name']}\" on "
             f"{env[values['model']]._description} records: when {when}"
             + (f", if {fast_json.dumps(values['domain']).decode()}" if values["domain"] else "")
             + ":"]  # fmt: skip
    for command in values["action_ids"]:
        action = dict(command[2])
        settings = {k: v for k, v in action.items() if k not in ("kind", "sequence")}
        lines.append(f"- {action['kind']}: {fast_json.dumps(settings, default=str).decode()}")
    return "\n".join(lines)


def _search_values(env: Any, arguments: dict[str, Any]) -> dict[str, Any]:
    model = _model(env, arguments.get("model"))
    domain = arguments.get("domain") or []
    group_by = list(arguments.get("group_by") or [])
    check_paths(model, [*domain_paths(domain), *group_by])
    return {"name": str(arguments.get("name") or "Search by Ora"), "model": model._name,
            "domain": domain, "group_by": group_by or False,
            "user_id": False if arguments.get("shared") else env.uid}  # fmt: skip


def _create_search(env: Any, arguments: dict[str, Any]) -> Any:
    [search_id] = call(env, "sys.saved_search", "create", args=[[_search_values(env, arguments)]])
    return {"created": "saved search", "id": search_id}


def _preview_search(env: Any, arguments: dict[str, Any]) -> str:
    values = _search_values(env, arguments)
    if not values["user_id"] and not env.user.has_group("base.group_admin"):
        raise AccessError(_("Only administrators share saved searches."))
    who = "shared with everyone" if not values["user_id"] else "for you"
    grouped = f", grouped by {', '.join(values['group_by'])}" if values["group_by"] else ""
    return (
        f'Save the search "{values["name"]}" of {env[values["model"]]._description} '
        f"records ({who}): {fast_json.dumps(values['domain']).decode()}{grouped}"
    )


def search_tools() -> list[AiTool]:
    """Saving searches: every user for themselves, administrators for everyone."""
    return [
        AiTool(
            "save_search",
            "Save a search (a domain, optionally grouped) as a favourite of "
            "the user; shared: for every user (administrators only).",
            _object(
                {
                    "model": _MODEL,
                    "name": {"type": "string"},
                    "domain": _DOMAIN,
                    "group_by": _FIELDS,
                    "shared": {"type": "boolean"},
                },
                "model",
                "name",
                "domain",
            ),
            _create_search,
            confirm=True,
            preview=_preview_search,
            destructive=False,
        ),
    ]


def builder_tools() -> list[AiTool]:
    """Building without code, for administrators: data, never code; each change confirmed
    by the administrator and audited."""
    action = {"type": "object", "properties": {
        "kind": {"type": "string", "enum": list(RULE_ACTION_KEYS)},
        "values": {"type": "object", "description": "set_values: field values to write"},
        "method": {"type": "string", "description": "call_method: a method marked automatable"},
        "body": {"type": "string"}, "message_type": {"type": "string", "enum": ["note", "comment"]},
        "activity_summary": {"type": "string"}, "activity_days": {"type": "integer"},
        "ai_task": {"type": "string", "enum": ["classify", "extract", "summarise"]},
        "ai_prompt": {"type": "string"}, "ai_sources": {"type": "string"},
        "ai_targets": {"type": "string"},
    }, "required": ["kind"]}  # fmt: skip
    return [
        AiTool(
            "create_custom_field",
            "Add a custom field to a model that takes custom fields "
            "(administrators). Types: char (short text), text (long), html, integer, number, "
            "monetary (an amount), boolean, date, datetime, selection (give options as "
            "'value: Label'), email, phone, url, binary (a file), image, many2one and many2many "
            "(give linked_model), one2many (the records of linked_model whose field linked_by "
            "links here), related (shows a field of a linked record: give path). A field with a "
            "formula is computed. Returns the field's technical name.",
            _object(
                {
                    "model": _MODEL,
                    "label": {"type": "string"},
                    "type": {"type": "string", "enum": _FIELD_TYPES},
                    "options": {"type": "array", "items": {"type": "string"}},
                    "linked_model": {"type": "string"},
                    "linked_by": {"type": "string"},
                    "path": {"type": "string", "description": "e.g. customer_id.email"},
                    "formula": {
                        "type": "string",
                        "description": "Over the fields of the record, its links and its lines, "
                        "e.g. sum(line_ids.quantity) * 2, sum(l.price for l in line_ids if "
                        "l.quantity > 1), 'big' if amount_total > 1000 else 'small', "
                        "join(line_ids.product, ', '). Functions: " + ", ".join(formulas.FUNCTIONS),
                    },
                    "live": {
                        "type": "boolean",
                        "description": "compute when read: the formula may use today, but no "
                        "filters or groups",
                    },
                    "required": {"type": "boolean"},
                    "readonly": {"type": "boolean"},
                    "unique": {"type": "boolean"},
                    "default": {
                        "type": "string",
                        "description": "a value, or a formula: now(), today + 30",
                    },
                    "help": {"type": "string"},
                },
                "model",
                "label",
                "type",
            ),
            _create_field,
            confirm=True,
            preview=_preview_field,
            destructive=False,
        ),
        AiTool(
            "create_automation_rule",
            "Make an automation rule (administrators): when "
            "records are created, changed (changed_fields), deleted or a date is reached "
            "(date_field, offset, offset_unit), and they match the condition, run the "
            "actions in order: set_values, call_method, message, activity, or ai (Ora "
            "classifies, fills fields or summarises).",
            _object(
                {
                    "model": _MODEL,
                    "name": {"type": "string"},
                    "trigger": {"type": "string", "enum": _TRIGGERS},
                    "changed_fields": _FIELDS,
                    "condition": _DOMAIN,
                    "date_field": {"type": "string"},
                    "offset": {"type": "integer"},
                    "offset_unit": {"type": "string", "enum": ["minutes", "hours", "days"]},
                    "actions": {"type": "array", "items": action},
                },
                "model",
                "name",
                "trigger",
                "actions",
            ),
            _create_rule,
            confirm=True,
            preview=_preview_rule,
            destructive=False,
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
                if options is not None and not options.get("listed"):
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
    schema = tool_schema(type(model), model._name, method_name)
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
        return ids, tool_arguments(type(model), model_name, method_name, values)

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


def tool_schema(cls: type, model: str, method: str) -> dict[str, Any]:
    """The JSON Schema of a method's arguments, from its type hints."""
    return _object_schema(_arguments_struct(model, method, getattr(cls, method)))


def tool_arguments(cls: type, model: str, method: str, values: Mapping[str, Any]) -> dict[str, Any]:
    """The keyword arguments of a method, checked and converted by its type hints."""
    struct = _arguments_struct(model, method, getattr(cls, method))
    unknown = sorted(set(values) - set(struct.__struct_fields__))
    if unknown:
        known = ", ".join(struct.__struct_fields__) or "none"
        raise UserError(
            _(
                "Unknown arguments: {unknown}. Arguments: {known}.",
                unknown=", ".join(unknown),
                known=known,
            )
        )
    try:
        converted = msgspec.convert(dict(values), struct)
    except msgspec.ValidationError as exc:
        raise UserError(_("Invalid arguments: {exc}", exc=exc)) from None
    return {f: getattr(converted, f) for f in struct.__struct_fields__}


def _json_type(annotation: Any) -> Any:
    """``annotation`` as JSON can send it: where a text or a date will do, the text."""
    options = typing.get_args(annotation)
    if isinstance(annotation, types.UnionType) and str in options:
        kept = [o for o in options if o not in (date, datetime)]
        return functools.reduce(operator.or_, kept)
    return annotation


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
        annotation = _json_type(hints.get(name, Any))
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
