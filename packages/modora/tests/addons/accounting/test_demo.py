# SPDX-License-Identifier: Apache-2.0
"""The demo data: half a year of entries that balance, and an archive of them that loads."""

from __future__ import annotations

import pytest

from modora.exceptions import UserError
from modora.modules import Loader
from modora.modules.archive import dump, load
from modora.orm import Environment
from modora.orm.guards import _present


@pytest.fixture(scope="module")
def demo(install_modules):
    with install_modules("accounting", with_demo=True) as registry:
        yield registry


@pytest.fixture
def env(demo):
    with demo.cursor() as cr:
        user = Environment(cr, 1, {}, su=True).ref("base.user_demo")
        yield Environment(cr, user.id, {"lang": "en_US"})
        cr.rollback()


def test_the_books_balance(env):
    entries = env["accounting.entry"]
    posted = entries.search([("state", "=", "posted")])
    assert len(posted) == 42 and entries.search_count([("state", "=", "draft")]) == 1
    assert not posted.filtered("difference")
    balances = {row["code"]: row["balance"] for row in env["accounting.account"].balances()}
    assert abs(sum(balances.values())) < 0.005
    assert balances["1200"] > 0 and balances["1400"] > 0 and balances["2000"] < 0
    assert env.ref("accounting.entry_twice").reversed_by_ids
    # each payment settles its invoice, one of them with a difference of the exchange
    assert env["accounting.match"].search_count([]) == 11
    lines = env["accounting.entry.line"].search([("is_open", "=", True)])
    assert sorted(lines.mapped("entry_id.memo")) == [
        "Goods and services", "Goods from Cedar & Stone", "Plans and drawings"]  # fmt: skip
    env["accounting.check"].sudo()._cron_check()
    assert set(env["accounting.check"].search([]).mapped("state")) == {"fine"}


def test_an_archive_keeps_the_entries_and_their_guards(demo, database, tmp_path):
    source, target = Loader(demo.database, data_dir=demo.data_dir), None
    dump(source, tmp_path / "books.zip")
    target = Loader(database, data_dir=tmp_path / "files")
    restored = load(target, tmp_path / "books.zip")
    with restored.environment() as env:
        checks = env["accounting.check"]
        checks._cron_check()
        assert set(checks.search([], limit=4).mapped("state")) == {"fine"}
        entry = env["accounting.entry"].search([("state", "=", "posted")], limit=1)
        with pytest.raises(UserError, match="does not change"), env.cr.savepoint():
            entry._write_each([{"memo": "Other"}])
        again = entry.copy()
        again.action_post()
        assert again.state == "posted"


def test_the_app_can_be_uninstalled(database, tmp_path):
    """Posted entries go with their tables, and nothing of the guards is left."""
    loader = Loader(database, data_dir=tmp_path)
    loader.init(["accounting"], with_demo=True)
    with loader.uninstall(["accounting"]).cursor() as cr:
        assert not _present(cr)
        contact = Environment(cr, 1, {}, su=True)["contact.contact"].search([], limit=1)
        contact.name = "Somebody"
