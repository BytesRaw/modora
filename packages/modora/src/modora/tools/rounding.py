# SPDX-License-Identifier: Apache-2.0
"""Rounding of amounts, half away from zero."""

from __future__ import annotations

import math
from decimal import ROUND_HALF_UP, Decimal

__all__ = ["round_half_up", "round_to_step"]


def round_to_step(value: float, step: Decimal) -> float:
    """``value`` rounded to a multiple of ``step``, half away from zero."""
    if not math.isfinite(value):
        return value
    # 3 * 1.005 is 3.0149999999999997: the digits a float does not hold are noise, and would
    # round a half down
    text = format(value, ".15g") if abs(value) < 1e12 else str(value)
    return float((Decimal(text) / step).quantize(Decimal(1), rounding=ROUND_HALF_UP) * step)


def round_half_up(value: float, places: int) -> float:
    """``value`` rounded to ``places`` decimals, half away from zero."""
    nearest = round(value, places)
    if nearest == value:
        return value  # nearly every amount
    # not near a half, both ways of rounding agree
    small = places <= 3 and -1e6 < value < 1e6
    if small and abs(abs(value - nearest) * 10**places - 0.5) > 1e-5:
        return nearest
    return round_to_step(value, Decimal(1).scaleb(-places))
