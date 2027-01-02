# SPDX-License-Identifier: Apache-2.0
"""P27.1, P27.3: exact amounts. Every app rounds, splits and taxes with these."""

from __future__ import annotations

import json
import random
import sys
from decimal import Decimal
from pathlib import Path

import pytest

from modora.tools import amounts
from modora.tools.amounts import Line, Tax, compute_taxes, price_without, share, split

sys.path.insert(0, str(Path(__file__).parent))
import amount_documents as docs

VECTORS = json.loads(docs.FILE.read_text(encoding="utf-8"))


def test_rounding_is_half_away_from_zero_and_ignores_the_noise_of_floats():
    assert amounts.round_amount(1.005) == 1.01 and amounts.round_amount(-1.005) == -1.01
    assert amounts.multiply(3, 1.005) == 3.02  # 3.0149999999999997 in floats
    assert amounts.convert(123.45, 1.2, 1) == 102.88  # 102.875, and a rate of 1/1.2 loses it
    assert amounts.convert(-1001, 160, 1) == -6.26
    assert amounts.add([0.1, 0.2]) == 0.3 and amounts.add([]) == 0
    assert amounts.round_amount(2.5, Decimal(1)) == 3
    assert amounts.round_amount(0.0005, Decimal("0.001")) == 0.001
    assert amounts.round_amount(1.13, Decimal("0.05")) == 1.15
    with pytest.raises(ValueError, match="not an amount"):
        amounts.exact(float("nan"))


def test_parts_add_up():
    assert split(100, [1, 1, 1]) == [33.34, 33.33, 33.33]
    assert split(-100, [1, 1, 1]) == [-33.34, -33.33, -33.33]  # what was charged
    assert split(0.01, [1, 3]) == [0, 0.01]
    assert split(10, [0, 0]) == [5, 5] and split(10, []) == []
    assert split(1000, [1, 2], Decimal(1)) == [333, 667]
    with pytest.raises(ValueError, match="more than zero"):
        share([1], 0)


@pytest.mark.parametrize("places", docs.STEPS)
def test_many_documents_add_up(places):
    """A third of the 100,000 documents each; ``computed`` checks every one of them."""
    assert docs.digest_of(places, docs.computed(places)) == VECTORS["digests"][str(places)]


@pytest.mark.parametrize("places", docs.STEPS)
def test_the_order_changes_nothing(places):
    """Lines and their taxes in any order: the same taxes, and each line the same amounts
    (lines that are equal may change places)."""
    shuffle = random.Random(27).shuffle
    for lines in docs.documents(places, 3000):
        plain = [line for line, _taxes in lines]
        mixed = []
        for line in plain:
            taxes = list(line.taxes)
            shuffle(taxes)
            mixed.append(Line(line.price, line.quantity, line.discount, tuple(taxes)))
        order = list(range(len(plain)))
        shuffle(order)
        ours = compute_taxes(plain, docs.STEPS[places])
        theirs = compute_taxes([mixed[i] for i in order], docs.STEPS[places])
        assert (ours.untaxed, ours.tax, ours.total) == (theirs.untaxed, theirs.tax, theirs.total)
        assert ours.taxes == theirs.taxes and ours.bases == theirs.bases
        for tax_id in ours.taxes:
            assert sorted(line.taxes.get(tax_id, 0) for line in ours.lines) == sorted(
                line.taxes.get(tax_id, 0) for line in theirs.lines
            )


@pytest.mark.parametrize("places", docs.STEPS)
def test_a_refund_takes_back_what_was_charged(places):
    for lines in docs.documents(places, 1000):
        sold = compute_taxes([line for line, _taxes in lines], docs.STEPS[places])
        back = compute_taxes(
            [Line(line.price, -line.quantity, line.discount, line.taxes) for line, _t in lines],
            docs.STEPS[places],
        )
        assert (back.untaxed, back.tax, back.total) == (-sold.untaxed, -sold.tax, -sold.total)


def test_taxes_by_hand():
    vat, vat_in = Tax(1, rate=15, sequence=10), Tax(2, rate=15, included=True, sequence=10)
    excise = Tax(3, rate=50, in_base=True, sequence=1)
    deposit = Tax(4, fixed=0.25, sequence=20)
    found = compute_taxes([Line(115, 1, 0, (vat_in,)), Line(100, 1, 0, (vat,))])
    assert [line.untaxed for line in found.lines] == [100, 100] and found.total == 230
    found = compute_taxes([Line(10, 2, 0, (vat, excise))])  # 20 + 10, then 15% of 30
    assert found.taxes == {3: 10, 1: 4.5} and found.bases == {3: 20, 1: 30}
    assert compute_taxes([Line(1, 12, 10, (deposit,))]).total == 13.8
    # rounded once for the document: 3 lines of 0.35 are 1.05, and 15% of that 0.16
    found = compute_taxes([Line(0.35, 1, 0, (vat,))] * 3)
    assert found.tax == 0.16 and [line.taxes[1] for line in found.lines] == [0.06, 0.05, 0.05]
    assert price_without(1.15, [vat_in]) == 1 and price_without(9.99, [vat]) == 9.99
    with pytest.raises(ValueError, match="take all of it"):
        compute_taxes([Line(1, 1, 0, (Tax(9, rate=-100, included=True),))])
