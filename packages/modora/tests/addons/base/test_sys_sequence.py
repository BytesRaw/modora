# SPDX-License-Identifier: Apache-2.0
"""P4.4: sys.sequence."""

from datetime import date, datetime

import pytest

from modora.addons.base.models.sys_sequence import interpolate
from modora.exceptions import MissingError, ValidationError
from modora.orm import Environment, fields
from modora.tests import assert_query_count


def test_interpolate():
    moment = datetime(2026, 3, 9, 14, 5, 7)
    assert interpolate("SO{year}/{month}/{day}-", moment) == "SO2026/03/09-"
    assert interpolate("{y}{doy}W{week}D{weekday}{hour}{minute}{second}", moment) == (
        "26068W11D1140507"
    )
    assert interpolate(None, moment) == ""
    with pytest.raises(ValueError, match="unknown placeholder"):
        interpolate("{secret}", moment)


def test_next_by_code(env):
    sequences = env["sys.sequence"]
    sequence = sequences.create(
        {"name": "Order", "code": "test.order", "prefix": "SO{year}-", "padding": 5}
    )
    dated = sequences.with_context(sequence_date=date(2025, 12, 31))
    assert dated.next_by_code("test.order") == "SO2025-00001"
    assert dated.next_by_code("test.order") == "SO2025-00002"
    assert sequence.number_next == 3
    sequence.write({"number_next": 100, "number_increment": 10, "suffix": "/{y}"})
    assert dated.next_by_code("test.order") == "SO2025-00100/25"
    assert sequence.number_next == 110
    with assert_query_count(env, 2):  # find the sequence, take the number
        sequences.next_by_code("test.order")
    with pytest.raises(MissingError, match="nope"):
        sequences.next_by_code("nope")
    with assert_query_count(env, 2):  # a batch: still one update
        numbers = dated.next_many_by_code("test.order", 3)
    assert numbers == ["SO2025-00120/25", "SO2025-00130/25", "SO2025-00140/25"]
    assert sequence.number_next == 150
    assert sequences.next_many_by_code("test.order", 0) == []


def test_the_date_in_a_number_is_that_of_the_user(env, monkeypatch):
    monkeypatch.setattr(
        fields.Datetime, "now", staticmethod(lambda *_: datetime(2025, 12, 31, 22, 0))
    )
    sequences = env["sys.sequence"]
    sequences.create({"name": "Bill", "code": "test.bill", "prefix": "B{year}{month}{day}-"})
    assert sequences.next_by_code("test.bill").startswith("B20251231-")
    here = sequences.with_context(tz="Asia/Riyadh")
    assert here.next_by_code("test.bill").startswith("B20260101-")


def test_company_sequence_wins(env):
    company = env.ref("base.main_company")
    sequences = env["sys.sequence"]
    sequences.create({"name": "Shared", "code": "test.inv", "prefix": "ALL"})
    sequences.create({"name": "Own", "code": "test.inv", "prefix": "MC", "company_id": company.id})
    other = env["org.company"].create({"name": "Elsewhere"})
    assert sequences.next_by_code("test.inv") == "MC1"
    assert sequences.with_company(other).next_by_code("test.inv") == "ALL1"


def test_format_validation(env):
    sequences = env["sys.sequence"]
    with pytest.raises(ValidationError, match="unknown placeholder"):
        sequences.create({"name": "Bad", "prefix": "{nope}"})
    with pytest.raises(ValidationError, match="step"):
        sequences.create({"name": "Bad", "number_increment": 0})


def test_numbers_survive_only_with_the_transaction(base_registry):
    with base_registry.cursor() as cr:
        env = Environment(cr, 1, {}, su=True)
        env["sys.sequence"].create({"name": "Tx", "code": "test.tx"})
    cr = base_registry.cursor()
    try:
        assert Environment(cr, 1, {}, su=True)["sys.sequence"].next_by_code("test.tx") == "1"
        cr.rollback()  # the number is given back
        assert Environment(cr, 1, {}, su=True)["sys.sequence"].next_by_code("test.tx") == "1"
    finally:
        cr.close()
    with base_registry.cursor() as cr:
        env = Environment(cr, 1, {}, su=True)
        env["sys.sequence"].search([("code", "=", "test.tx")]).unlink()
