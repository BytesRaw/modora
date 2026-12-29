# SPDX-License-Identifier: Apache-2.0
"""Normalising and checking contact data: phone numbers (E.164), IBANs and tax ids.

Plain functions, without database access, so that imports and batch writes call them per value.
"""

from __future__ import annotations

import string

import phonenumbers

from modora import _

_SEPARATORS = str.maketrans("", "", " .-/()\t")
_LETTERS = {c: str(i) for i, c in enumerate(string.ascii_uppercase, start=10)}

#: IBAN lengths by country (ISO 13616 registry); countries not listed only get the checksum.
IBAN_LENGTHS = {
    "AD": 24, "AE": 23, "AL": 28, "AT": 20, "AZ": 28, "BA": 20, "BE": 16, "BG": 22, "BH": 22,
    "BR": 29, "CH": 21, "CR": 22, "CY": 28, "CZ": 24, "DE": 22, "DK": 18, "DO": 28, "EE": 20,
    "EG": 29, "ES": 24, "FI": 18, "FO": 18, "FR": 27, "GB": 22, "GE": 22, "GI": 23, "GL": 18,
    "GR": 27, "GT": 28, "HR": 21, "HU": 28, "IE": 22, "IL": 23, "IQ": 23, "IS": 26, "IT": 27,
    "JO": 30, "KW": 30, "KZ": 20, "LB": 28, "LI": 21, "LT": 20, "LU": 20, "LV": 21, "MC": 27,
    "MD": 24, "ME": 22, "MK": 19, "MR": 27, "MT": 31, "MU": 30, "NL": 18, "NO": 15, "PK": 24,
    "PL": 28, "PS": 29, "PT": 25, "QA": 29, "RO": 24, "RS": 22, "SA": 24, "SE": 24, "SI": 19,
    "SK": 24, "SM": 27, "TN": 24, "TR": 26, "UA": 29, "VG": 24, "XK": 20,
}  # fmt: skip

#: Tax id prefixes that differ from the country code (Greece uses EL).
TAX_PREFIXES = {"GR": "EL"}


def normalize_phone(number: str | None, region: str | None = None) -> str | None:
    """``number`` in E.164 (``+442079460000``) when it is a valid number, read as a national
    number of ``region`` (ISO country code) unless it starts with ``+`` or ``00``; otherwise
    the number as typed, trimmed."""
    if not number or not number.strip():
        return None
    text = number.strip()
    candidate = "+" + text[2:] if text.startswith("00") else text
    try:
        parsed = phonenumbers.parse(candidate, (region or "").upper() or None)
    except phonenumbers.NumberParseException:
        return text
    if not phonenumbers.is_valid_number(parsed):
        return text
    return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)


def compact(value: str | None) -> str:
    """Upper case without spaces, dots, dashes, slashes and brackets."""
    return (value or "").translate(_SEPARATORS).upper()


def looks_like_iban(value: str | None) -> bool:
    """Two letters then two digits: an IBAN, which must then pass :func:`iban_problem`."""
    text = compact(value)
    return len(text) > 4 and text[:2].isalpha() and text[2:4].isdigit()


def iban_problem(value: str | None) -> str | None:
    """Why ``value`` is not a valid IBAN, or None (country length and ISO 7064 mod 97-10)."""
    text = compact(value)
    if not text.isalnum() or not 15 <= len(text) <= 34:
        return _("An IBAN has 15 to 34 letters and digits.")
    expected = IBAN_LENGTHS.get(text[:2])
    if expected and len(text) != expected:
        return _(
            "An IBAN of {country} has {expected} characters, not {count}.",
            country=text[:2], expected=expected, count=len(text),
        )  # fmt: skip
    digits = "".join(_LETTERS.get(c, c) for c in text[4:] + text[:4])
    if int(digits) % 97 != 1:
        return _("The IBAN's check digits are wrong: check for a typing error.")
    return None


def format_iban(value: str | None) -> str:
    """An IBAN in groups of four for reading (``FR76 3000 6000 …``)."""
    text = compact(value)
    return " ".join(text[i : i + 4] for i in range(0, len(text), 4))


def tax_id_problem(value: str | None, country_code: str | None) -> str | None:
    """Why ``value`` (compacted) is not a plausible tax id for the country, or None: letters
    and digits only, 4 to 20 of them, and a leading country prefix that matches the country."""
    text = compact(value)
    if not text:
        return None
    if not text.isalnum() or not 4 <= len(text) <= 20:
        return _("A tax id has 4 to 20 letters and digits.")
    if country_code and text[:2].isalpha() and text[2:3].isdigit():
        prefix = TAX_PREFIXES.get(country_code.upper(), country_code.upper())
        if text[:2] != prefix:
            return _("A tax id of this country starts with {prefix}, not {found}.",
                     prefix=prefix, found=text[:2])  # fmt: skip
    return None
