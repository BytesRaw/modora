# SPDX-License-Identifier: Apache-2.0
"""Common units, with their codes of UN/ECE Recommendation 20. They stay as they were edited."""

from modora.data import record, ref

NOUPDATE = True

BASES = [
    ("piece", "Piece", "C62", 0), ("hour", "Hour", "HUR", 2), ("kilogram", "Kilogram", "KGM", 3),
    ("litre", "Litre", "LTR", 3), ("metre", "Metre", "MTR", 3),
    ("square_metre", "Square metre", "MTK", 3), ("kilometre", "Kilometre", "KMT", 1),
]  # fmt: skip
OTHERS = [
    ("dozen", "Dozen", "DZN", "piece", 12, 2), ("hundred", "Hundred", "CEN", "piece", 100, 2),
    ("day", "Working day", "DAY", "hour", 8, 2), ("gram", "Gram", "GRM", "kilogram", 0.001, 0),
    ("tonne", "Tonne", "TNE", "kilogram", 1000, 3),
    ("pound", "Pound", "LBR", "kilogram", 0.45359237, 2),
    ("ounce", "Ounce", "ONZ", "kilogram", 0.028349523125, 2),
    ("millilitre", "Millilitre", "MLT", "litre", 0.001, 0),
    ("cubic_metre", "Cubic metre", "MTQ", "litre", 1000, 3),
    ("centimetre", "Centimetre", "CMT", "metre", 0.01, 1),
    ("inch", "Inch", "INH", "metre", 0.0254, 2), ("foot", "Foot", "FOT", "metre", 0.3048, 2),
]  # fmt: skip

RECORDS = [
    record(f"unit_{key}", "catalog.unit", name=name, code=code, decimals=decimals,
           sequence=10 * i)
    for i, (key, name, code, decimals) in enumerate(BASES, 1)
] + [
    record(f"unit_{key}", "catalog.unit", name=name, code=code, decimals=decimals,
           base_id=ref(f"unit_{base}"), factor=factor, sequence=100 + 10 * i)
    for i, (key, name, code, base, factor, decimals) in enumerate(OTHERS, 1)
]  # fmt: skip
