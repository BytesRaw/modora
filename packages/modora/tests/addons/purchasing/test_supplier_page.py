# SPDX-License-Identifier: Apache-2.0
"""Suppliers answer and confirm behind their private link, and what they are sent."""

from __future__ import annotations

import re
from datetime import timedelta

import pytest
from starlette.testclient import TestClient

from modora.config import Config
from modora.exceptions import UserError
from modora.http import Server, StaticDatabases
from modora.modules import Registries
from modora.orm import Command, Environment, fields


@pytest.fixture(scope="module")
def site(install_modules):
    """A served database of its own, as requests commit: ``(client, registry)``."""
    with install_modules("purchasing", with_demo=False) as registry:
        registries = Registries(data_dir=registry.data_dir)
        server = Server(Config.load({}, environ={}), registries=registries,
                        databases=StaticDatabases({"site": registry.database}))  # fmt: skip
        try:
            with TestClient(server.app()) as client:
                yield client, registry
        finally:
            registries.close()


@pytest.fixture(scope="module")
def env(site):
    cr = site[1].cursor()
    try:
        yield Environment(cr, 1, {"lang": "en_US"}, su=True)
    finally:
        cr.close()


@pytest.fixture(scope="module")
def order(env):
    """A request of two lines, as a supplier got it."""
    none = [Command.set([])]
    paper, toner = env["catalog.product"].create([
        {"name": "Paper <A4>", "cost": 4, "purchase_tax_ids": none},
        {"name": "Toner", "cost": 60, "purchase_tax_ids": none},
    ])  # fmt: skip
    supplier = env["contact.contact"].create({"name": "North Paper", "email": "n@example.com"})
    buyer = env["auth.user"].create(
        {
            "name": "Bea",
            "login": "bea",
            "email": "bea@example.com",
            "group_ids": [Command.set([env.ref("purchasing.group_own").id])],
        }
    )
    return env["purchasing.order"].create({"contact_id": supplier.id, "user_id": buyer.id, "line_ids": [
        Command.create({"product_id": paper.id, "quantity": 100}),
        Command.create({"product_id": toner.id, "quantity": 2}),
    ]})  # fmt: skip


@pytest.fixture(scope="module")
def path(env, order):
    order.action_mark_asked()
    _link, address = order._link_issue(order.contact_id)
    env.cr.commit()
    return "/link/" + address.partition("/link/")[2]


def shown(page: str) -> str:
    found = re.search(r'name="shown" value="(\w+)"', page)
    return found[1] if found else ""


def look(env) -> None:
    """See what requests committed since."""
    env.cr.commit()
    env.invalidate_all()


def test_a_supplier_answers_changes_and_confirms(site, env, order, path):
    client = site[0]
    page = client.get(path).text
    assert "Paper &lt;A4&gt;" in page and "100 Piece" in page
    assert "$4.00" not in page and 'value="4' not in page, "what we expect to pay is not shown"
    first, second = order.line_ids.ids
    answer = {"action": "answer", "shown": shown(page), f"price_{first}": "4.75",
              f"days_{first}": "12", f"remark_{first}": "FSC paper", f"none_{second}": "1",
              "reference": "Q-88"}  # fmt: skip

    for wrong, text in (({f"price_{first}": ""}, "write your price"),
                        ({f"price_{first}": "-1"}, "is not a number"),
                        ({f"price_{first}": "1e99"}, "is not a number"),
                        ({f"days_{first}": "nan"}, "is not a number"),
                        ({"shown": "x"}, "changed in the meantime"),
                        ({"action": "confirm", "day": "2030-01-01"}, "changed in the meantime")):  # fmt: skip
        refused = client.post(path, data={**answer, **wrong})
        assert refused.status_code == 422 and text in refused.text, wrong
    assert "FSC paper" in client.post(path, data={**answer, f"price_{first}": "x"}).text

    env["auth.throttle"].search([]).unlink()  # so many tries at once are slowed down
    env.cr.commit()
    page = client.post(path, data=answer).text
    look(env)
    assert "we have your answer" in page
    assert order.state == "answered" and order.supplier_reference == "Q-88"
    assert order.line_ids.mapped("price") == [4.75, 0]
    assert order.line_ids.mapped("no_offer") == [False, True]
    assert (order.line_ids[0].days, order.line_ids[0].remark) == (12, "FSC paper")
    assert order.total == 475
    told = env["mail.inbox"].search([("user_id", "=", order.user_id.id)], order="id desc", limit=1)
    assert told.res_id == order.id

    client.post(path, data={**answer, f"price_{first}": "4.5"})
    look(env)
    assert order.total == 450, "they may change it until it is ordered"
    order.action_order()
    env.cr.commit()
    assert "changed in the meantime" in client.post(path, data=answer).text
    page = client.get(path).text
    assert "$450.00" in page and "Toner" not in page
    day = fields.Date.today(order) + timedelta(9)
    confirm = {"action": "confirm", "shown": shown(page), "day": str(day), "reference": "N-1"}
    for wrong in ("", "2001-01-01", "tomorrow"):
        assert client.post(path, data={**confirm, "day": wrong}).status_code == 422
    assert "expecting it" in client.post(path, data=confirm).text
    look(env)
    assert order.expected_date == day and order.supplier_reference == "N-1"
    assert client.get(path + "/document").headers["content-type"] == "application/pdf"


def test_a_request_goes_to_every_supplier_in_their_language(env, order):
    arabic = env["sys.lang"].with_context(active_test=False).search([("code", "like", "ar%")],
                                                                           limit=1)  # fmt: skip
    suppliers = env["contact.contact"].create([
        {"name": "One", "email": "one@example.com"},
        {"name": "Two", "email": "two@example.com", "lang_id": arabic.id},
        {"name": "Three"},
    ])  # fmt: skip
    request = env["purchasing.request"].create({
        "supplier_ids": [Command.set(suppliers.ids)],
        "line_ids": [Command.create({"product_id": order.line_ids[0].product_id.id, "quantity": 5})],
    })  # fmt: skip
    action = request.action_ask()
    wizard = env["purchasing.send"].with_context(**action["context"]).create({})
    assert wizard.many and len(wizard.order_ids) == 3
    with pytest.raises(UserError, match="Three has no email address"):
        wizard.action_send()
    suppliers[2].email = "three@example.com"
    wizard.action_send()
    assert set(request.order_ids.mapped("state")) == {"asked"}
    messages = env["mail.message"].search([("res_model", "=", "purchasing.order"),
                                           ("res_id", "in", request.order_ids.ids),
                                           ("message_type", "=", "email")])  # fmt: skip
    assert len(messages) == 3 and len(messages.mapped("attachment_ids")) == 3
    assert all("/link/" in message.body for message in messages)
    links = env["mail.link"].search([("res_id", "in", request.order_ids.ids),
                                     ("res_model", "=", "purchasing.order")])  # fmt: skip
    assert links.mapped("contact_id") == suppliers
    with pytest.raises(UserError, match="asked already"):
        request.action_ask()
