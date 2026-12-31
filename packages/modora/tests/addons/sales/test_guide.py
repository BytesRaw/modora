# SPDX-License-Identifier: Apache-2.0
"""The example of the guide (``docs/guide/sales.md``): a module that acts on confirmed orders."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import modora.addons
from modora.modules.discovery import forget_addons
from modora.orm import Command, Environment

GUIDE = Path(__file__).parents[5] / "docs/guide/sales.md"
BLOCK = re.compile(r"^```python\n(.*?)^```$", re.MULTILINE | re.DOTALL)

pytestmark = pytest.mark.skipif(not GUIDE.exists(), reason="needs the repository's docs folder")


def test_a_module_acts_on_confirmed_orders(install_modules, tmp_path):
    [code] = BLOCK.findall(GUIDE.read_text(encoding="utf-8"))
    path = list(modora.addons.__path__)
    module = tmp_path / "addons" / "delivery_calls"
    module.mkdir(parents=True)
    (module / "__init__.py").write_text(code)
    (module / "__manifest__.py").write_text(
        '{"name": "Calls", "version": "1.0.0", "license": "Apache-2.0", "depends": ["sales"]}'
    )
    try:
        with (
            install_modules("delivery_calls", addons_path=[tmp_path / "addons"]) as registry,
            registry.cursor() as cr,
        ):
            env = Environment(cr, 1, {}, su=True)
            customer = env["contact.contact"].create({"name": "Alice"})
            lines = [Command.create({"description": "A visit", "price": 10})]
            order = env["sales.order"].create({"contact_id": customer.id, "line_ids": lines})
            order.action_confirm()
            found = env["mail.message"].search([
                ("res_model", "=", "sales.order"), ("res_id", "=", order.id),
            ])  # fmt: skip
            assert any("plan the delivery" in (body or "") for body in found.mapped("body"))
            cr.rollback()
    finally:
        modora.addons.__path__[:] = path  # type: ignore[index]
        forget_addons(["delivery_calls"])
