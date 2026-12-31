# SPDX-License-Identifier: Apache-2.0
"""P27.1, P27.3: amounts, splits and taxes in SQL are those of ``modora.tools.amounts``."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
import sqlalchemy as sa

from modora.db import amounts as sql_amounts
from modora.db.functions import insert_returning_ids

sys.path.insert(0, str(Path(__file__).parents[1] / "tools"))
import amount_documents as docs  # pyright: ignore[reportMissingImports]

VECTORS = json.loads(docs.FILE.read_text(encoding="utf-8"))

metadata = sa.MetaData()
LINE = sa.Table(
    "amount_line",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("document", sa.Integer),
    sa.Column("price", sa.Numeric(asdecimal=False)),
    sa.Column("quantity", sa.Numeric(asdecimal=False)),
    sa.Column("discount", sa.Numeric(asdecimal=False)),
    sa.Column("taxes", sa.Integer),
)


@pytest.fixture
def cr(database):
    metadata.create_all(database.engine)
    with database.cursor() as cr:
        yield cr


def lines_of(places: int) -> sa.Subquery:
    step = sa.literal(str(docs.STEPS[places]), sa.String)
    return sa.select(
        LINE.c.document, LINE.c.id.label("line"), LINE.c.quantity, LINE.c.taxes,
        step.label("step"),
        sql_amounts.units(
            step, LINE.c.price, LINE.c.quantity, 100 - LINE.c.discount, sa.literal("0.01")
        ).label("units"),
    ).subquery()  # fmt: skip


@pytest.mark.parametrize("places", docs.STEPS)
def test_many_documents_come_to_the_same_in_sql(cr, places):
    rows = [
        {"document": number, "price": float(line.price), "quantity": float(line.quantity),
         "discount": float(line.discount), "taxes": taxes}
        for number, lines in enumerate(docs.documents(places, docs.COUNT))
        for line, taxes in lines
    ]  # fmt: skip
    insert_returning_ids(cr, LINE, rows)
    lines = lines_of(places)
    taxed = sql_amounts.taxes_select(lines, dict(enumerate(docs.SETS))).cte("taxed")
    found: dict[int, tuple[list[int], list[int]]] = {n: ([], []) for n in range(docs.COUNT)}
    for row in cr.execute(sa.select(taxed).order_by(taxed.c.document, taxed.c.line, taxed.c.tax)):
        found[row.document][0].append(row.units)

    # what the documents come to, split by the quantities
    added = {key: [t.id for t in taxes if not t.included] for key, taxes in enumerate(docs.SETS)}
    extra = sa.or_(*[sa.and_(lines.c.taxes == key, taxed.c.tax.in_(ids))
                     for key, ids in added.items() if ids])  # fmt: skip
    on_top = (
        sa.select(taxed.c.document, sa.func.sum(taxed.c.units).label("units"))
        .join_from(taxed, lines, sa.and_(lines.c.line == taxed.c.line, extra))
        .group_by(taxed.c.document)
        .subquery()
    )
    own = (
        sa.select(lines.c.document, sa.func.sum(lines.c.units).label("units"))
        .group_by(lines.c.document)
        .subquery()
    )
    total = own.c.units + sa.func.coalesce(on_top.c.units, 0)
    parts = (
        sa.select(
            lines.c.document, lines.c.line, total.label("total"),
            sa.func.abs(lines.c.quantity).label("weight"),
        )
        .join_from(lines, own, own.c.document == lines.c.document)
        .outerjoin(on_top, on_top.c.document == lines.c.document)
        .subquery()
    )  # fmt: skip
    split = sql_amounts.split_select(parts).subquery()
    for row in cr.execute(sa.select(split).order_by(split.c.document, split.c.line)):
        found[row.document][1].append(row.units)
    assert docs.digest_of(places, found.values()) == VECTORS["digests"][str(places)]
