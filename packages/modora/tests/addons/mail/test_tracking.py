# SPDX-License-Identifier: Apache-2.0
"""P11.1: change tracking. ``tracking=True`` fields log one message per record and flush."""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

import modora.addons
from modora.modules.discovery import forget_addons
from modora.orm import Environment
from modora.tests import assert_query_count

ADDON = {
    "__manifest__.py": """\
        {"name": "Tracking test", "version": "0.1.0", "depends": ["mail"],
         "data": ["security/sys.access.csv"]}
    """,
    "__init__.py": "from . import models\n",
    "models.py": """\
        from modora import fields, models

        STAGES = [("new", "New"), ("won", "Won"), ("lost", "Lost")]


        class Deal(models.Model):
            _name = "trk.deal"
            _inherit = ["mail.thread"]
            _description = "Deal"

            name = fields.Char(required=True, tracking=True)
            stage = fields.Selection(STAGES, default="new", tracking=True)
            contact_id = fields.Many2one("contact.contact", tracking=True)
            amount = fields.Float(digits=(16, 2), tracking=True)
            close_date = fields.Date(tracking=True)
            hot = fields.Boolean(tracking=True)
            margin = fields.Float(tracking=True, groups="base.group_admin")
            note = fields.Text()
    """,
    "security/sys.access.csv": """\
        id,name,model,group_id,operations,domain
        access_deal_user,Deals,trk.deal,base.group_user,crud,
    """,
}


@pytest.fixture(scope="module")
def addons(tmp_path_factory):
    folder: Path = tmp_path_factory.mktemp("tracking_addons")
    for relative, content in ADDON.items():
        target = folder / "trackingtest" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(textwrap.dedent(content), encoding="utf-8")
    path = list(modora.addons.__path__)
    yield folder
    modora.addons.__path__[:] = path  # type: ignore[index]
    forget_addons(["trackingtest"])


@pytest.fixture(scope="module")
def registry(install_modules, addons):
    with install_modules("trackingtest", with_demo=True, addons_path=[addons]) as registry:
        yield registry


@pytest.fixture
def env(registry):
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {"lang": "en_US"}, su=True)
    finally:
        cr.close()


def _changes(env, deal):
    messages = env["mail.message"].search(
        [("res_model", "=", "trk.deal"), ("res_id", "=", deal.id),
         ("message_type", "=", "notification")]
    )  # fmt: skip
    return messages, messages.mapped("change_ids")


def test_write_logs_one_message_per_flush(env):
    alice, bob = env.ref("contact.person_alice"), env.ref("contact.person_omar")
    deal = env["trk.deal"].create({"name": "Desks", "contact_id": alice.id, "amount": 100})
    env.flush_all()
    assert not _changes(env, deal)[0]  # creation is not a change

    admin = env.ref("base.user_admin")
    deal.with_user(admin).write({"stage": "won", "amount": 150})
    deal.write({"contact_id": bob.id, "close_date": "2026-12-01", "note": "untracked"})
    deal.write({"amount": 175})  # the same flush: first value → last value
    env.flush_all()
    messages, changes = _changes(env, deal)
    assert len(messages) == 1
    assert messages.author_id == admin  # whoever wrote first
    assert messages.record_name == "Desks"
    by_field = {change.field_name: change for change in changes}
    assert set(by_field) == {"stage", "amount", "contact_id", "close_date"}
    assert (by_field["stage"].old_char, by_field["stage"].new_char) == ("new", "won")
    assert (by_field["amount"].old_float, by_field["amount"].new_float) == (100, 175)
    contact = by_field["contact_id"]
    assert (contact.old_integer, contact.new_integer) == (alice.id, bob.id)
    assert contact.old_char == alice.display_name
    assert by_field["close_date"]._value("old") is None
    assert by_field["close_date"]._value("new") == "2026-12-01"

    # history is searchable by value
    won = env["mail.message.change"].search(
        [("res_model", "=", "trk.deal"), ("field_name", "=", "stage"), ("new_char", "=", "won")]
    )
    assert won.mapped("res_id") == [deal.id]

    # a value written back before the flush is no change
    deal.write({"hot": True})
    deal.write({"hot": False})
    env.flush_all()
    assert len(_changes(env, deal)[0]) == 1


def test_chatter_shows_changes(env):
    deal = env["trk.deal"].create({"name": "Chairs", "margin": 5})
    env.flush_all()
    deal.write({"stage": "lost", "hot": True, "margin": 7})
    env.flush_all()
    data = deal.message_fetch()
    (message,) = [m for m in data["messages"] if m["changes"]]
    changes = {change["field"]: change for change in message["changes"]}
    assert changes["stage"] == {"field": "stage", "label": "Stage", "type": "selection",
                                "old": "New", "new": "Lost"}  # fmt: skip
    assert changes["hot"]["old"] is False and changes["hot"]["new"] is True
    assert changes["margin"]["new"] == 7

    # a user who may not read a field does not see its changes
    demo = env.ref("base.user_demo")
    data = deal.with_user(demo).message_fetch()
    (message,) = [m for m in data["messages"] if m["changes"]]
    assert {change["field"] for change in message["changes"]} == {"stage", "hot"}


def test_rollback_logs_nothing(env):
    deal = env["trk.deal"].create({"name": "Lamps"})
    env.flush_all()
    with pytest.raises(RuntimeError), env.cr.savepoint():
        deal.write({"stage": "won"})
        raise RuntimeError
    env.flush_all()
    assert not _changes(env, deal)[0]


def test_tracking_needs_a_scalar_field():
    from modora.orm import fields

    field = fields.Many2many("contact.contact", tracking=True)
    with pytest.raises(TypeError, match="tracking=True"):
        field.setup_base(type("M", (), {"_name": "x.y"}), "tag_ids")  # type: ignore[arg-type]


@pytest.mark.parametrize("count", [1_000, 10_000])
def test_batch_write_logs_in_constant_queries(env, count):
    contact = env.ref("contact.person_alice")
    deals = env["trk.deal"].create([{"name": f"D{i}", "amount": i} for i in range(count)])
    env.flush_all()
    env.invalidate_all()
    deals = env["trk.deal"].browse(deals.ids)
    pages = count // 1000
    # the old values (1), then at flush: the update (1), which records exist (2: deals and
    # contacts), the contacts' names (2: people show their company), the messages (one insert
    # per page of 1,000 rows) and their changes (two per record)
    with assert_query_count(env, 6 + pages + 2 * pages):
        deals.write({"stage": "won", "contact_id": contact.id})
        env.flush_all()
    assert (
        env["mail.message.change"].search_count(
            [("res_model", "=", "trk.deal"), ("res_id", "in", deals.ids)]
        )
        == 2 * count
    )
