# SPDX-License-Identifier: Apache-2.0
"""PLAN P8.3 (M3) through the API: create an order, confirm it, print it, and have a job
worker send the confirmation email with the PDF, using only HTTP calls (``/rpc``,
``/report``) like an external program would."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from starlette.testclient import TestClient

from modora.config import Config
from modora.http import Server, StaticDatabases
from modora.jobs import JobRunner
from modora.modules import Registries
from modora.orm import Registry
from modora.tests.smtp import SmtpSink


@pytest.fixture(scope="module")
def registry(install_modules) -> Iterator[Registry]:
    with install_modules("shop", with_demo=True) as registry:
        with registry.environment() as env:
            env.ref("base.user_admin").write({"password": "admin-pw"})
        yield registry


@pytest.fixture
def stack(registry) -> Iterator[tuple[TestClient, JobRunner]]:
    registries = Registries(data_dir=registry.data_dir)
    server = Server(
        Config.load({}, environ={}),
        databases=StaticDatabases({"shop": registry.database}),
        registries=registries,
    )
    runner = JobRunner(registries, [registry.database], queues=["mail"])
    with TestClient(server.app(), headers={"X-Modora-Database": "shop"}) as client:
        yield client, runner
    registries.close()


def rpc(client: TestClient, model: str, method: str, **body):
    response = client.post(f"/rpc/{model}/{method}", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def test_order_confirm_pdf_email_over_rpc(stack, registry):
    client, runner = stack
    with SmtpSink() as sink:
        with registry.environment() as env:
            sink.configure(env)
            alice = env.ref("contact.person_alice")
            alice_id, alice_email = alice.id, alice.email
            key = env["sys.api_key"]._generate(env.ref("base.user_admin").id, "M3")
        client.headers["Authorization"] = f"Bearer {key}"

        order_id = rpc(client, "shop.order", "create", args=[{
            "customer_id": alice_id,
            "line_ids": [["create", 0, {"product": "Pen", "quantity": 3, "price": 2.5}],
                         ["create", 0, {"product": "Ink", "quantity": 1, "price": 4}]],
        }])  # fmt: skip
        order_id = order_id[0] if isinstance(order_id, list) else order_id
        [order] = rpc(client, "shop.order", "read", ids=[order_id],
                      args=[["name", "state", "amount_total"]])  # fmt: skip
        assert order["state"] == "draft" and order["amount_total"] == 11.5
        assert order["name"].startswith("SO")

        assert rpc(client, "shop.order", "action_confirm", ids=[order_id]) is True
        [confirmed] = rpc(client, "shop.order", "read", ids=[order_id], args=[["state"]])
        assert confirmed["state"] == "confirmed"

        pdf = client.get(f"/report/pdf/shop.report_order/{order_id}")
        assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")

        # a job worker renders the email with the PDF, queues it, then sends it
        assert runner.run_pending(limit=1) == 1
        chatter = rpc(client, "shop.order", "message_fetch", ids=[order_id])
        [email] = [m for m in chatter["messages"] if m["message_type"] == "email"]
        assert email["email_state"] == "outgoing"  # queued, not sent yet
        assert [a["name"] for a in email["attachments"]] == [f"Order-{order['name']}.pdf"]
        assert not sink.received

        # a job worker sends it
        assert runner.run_pending() >= 1
        assert sink.wait(1)
        chatter = rpc(client, "shop.order", "message_fetch", ids=[order_id])
        [email] = [m for m in chatter["messages"] if m["message_type"] == "email"]
        assert email["email_state"] == "sent"
        jobs = rpc(client, "sys.job", "search_read",
                   kwargs={"domain": [["model", "=", "mail.message"]], "fields": ["state"]})  # fmt: skip
        assert jobs and {job["state"] for job in jobs} == {"done"}

    received = sink.received[0]
    assert received.recipients == [alice_email]
    assert received.message["Subject"] == f"Order {order['name']} confirmed"
    [attachment] = list(received.message.iter_attachments())
    assert attachment.get_filename() == f"Order-{order['name']}.pdf"
    assert attachment.get_content().startswith(b"%PDF")


def test_records_open_in_the_list_not_the_dashboard(registry):
    """The Overview of the shop is an action on orders too, made before the list."""
    with registry.environment() as env:
        dashboard, orders = env.ref("shop.action_dashboard"), env.ref("shop.action_orders")
        assert dashboard.id < orders.id
        assert env["sys.action"]._main_action("shop.order") == orders
        (group,) = [
            g for g in env["sys.search"].find("SO0")["records"] if g["model"] == "shop.order"
        ]
        assert group["path"] == "shop-orders"
