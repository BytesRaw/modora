# SPDX-License-Identifier: Apache-2.0
"""The examples of the guides: rental orders that ask for approval (``approvals.md``, on those of
``catalogue.md``), and a module that acts on what came (``purchasing.md``)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import modora.addons
from modora.modules.discovery import forget_addons
from modora.orm import Command, Environment

GUIDES = Path(__file__).parents[5] / "docs/guide"
BLOCK = re.compile(r"^```python\n(.*?)^```$", re.MULTILINE | re.DOTALL)

pytestmark = pytest.mark.skipif(not GUIDES.exists(), reason="needs the repository's docs folder")


def test_the_examples_of_the_guides(install_modules, tmp_path):
    path = list(modora.addons.__path__)
    names = {"rental": ("catalogue", "catalog"), "rental_approval": ("approvals", "rental"),
             "shelves": ("purchasing", "purchasing")}  # fmt: skip
    for name, (guide, depends) in names.items():
        module = tmp_path / "addons" / name
        module.mkdir(parents=True)
        code = BLOCK.findall((GUIDES / f"{guide}.md").read_text(encoding="utf-8"))[0]
        (module / "__init__.py").write_text(code)
        # what anybody does with rental orders is left out of the guides
        (module / "security").mkdir()
        (module / "security" / "sys.access.csv").write_text("\n".join([
            "id,name,model,group_id,operations,domain",
            *([f"access_{model},Rental,rental.{model},base.group_user,crud,"
               for model in ("order", "order.line")] if name == "rental" else []),
        ]))  # fmt: skip
        needs = [depends, *(["approvals"] if name == "rental_approval" else [])]
        (module / "__manifest__.py").write_text(repr(
            {"name": name, "version": "1.0.0", "license": "Apache-2.0", "depends": needs,
             "data": ["security/sys.access.csv"]}
        ))  # fmt: skip
    try:
        with (
            install_modules("rental_approval", "shelves",
                            addons_path=[tmp_path / "addons"]) as registry,
            registry.cursor() as cr,
        ):  # fmt: skip
            env = Environment(cr, 1, {}, su=True)
            boss, anna = env["auth.user"].create([
                {"name": name, "login": name,
                 "group_ids": [Command.set([env.ref("base.group_user").id])]}
                for name in ("Max", "Anna")
            ])  # fmt: skip
            env["approval.rule"].create({
                "name": "Over 100", "model": "rental.order", "amount_from": 100,
                "user_ids": [Command.set([boss.id])],
            })  # fmt: skip
            contact = env["contact.contact"].create({"name": "Alice"})
            small, large = env["rental.order"].create([
                {"contact_id": contact.id,
                 "line_ids": [Command.create({"description": "A drill", "price": price})]}
                for price in (50, 500)
            ])  # fmt: skip
            (small | large).with_user(anna).action_confirm()
            assert (small.confirmed, large.confirmed) == (True, False)
            request = env["approval.request"].search([("res_model", "=", "rental.order")])
            request.with_user(boss).action_approve()
            assert large.confirmed

            order = env["purchasing.order"].create({"contact_id": contact.id, "line_ids": [
                Command.create({"description": "A drill", "price": 5})]})  # fmt: skip
            order.action_order()
            order.action_receive_all()
            said = env["mail.message"].search(
                [("res_model", "=", "purchasing.order"), ("res_id", "=", order.id)]
            )
            assert any("on the shelf" in (body or "") for body in said.mapped("body"))
            cr.rollback()
    finally:
        modora.addons.__path__[:] = path  # type: ignore[index]
        forget_addons(list(names))
