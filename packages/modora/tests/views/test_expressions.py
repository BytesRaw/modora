# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from modora.views.expressions import ExpressionError, evaluate, parse, variables

VECTORS = json.loads((Path(__file__).parent / "expression_vectors.json").read_text("utf-8"))


def _same(a: Any, b: Any) -> bool:
    """JSON equality as the client sees it (2 and 2.0 are one number; true is not 1)."""
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b, strict=True))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    return a == b and (type(a) is type(b) or {type(a), type(b)} <= {int, float})


@pytest.mark.parametrize("vector", VECTORS["vectors"], ids=lambda v: v["expr"])
def test_vectors(vector: dict[str, Any]) -> None:
    tree = parse(vector["expr"])
    assert tree == vector["ast"]  # every vector carries its tree, for the client's tests
    json.dumps(tree, allow_nan=False)  # a JSON value
    for case in vector["cases"]:
        result = evaluate(
            tree,
            case.get("values"),
            parent=case.get("parent"),
            context=case.get("context"),
            uid=case.get("uid"),
            today=case.get("today"),
            self=case.get("self"),
        )
        assert _same(result, case["result"]), (case, result)


@pytest.mark.parametrize("vector", VECTORS["errors"], ids=lambda v: v["expr"] or "empty")
def test_errors(vector: dict[str, Any]) -> None:
    with pytest.raises(ExpressionError, match=re.escape(vector["error"])):
        parse(vector["expr"])


def test_variables() -> None:
    tree = parse("a and (parent.b or context.get('c', d)) and len(a) > 1")
    assert list(variables(tree)) == ["a", "parent.b", "d", "a"]
