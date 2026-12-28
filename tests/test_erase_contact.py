# SPDX-License-Identifier: Apache-2.0
"""PLAN P11.14: erasing a contact anonymises it everywhere it is referenced, in a constant
number of queries per referencing table; its data can be exported first."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
import sqlalchemy as sa
from starlette.testclient import TestClient

from modora.addons.base.models.sys_privacy import erase_personal_data, personal_data
from modora.config import Config
from modora.data import Command
from modora.exceptions import UserError
from modora.http import Server, StaticDatabases
from modora.modules import Registries
from modora.orm import Environment, Registry

TEXT_TYPES = ("char", "text", "html", "json")


@pytest.fixture(scope="module")
def registry(install_modules) -> Iterator[Registry]:
    with install_modules("shop", with_demo=True) as registry:
        yield registry


@pytest.fixture
def env(registry):
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {}, su=True)
    finally:
        cr.close()


def _person(env, tag: str, orders: int):
    fr = env.ref("locale.country_FR")
    contact = env["contact.contact"].create({
        "name": f"Josephine {tag} Baker", "email": f"josephine.{tag}@private.example",
        "phone": "06 12 34 56 78", "street": f"{tag} Rue Secrète", "city": "Paris",
        "country_id": fr.id, "tax_id": "FR40303265045", "comment": "Prefers mornings",
        "address_ids": [Command.create({"type": "delivery", "street": f"{tag} Allée Privée",
                                        "city": "Lyon"})],
        "bank_ids": [Command.create({"acc_number": "FR7630006000011234567890189"})],
    })  # fmt: skip
    found = env["shop.order"].create([{"customer_id": contact.id} for _ in range(orders)])
    order = found[0]
    message_id = order.message_post(
        body=f"Hello {contact.name}, we call {contact.phone}.",
        subject=f"Order for {contact.name}",
        message_type="note",
        recipient_ids=[contact.id],
    )
    env["mail.message"].browse(message_id).email_from = f"{contact.name} <{contact.email}>"
    order.message_subscribe([contact.id])
    env["sys.attachment"].create({"name": "id-card.txt", "res_model": "contact.contact",
                                  "res_id": contact.id, "content": b"scan"})  # fmt: skip
    env.flush_all()
    texts = [contact.name, contact.email, contact.phone, f"{tag} Rue Secrète",
             f"{tag} Allée Privée", "FR7630006000011234567890189"]  # fmt: skip
    return contact, found, texts


def _leftovers(env, texts):
    """``(table, column, text)`` for every text column of every table holding one of
    ``texts``, history excepted."""
    found = []
    for name, cls in env.registry.models.items():
        if cls._abstract or name in ("sys.audit",):
            continue
        table = env[name]._sa_table
        for fname, field in cls._fields.items():
            if field.type not in TEXT_TYPES or not field.store or fname not in table.c:
                continue
            column = table.c[fname]
            if isinstance(column.type, sa.JSON):  # Json and per-company fields
                column = sa.cast(column, sa.Text)
            for text in texts:
                if env.cr.execute(sa.select(sa.func.count()).where(column.contains(text))).scalar():
                    found.append((name, fname, text))
    return found


def test_export_then_erase_everywhere(env):
    contact, orders, texts = _person(env, "11", 3)
    data = personal_data(contact)
    assert data["values"]["email"] == "josephine.11@private.example"
    assert data["records"]["address_ids"][0]["street"] == "11 Allée Privée"
    assert data["records"]["bank_ids"][0]["acc_number"] == "FR7630006000011234567890189"
    models = {ref["model"] for ref in data["references"]}
    assert {"shop.order", "mail.message", "mail.follower", "sys.attachment"} <= models
    assert _leftovers(env, texts)

    erase_personal_data(contact)
    assert not _leftovers(env, texts)
    assert contact.name == "Erased contact" and not contact.active and contact.erased
    assert not (contact.email or contact.phone or contact.street or contact.tax_id)
    assert not contact.address_ids and not contact.bank_ids
    assert orders.mapped("customer_id") == contact  # still their customer, anonymous
    message = env["mail.message"].search([("recipient_ids", "in", contact.id)])
    assert message and "[erased]" in message.body and "[erased]" in message.email_from
    assert not env["mail.follower"].search([("contact_id", "=", contact.id)])
    assert not env["sys.attachment"].search(
        [("res_model", "=", "contact.contact"), ("res_id", "=", contact.id)]
    )
    events = env["sys.audit"].search([("model", "=", "contact.contact"),
                                      ("res_id", "=", contact.id)]).mapped("event")  # fmt: skip
    assert {"export", "erase"} <= set(events)


def test_erasure_queries_do_not_grow_with_references(env):
    counts = []
    for tag, orders in (("21", 2), ("22", 200)):
        contact, _orders, _texts = _person(env, tag, orders)
        start = env.cr.query_count
        erase_personal_data(contact)
        env.flush_all()
        counts.append(env.cr.query_count - start)
    assert counts[0] == counts[1]


def test_contact_of_a_user_is_not_erased(env):
    contact = env["contact.contact"].create({"name": "Staff Member"})
    env.ref("base.user_admin").contact_id = contact
    with pytest.raises(UserError, match="belong to users"), env.cr.savepoint():
        erase_personal_data(contact)


def test_export_download(registry):
    with registry.environment() as env:
        contact = env["contact.contact"].create({"name": "Exported Person",
                                                 "email": "exported@private.example"})  # fmt: skip
        contact_id = contact.id
        action = contact.action_export_personal_data()
        key = env["sys.api_key"]._generate(env.ref("base.user_admin").id, "privacy")
    assert action == {"type": "url", "url": f"/web/personal-data/contact.contact/{contact_id}",
                      "target": "new"}  # fmt: skip
    registries = Registries(data_dir=registry.data_dir)
    server = Server(Config.load({}, environ={}),
                    databases=StaticDatabases({"shop": registry.database}),
                    registries=registries)  # fmt: skip
    headers = {"X-Modora-Database": "shop", "Authorization": f"Bearer {key}"}
    try:
        with TestClient(server.app(), headers=headers) as client:
            response = client.get(action["url"])
            assert response.status_code == 200, response.text
            assert "attachment" in response.headers["content-disposition"]
            assert response.json()["values"]["email"] == "exported@private.example"
            assert client.get("/web/personal-data/shop.order/1").status_code == 404
            assert client.get("/web/personal-data/contact.contact/999999").status_code == 404
    finally:
        registries.close()
