# SPDX-License-Identifier: Apache-2.0
"""Fixtures for CLI tests: throw-away databases (real databases on PostgreSQL), a data dir,
and a small ``shop`` addon in an addons folder."""

from __future__ import annotations

import sys
import textwrap
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from sqlalchemy.engine import make_url
from typer.testing import CliRunner, Result

import modora.addons
from modora.cli import app
from modora.db.manage import drop_database
from modora.modules.discovery import forget_addons

SHOP_FILES = {
    "__manifest__.py": """\
        {"name": "Shop", "version": "0.1.0", "depends": ["base"],
         "data": ["security/sys.access.csv"], "demo": ["demo/orders.py"]}
    """,
    "__init__.py": "from . import models\n",
    "models.py": """\
        from modora import fields, models


        class ShopOrder(models.Model):
            _name = "shop.order"
            _description = "Shop Order"

            name = fields.Char(required=True)
            state = fields.Selection(
                [("draft", "Draft"), ("confirmed", "Confirmed")], default="draft", required=True
            )
            document = fields.Binary(attachment=True)

            def action_confirm(self):
                self.write({"state": "confirmed"})
                return True
    """,
    "security/sys.access.csv": """\
        id,name,model,group_id,operations,domain
        access_order_user,Orders,shop.order,base.group_user,crud,
    """,
    "demo/orders.py": """\
        from modora.data import record

        RECORDS = [
            record(f"demo_order_{i}", "shop.order", name=f"SO{i}", document=f"PDF {i}".encode())
            for i in (1, 2, 3)
        ]
    """,
}

Invoke = Callable[..., Result]


@pytest.fixture
def addons_dir(tmp_path: Path) -> Iterator[Path]:
    folder = tmp_path / "addons"
    for relative, content in SHOP_FILES.items():
        target = folder / "shop" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(textwrap.dedent(content), encoding="utf-8")
    path = list(modora.addons.__path__)
    forget_addons(["shop"])
    yield folder
    modora.addons.__path__[:] = path  # type: ignore[index]
    forget_addons(["shop"])


@pytest.fixture
def cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Invoke:
    """Run ``modora`` in ``tmp_path`` with a data dir there; returns the result."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MODORA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("MODORA_LOG_LEVEL", "warning")
    runner = CliRunner()

    def invoke(*args: str, input: str | None = None, ok: bool = True) -> Result:
        result = runner.invoke(app, list(args), input=input)
        if ok:
            assert result.exit_code == 0, result.output + repr(result.exception)
            if result.exception and not isinstance(result.exception, SystemExit):
                raise result.exception
        return result

    return invoke


@pytest.fixture
def db_urls(db_kind: str, db_url: str, tmp_path: Path) -> Iterator[Callable[[str], str]]:
    """``db_urls("acme")``: the URL of a database that does not exist yet (dropped after the
    test). PostgreSQL databases are named ``modora_test_<random>_<name>``."""
    made: list[str] = []
    prefix = f"modora_test_{uuid.uuid4().hex[:8]}"

    def make(name: str) -> str:
        if db_kind == "pg":
            url = make_url(db_url).set(database=f"{prefix}_{name}")
            result = url.render_as_string(hide_password=False)
        else:
            result = f"sqlite:///{(tmp_path / f'{name}.db').as_posix()}"
        made.append(result)
        return result

    yield make
    if db_kind == "pg":
        for url in made:
            drop_database(url)


@pytest.fixture(autouse=True)
def _no_web_build(monkeypatch: pytest.MonkeyPatch) -> None:
    """``modora run`` in tests never builds the web client of this checkout."""
    from modora.cli import webclient

    monkeypatch.setattr(webclient, "checkout_frontend", lambda package_dir=None: None)


@pytest.fixture(autouse=True)
def _restore_stdin() -> Iterator[None]:
    stdin = sys.stdin
    yield
    sys.stdin = stdin
