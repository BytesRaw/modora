# SPDX-License-Identifier: Apache-2.0
"""P7.4: values formatted for people (reports and mail templates)."""

from datetime import date, datetime

from modora.tools.formatting import (
    _decimals,
    format_amount,
    format_date,
    format_datetime,
    format_number,
    locale_of,
)


def test_numbers_and_amounts():
    assert format_number(1234.5, 2) == "1,234.50"
    assert format_number(1234.5, 2, "fr_FR") == "1\N{NARROW NO-BREAK SPACE}234,50"
    assert format_number(1234, None) == "1,234"
    assert format_number(0.125) == "0.125"
    assert format_number(None) == "" and format_amount(None) == ""
    assert format_amount(7.5, "USD") == "$7.50"
    assert format_amount(7.5) == "7.50"
    assert format_amount(1234.5, "EUR", "de_DE") == "1.234,50\xa0€"


def test_decimals_of_a_field():
    assert [_decimals(value, 6) for value in (8, 0.5, 1.255, 0.000001)] == [2, 2, 3, 6]
    assert (_decimals(8, 0), _decimals(8.5, 1), _decimals(0.1 + 0.2, 6)) == (0, 1, 2)


def test_dates():
    assert format_date(date(2026, 3, 1)) == "Mar 1, 2026"
    assert format_date("2026-03-01", "fr_FR", "long") == "1 mars 2026"
    assert format_date(None) == ""
    moment = datetime(2026, 3, 1, 23, 30)
    assert format_datetime(moment, tz="Asia/Riyadh", format="short").startswith("3/2/26")
    assert locale_of("xx_YY").language == "en"
