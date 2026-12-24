# SPDX-License-Identifier: Apache-2.0
"""P15.4: amounts round half away from zero, however a float writes them."""

import random
from decimal import Decimal

from modora.tools.rounding import round_half_up, round_to_step


def test_halves_go_away_from_zero():
    assert [round_half_up(value, 2) for value in (2.675, -2.675, 0.145, 3 * 1.005)] == [
        2.68, -2.68, 0.15, 3.02,
    ]  # fmt: skip
    assert round_half_up(1234.5, 0) == 1235
    assert round_half_up(0.1 + 0.2, 2) == 0.3
    assert round_half_up(12345678901234.56, 2) == 12345678901234.56
    assert str(round_half_up(float("nan"), 2)) == "nan"


def test_the_quick_way_agrees_with_the_exact_one():
    source = random.Random(15)
    for places in (0, 2, 3):
        step = Decimal(1).scaleb(-places)
        for _ in range(4000):
            size = 10 ** source.randint(0, 9)
            value = source.choice([
                source.uniform(-size, size),
                source.randint(-size, size) / 10 ** (places + 1),  # often a half
                source.randint(1, 999) * source.randint(1, 9999) / 1000,
            ])  # fmt: skip
            assert round_half_up(value, places) == round_to_step(value, step), value
