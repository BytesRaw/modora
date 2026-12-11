# SPDX-License-Identifier: Apache-2.0
"""Checking a model's JSON output against the JSON Schema it was asked for.

Models with structured output follow the schema; the others are asked in the prompt and may
not, and even the former may be served by a proxy that ignores it. So output is always
checked before it is written anywhere. The checker covers the subset used to describe
record values: ``type`` (one or a list, ``null`` included), ``enum``, ``const``,
``properties``, ``required``, ``additionalProperties`` (false), ``anyOf``/``oneOf``, ``items``, ``minItems``,
``maxItems``, ``minLength``, ``maxLength``, ``minimum``, ``maximum`` and ``format: date``.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Any

_TYPES: dict[str, tuple[type, ...]] = {
    "object": (dict,),
    "array": (list,),
    "string": (str,),
    "boolean": (bool,),
    "null": (type(None),),
}


def errors(value: Any, schema: Mapping[str, Any], path: str = "$") -> list[str]:
    """What is wrong with ``value`` for ``schema`` (empty: it is valid)."""
    found: list[str] = []
    for key in ("anyOf", "oneOf"):  # optional values: [{"type": ...}, {"type": "null"}]
        branches = schema.get(key)
        if isinstance(branches, list) and branches:
            tried = [errors(value, branch, path) for branch in branches]
            if all(tried):
                return min(tried, key=len)
    expected = schema.get("type")
    if expected is not None:
        kinds = [expected] if isinstance(expected, str) else list(expected)
        if not any(_is(value, kind) for kind in kinds):
            return [f"{path}: expected {' or '.join(kinds)}, got {_name(value)}"]
    if "const" in schema and value != schema["const"]:
        found.append(f"{path}: must be {schema['const']!r}")
    if "enum" in schema and value not in schema["enum"]:
        choices = ", ".join(repr(choice) for choice in schema["enum"])
        found.append(f"{path}: {value!r} is not one of {choices}")
    if isinstance(value, dict):
        properties = schema.get("properties") or {}
        found.extend(f"{path}: {name} is missing" for name in schema.get("required") or ()
                     if name not in value)  # fmt: skip
        for name, item in value.items():
            if name in properties:
                found.extend(errors(item, properties[name], f"{path}.{name}"))
            elif schema.get("additionalProperties") is False:
                found.append(f"{path}: unexpected {name}")
    elif isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            found.append(f"{path}: at least {schema['minItems']} items")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            found.append(f"{path}: at most {schema['maxItems']} items")
        if isinstance(schema.get("items"), Mapping):
            for index, item in enumerate(value):
                found.extend(errors(item, schema["items"], f"{path}[{index}]"))
    elif isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            found.append(f"{path}: at least {schema['minLength']} characters")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            found.append(f"{path}: at most {schema['maxLength']} characters")
        if schema.get("format") == "date":
            try:
                date.fromisoformat(value)
            except ValueError:
                found.append(f"{path}: {value!r} is not a date (YYYY-MM-DD)")
    elif _is(value, "number"):
        if "minimum" in schema and value < schema["minimum"]:
            found.append(f"{path}: at least {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            found.append(f"{path}: at most {schema['maximum']}")
    return found


def _is(value: Any, kind: str) -> bool:
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "number":
        return isinstance(value, int | float) and not isinstance(value, bool)
    return isinstance(value, _TYPES.get(kind, ()))


def _name(value: Any) -> str:
    for kind in ("null", "boolean", "integer", "number", "string", "array", "object"):
        if _is(value, kind):
            return kind
    return type(value).__name__
