# SPDX-License-Identifier: Apache-2.0
"""P8.2: installing and uninstalling the extension leaves the shop as it was."""

from __future__ import annotations

import sqlalchemy as sa

from modora.modules import Loader
from modora.orm import Command


def test_install_then_uninstall(database, tmp_path):
    loader = Loader(database, data_dir=tmp_path, with_demo=True)
    registry = loader.init(["shop"])
    assert "discount" not in registry["shop.order"]._fields
    registry = loader.install(["shop_discount"])
    with registry.environment() as env:
        order = env.ref("shop.demo_order_1")
        order.discount = 50
        assert order.amount_total == 7.75
    registry = loader.uninstall(["shop_discount"])
    assert "discount" not in registry["shop.order"]._fields
    with database.engine.connect() as conn:
        columns = {c["name"] for c in sa.inspect(conn).get_columns("shop_order")}
    assert "discount" not in columns and "amount_discount" not in columns
    with registry.environment() as env:
        order = env.ref("shop.demo_order_1")
        order.write({"line_ids": [Command.create({"product": "Extra", "price": 1})]})
        assert order.amount_total == 16.5  # the shop's own compute again, without a discount
        views = env["shop.order"].get_views([[None, "form"]])["views"]["form"]["arch"]
        assert "discount" not in str(views)
