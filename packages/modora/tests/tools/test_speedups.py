# SPDX-License-Identifier: Apache-2.0
"""P9.3: the native speedups and their pure-Python twins pass the same tests."""

from __future__ import annotations

import json
import math
from datetime import date, datetime

import pytest

from modora.tools import _py_speedups

IMPLEMENTATIONS = [pytest.param(_py_speedups, id="python")]
try:
    import modora_speedups  # type: ignore[import-not-found]

    IMPLEMENTATIONS.append(pytest.param(modora_speedups, id="rust"))
except ImportError:
    IMPLEMENTATIONS.append(
        pytest.param(None, id="rust", marks=pytest.mark.skip(reason="modora-speedups not built"))
    )


@pytest.fixture(params=IMPLEMENTATIONS)
def impl(request):
    return request.param


def test_encode_rows(impl):
    columns = ["id", "name", "amount", "ok", "day", "moment", "tags", "data", "none", "big"]
    rows = [
        (1, 'Quote " back\\slash\nnew\ttab \x01 é 日本', 2.5, True, date(2026, 1, 2),
         datetime(2026, 1, 2, 3, 4, 5), ["a", 1], {"k": [1, 2.0]}, None, 2**70),
        [2, "", -0.0, False, None, None, [], {}, None, -3],
    ]  # fmt: skip
    parsed = json.loads(impl.encode_rows(columns, rows))
    assert parsed == [
        {"id": 1, "name": 'Quote " back\\slash\nnew\ttab \x01 é 日本', "amount": 2.5, "ok": True,
         "day": "2026-01-02", "moment": "2026-01-02T03:04:05", "tags": ["a", 1],
         "data": {"k": [1, 2.0]}, "none": None, "big": 2**70},
        {"id": 2, "name": "", "amount": -0.0, "ok": False, "day": None, "moment": None,
         "tags": [], "data": {}, "none": None, "big": -3},
    ]  # fmt: skip
    assert json.loads(impl.encode_rows(["x"], [])) == []
    for value in (0.1, 1e-300, 1.7976931348623157e308, 123456789.125):
        assert json.loads(impl.encode_rows(["x"], [(value,)]))[0]["x"] == value  # exact
    assert json.loads(impl.encode_rows(["x"], [(math.nan,), (math.inf,)])) == [
        {"x": None}, {"x": None},
    ]  # fmt: skip


def test_encode_rows_errors(impl):
    with pytest.raises(ValueError, match="row 1 has 1 values for 2 columns"):
        impl.encode_rows(["a", "b"], [(1, 2), (3,)])
    with pytest.raises(TypeError):
        impl.encode_rows(["a"], [(object(),)])


def test_selection():
    from modora.tools import speedups

    # native code is used only where it measured faster (P9.4: nowhere yet)
    assert speedups.IMPLEMENTATIONS == {"encode_rows": "python"}
    assert speedups.encode_rows is _py_speedups.encode_rows
    assert json.loads(speedups.encode_rows(["a"], [(1,)])) == [{"a": 1}]
