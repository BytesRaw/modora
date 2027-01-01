# SPDX-License-Identifier: Apache-2.0
"""The example of the guide: a module that books the takings of a day."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import modora.addons
from modora.modules.discovery import forget_addons
from modora.orm import Environment

from .conftest import make_books

GUIDE = Path(__file__).parents[5] / "docs/guide/accounting.md"

pytestmark = pytest.mark.skipif(not GUIDE.exists(), reason="needs the repository's docs folder")


def test_the_example(install_modules, tmp_path):
    path = list(modora.addons.__path__)
    module = tmp_path / "addons" / "till"
    (module / "security").mkdir(parents=True)
    [code] = re.findall(r"^```python\n(.*?)^```$", GUIDE.read_text("utf-8"), re.M | re.S)
    (module / "__init__.py").write_text(code, encoding="utf-8")
    (module / "security" / "sys.access.csv").write_text(
        "id,name,model,group_id,operations,domain\n"
        "access_takings,Takings,till.takings,base.group_user,crud,\n"
    )
    (module / "__manifest__.py").write_text(repr(
        {"name": "Till", "version": "1.0.0", "license": "Apache-2.0", "depends": ["accounting"],
         "data": ["security/sys.access.csv"]}
    ))  # fmt: skip
    try:
        with (
            install_modules("till", addons_path=[tmp_path / "addons"]) as registry,
            registry.cursor() as cr,
        ):
            env = Environment(cr, 1, {}, su=True)
            books = make_books(env)
            days = env["till.takings"].create([
                {"date": day, "amount": amount, "till_id": books.bank.id,
                 "income_id": books.sales.id, "journal_id": books.general.id}
                for day, amount in (("2027-05-01", 310), ("2027-05-02", 275.5))
            ])  # fmt: skip
            days.action_book()
            days.action_book()  # once is enough
            assert days.mapped("entry_id.number") == ["GEN/2027/00001", "GEN/2027/00002"]
            assert books.bank.balance == 585.5
    finally:
        modora.addons.__path__[:] = path  # type: ignore[index]
        forget_addons(["till"])
