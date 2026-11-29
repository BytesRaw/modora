# SPDX-License-Identifier: Apache-2.0
"""modora.tools.json: orjson or the stdlib fallback, with the same output."""

import uuid
from datetime import date, datetime, time

import pytest

from modora.tools import json as fast_json


@pytest.fixture(params=["orjson", "stdlib"])
def impl(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str:
    if request.param == "orjson":
        if not fast_json.HAVE_ORJSON:
            pytest.skip("orjson is not installed (free-threaded build)")
    else:
        monkeypatch.setattr(fast_json, "_orjson", None)
    return request.param


def test_dumps_compact_utf8(impl):
    assert fast_json.dumps({"a": [1, 2.5, None, True], "é": "ü"}) == (
        '{"a":[1,2.5,null,true],"é":"ü"}'.encode()
    )


def test_dumps_dates_and_uuids(impl):
    value = uuid.UUID("12345678-1234-5678-1234-567812345678")
    out = fast_json.dumps([date(2026, 1, 2), datetime(2026, 1, 2, 3, 4, 5), time(6, 7), value])
    assert out == b'["2026-01-02","2026-01-02T03:04:05","06:07:00","' + str(value).encode() + b'"]'
    with pytest.raises(TypeError):
        fast_json.dumps(object())


def test_dumps_indent_and_non_str_keys(impl):
    assert fast_json.dumps({"a": 1}, indent=True) == b'{\n  "a": 1\n}'
    assert fast_json.dumps({1: {date(2026, 1, 2): "x"}}, non_str_keys=True) == (
        b'{"1":{"2026-01-02":"x"}}'
    )


def test_loads(impl):
    assert fast_json.loads(b'{"a":[1,"\xc3\xa9"]}') == {"a": [1, "é"]}
    assert fast_json.loads('{"a":null}') == {"a": None}
    assert fast_json.loads(3) == 3 and fast_json.loads(2.5) == 2.5  # SQLite JSON affinity
    with pytest.raises(fast_json.JSONDecodeError):
        fast_json.loads(b"{nope")


def test_dumps_default_hook(impl):
    class Money:
        def __init__(self, cents: int) -> None:
            self.cents = cents

    def default(value):
        if isinstance(value, Money):
            return value.cents / 100
        raise TypeError(type(value).__name__)

    out = fast_json.dumps({"total": Money(250), "day": date(2026, 1, 2)}, default=default)
    assert out == b'{"total":2.5,"day":"2026-01-02"}'
    with pytest.raises(TypeError):
        fast_json.dumps(object(), default=default)


def test_non_finite_floats_become_null(impl):
    out = fast_json.dumps({"a": float("inf"), "b": [float("-inf"), float("nan"), 1.5]})
    assert out == b'{"a":null,"b":[null,null,1.5]}'
