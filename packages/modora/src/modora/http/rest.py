# SPDX-License-Identifier: Apache-2.0
"""REST access to models under ``/api/v1`` and its OpenAPI document.

=================================  ==============================================================
``GET /api/v1/<model>``            search: ``domain`` (JSON list), ``fields`` (comma-separated),
                                   ``limit`` (default 80, at most 1000), ``offset``, ``order``;
                                   returns ``{"records", "count", "limit", "offset"}``
``POST /api/v1/<model>``           create from a JSON object (or a list of objects): 201
``GET /api/v1/<model>/<id>``       read one record (``fields``)
``PATCH /api/v1/<model>/<id>``     write the JSON object's values
``DELETE /api/v1/<model>/<id>``    delete: 204
``GET /api/v1/openapi.json``       OpenAPI 3.1 document of every model
=================================  ==============================================================

Values use the ``read()`` format (Many2one: id, x2many: list of ids); writes accept the same
values as ``create``/``write``, x2many commands included. Access rules apply as for any call.
The OpenAPI document is built from the registry's fields (the data ``sys.model.field`` holds)
once per registry, so it follows module installs.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import Any

from modora import __version__
from modora.http.errors import BadRequest, NotFound, PreconditionFailed
from modora.http.responses import RawJSON, dumps
from modora.orm.models import MAGIC_FIELDS
from modora.tools.i18n import _

__all__ = [
    "DEFAULT_LIMIT",
    "MAX_LIMIT",
    "create_records",
    "delete_record",
    "etag",
    "list_records",
    "openapi_document",
    "read_record",
    "update_record",
]

DEFAULT_LIMIT = 80
MAX_LIMIT = 1000
PREFIX = "/api/v1"


def _model(env: Any, model: str) -> Any:
    if model not in env.registry or env.registry[model]._abstract:
        raise NotFound(f"Unknown model {model!r}")
    return env[model]


def _int(params: Mapping[str, str], name: str, default: int, maximum: int | None = None) -> int:
    raw = params.get(name)
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except ValueError:
        raise BadRequest(_("{value} must be an integer", value=name)) from None
    if value < 0 or (maximum is not None and value > maximum):
        raise BadRequest(_("{value} must be between 0 and {maximum}", value=name, maximum=maximum))
    return value


def _fields(model: Any, params: Mapping[str, str]) -> list[str] | None:
    raw = params.get("fields")
    if not raw:
        return None
    names = [name.strip() for name in raw.split(",") if name.strip()]
    unknown = [name for name in names if name not in model._fields]
    if unknown:
        raise BadRequest(
            _(
                "unknown field(s) of {model}: {unknown}",
                model=model._name,
                unknown=", ".join(unknown),
            )
        )
    return names


def _domain(params: Mapping[str, str]) -> list[Any]:
    from modora.tools import json as fast_json

    raw = params.get("domain")
    if not raw:
        return []
    try:
        domain = fast_json.loads(raw)
    except (fast_json.JSONDecodeError, UnicodeDecodeError):
        raise BadRequest(_("domain must be a JSON list")) from None
    if not isinstance(domain, list):
        raise BadRequest(_("domain must be a JSON list"))
    return domain


def list_records(env: Any, model: str, params: Mapping[str, str]) -> Any:
    records = _model(env, model)
    fields = _fields(records, params)
    limit = _int(params, "limit", DEFAULT_LIMIT, MAX_LIMIT)
    offset = _int(params, "offset", 0)
    domain = _domain(params)
    order = params.get("order") or None
    try:
        from modora.orm.json_read import search_read_json

        fast = search_read_json(records, domain, fields, offset, limit, order)
        if fast is not None:
            rows: Any = RawJSON(fast.data)
            length = fast.length
        else:
            rows = records.search_read(domain, fields, offset=offset, limit=limit, order=order)
            length = len(rows)
        if length == limit or (offset and not length):
            count = records.search_count(domain)
        else:
            count = offset + length
    except ValueError as exc:
        raise BadRequest(str(exc)) from exc
    head = dumps({"count": count, "limit": limit, "offset": offset})
    body = dumps(rows)
    return RawJSON(b'{"records":' + body + b"," + head[1:])


def etag(env: Any, model: str, record_id: int) -> dict[str, str]:
    """The ``ETag`` header of a record: another one after each write. It says nothing of the
    fields computed from other records, so it is for ``If-Match`` and not for caching."""
    version = env[model].browse(record_id)._versions().get(record_id)
    return {"ETag": _tag(version)} if version else {}


def _tag(version: str) -> str:
    return f'"{hashlib.sha256(version.encode()).hexdigest()[:20]}"'


def _check_match(record: Any, if_match: str | None) -> None:
    """Refuse to change ``record`` when it is not the version ``If-Match`` names; it stays
    locked until the end of the request, so nobody changes it in between."""
    if not if_match or if_match.strip() == "*":
        return
    version = record._versions(lock=True).get(record.id)
    if version is None:
        raise BadRequest(
            _("{record} does not log its changes: If-Match cannot be checked", record=record._name)
        )
    if _tag(version) not in [tag.strip() for tag in if_match.split(",")]:
        raise PreconditionFailed()


def read_record(env: Any, model: str, record_id: int, params: Mapping[str, str]) -> Any:
    records = _model(env, model)
    fields = _fields(records, params)
    record = records.browse(record_id)
    if not record.exists():
        raise NotFound(f"{model} {record_id} not found")
    try:
        return record.read(fields)[0]
    except ValueError as exc:
        raise BadRequest(str(exc)) from exc


def _values(body: Any) -> list[dict[str, Any]]:
    if isinstance(body, dict):
        return [body]
    if isinstance(body, list) and body and all(isinstance(item, dict) for item in body):
        return body
    raise BadRequest(_("the body must be a JSON object or a list of objects"))


def create_records(env: Any, model: str, body: Any) -> tuple[Any, list[int]]:
    """Create records; returns what to send back (the read records) and their ids."""
    records = _model(env, model)
    vals_list = _values(body)
    try:
        created = records.create(vals_list)
        rows = created.read()
    except ValueError as exc:
        raise BadRequest(str(exc)) from exc
    return (rows[0] if isinstance(body, dict) else rows), created.ids


def update_record(
    env: Any, model: str, record_id: int, body: Any, if_match: str | None = None
) -> Any:
    """Write ``body``; with ``if_match`` only when the record is still that version."""
    records = _model(env, model)
    if not isinstance(body, dict):
        raise BadRequest(_("the body must be a JSON object"))
    record = records.browse(record_id)
    if not record.exists():
        raise NotFound(f"{model} {record_id} not found")
    record.check_access("write")
    _check_match(record, if_match)
    try:
        record.write(body)
        return record.read()[0]
    except ValueError as exc:
        raise BadRequest(str(exc)) from exc


def delete_record(env: Any, model: str, record_id: int, if_match: str | None = None) -> None:
    records = _model(env, model)
    record = records.browse(record_id)
    if not record.exists():
        raise NotFound(f"{model} {record_id} not found")
    record.check_access("unlink")
    _check_match(record, if_match)
    record.unlink()


# ---------------------------------------------------------------- OpenAPI

_NULLABLE = {"type": ["string", "null"]}


def _field_schema(field: Any, model: Any) -> dict[str, Any]:
    kind = field.type
    schema: dict[str, Any]
    if kind in ("char", "text", "html"):
        schema = dict(_NULLABLE)
    elif kind == "selection":
        values = [key for key, _label in field.get_values(model)] if field.selection else []
        schema = {"type": ["string", "null"], "enum": [*values, None]}
    elif kind == "integer":
        schema = {"type": "integer"}
    elif kind in ("float", "monetary"):
        schema = {"type": "number"}
    elif kind == "boolean":
        schema = {"type": "boolean"}
    elif kind == "date":
        schema = {"type": ["string", "null"], "format": "date"}
    elif kind == "datetime":
        schema = {"type": ["string", "null"], "format": "date-time"}
    elif kind == "binary":
        schema = {"type": ["string", "null"], "contentEncoding": "base64"}
    elif kind == "many2one":
        schema = {"type": ["integer", "null"], "description": f"id of a {field.comodel_name}"}
    elif kind in ("one2many", "many2many"):
        schema = {"type": "array", "items": {"type": "integer"}}
    elif kind == "json":
        schema = {}
    else:  # id
        schema = {"type": "integer"}
    schema["title"] = field.string
    if field.help:
        schema["description"] = (
            f"{schema['description']}. {field.help}" if "description" in schema else field.help
        )
    if field.readonly or field.name in MAGIC_FIELDS or field.name == "id":
        schema["readOnly"] = True
    return schema


def _model_paths(name: str, description: str) -> dict[str, Any]:
    ref = {"$ref": f"#/components/schemas/{name}"}
    record = {"content": {"application/json": {"schema": ref}}}
    error = {"$ref": "#/components/responses/Error"}
    fields_param = {"$ref": "#/components/parameters/fields"}
    match_param = {"$ref": "#/components/parameters/ifMatch"}
    id_param = {"name": "id", "in": "path", "required": True, "schema": {"type": "integer"}}
    tag = [name]
    return {
        f"{PREFIX}/{name}": {
            "get": {
                "tags": tag,
                "summary": f"Search {description} records",
                "parameters": [
                    {"$ref": "#/components/parameters/domain"},
                    fields_param,
                    {"$ref": "#/components/parameters/limit"},
                    {"$ref": "#/components/parameters/offset"},
                    {"$ref": "#/components/parameters/order"},
                ],
                "responses": {
                    "200": {
                        "description": "The records found",
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "properties": {
                                        "records": {"type": "array", "items": ref},
                                        "count": {"type": "integer"},
                                        "limit": {"type": "integer"},
                                        "offset": {"type": "integer"},
                                    },
                                }
                            }
                        },
                    },
                    "default": error,
                },
            },
            "post": {
                "tags": tag,
                "summary": f"Create {description} records",
                "requestBody": {"required": True, **record},
                "responses": {"201": {"description": "Created", **record}, "default": error},
            },
        },
        f"{PREFIX}/{name}/{{id}}": {
            "parameters": [id_param],
            "get": {
                "tags": tag,
                "summary": f"Read a {description} record",
                "parameters": [fields_param],
                "responses": {"200": {"description": "The record", **record}, "default": error},
            },
            "patch": {
                "tags": tag,
                "summary": f"Update a {description} record",
                "parameters": [match_param],
                "requestBody": {"required": True, **record},
                "responses": {"200": {"description": "Updated", **record}, "default": error},
            },
            "delete": {
                "tags": tag,
                "summary": f"Delete a {description} record",
                "parameters": [match_param],
                "responses": {"204": {"description": "Deleted"}, "default": error},
            },
        },
    }


def _document(registry: Any, env: Any) -> dict[str, Any]:
    schemas: dict[str, Any] = {
        "Error": {
            "type": "object",
            "properties": {
                "error": {
                    "type": "object",
                    "properties": {
                        "type": {"type": "string"},
                        "message": {"type": "string"},
                        "status": {"type": "integer"},
                    },
                }
            },
        }
    }
    paths: dict[str, Any] = {}
    for name in sorted(registry):
        cls = registry[name]
        if cls._abstract:
            continue
        model = env[name]
        properties = {
            field_name: _field_schema(field, model)
            for field_name, field in cls._fields.items()
            if not field.private
        }
        schemas[name] = {
            "type": "object",
            "title": cls._description or name,
            "properties": properties,
        }
        paths.update(_model_paths(name, cls._description or name))
    return {
        "openapi": "3.1.0",
        "info": {"title": "Modora REST API", "version": __version__},
        "paths": paths,
        "components": {
            "schemas": schemas,
            "securitySchemes": {
                "apiKey": {"type": "http", "scheme": "bearer"},
                "session": {"type": "apiKey", "in": "cookie", "name": "modora_session"},
            },
            "parameters": {
                "domain": {
                    "name": "domain",
                    "in": "query",
                    "schema": {"type": "string"},
                    "description": 'A JSON domain, e.g. [["state", "=", "draft"]]',
                },
                "fields": {
                    "name": "fields",
                    "in": "query",
                    "schema": {"type": "string"},
                    "description": "Field names, comma-separated (default: every readable field)",
                },
                "limit": {
                    "name": "limit",
                    "in": "query",
                    "schema": {"type": "integer", "default": DEFAULT_LIMIT, "maximum": MAX_LIMIT},
                },
                "ifMatch": {
                    "name": "If-Match",
                    "in": "header",
                    "schema": {"type": "string"},
                    "description": "The ETag the record was read with: when it was changed "
                    "since, nothing is done and the answer is 412",
                },
                "offset": {"name": "offset", "in": "query", "schema": {"type": "integer"}},
                "order": {
                    "name": "order",
                    "in": "query",
                    "schema": {"type": "string"},
                    "description": "e.g. 'date desc, id'",
                },
            },
            "responses": {
                "Error": {
                    "description": "An error",
                    "content": {
                        "application/json": {"schema": {"$ref": "#/components/schemas/Error"}}
                    },
                }
            },
        },
        "security": [{"apiKey": []}, {"session": []}],
    }


def openapi_document(env: Any) -> RawJSON:
    """The OpenAPI document of ``env``'s registry, built once per registry."""
    registry = env.registry
    document = registry.cache.get("http.openapi")
    if document is None:
        with registry.lock:
            document = registry.cache.get("http.openapi")
            if document is None:
                document = registry.cache["http.openapi"] = dumps(_document(registry, env(su=True)))
    return RawJSON(document)
