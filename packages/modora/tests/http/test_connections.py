# SPDX-License-Identifier: Apache-2.0
"""P20.3: calls to other services hold no database connection, and a full pool answers fast."""

from __future__ import annotations

import sysconfig
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from importlib import import_module
from typing import Any

import anyio
import pytest

from modora.db import Database
from modora.db.errors import PoolFull

WAITING = 40


def take_all(database: Database) -> list[Any]:
    """Every free connection of ``database``'s pool, to be closed by the caller."""
    taken: list[Any] = []
    with suppress(PoolFull):
        while True:
            taken.append(database.connect())
    return taken


@pytest.fixture
def service(server):
    """The slow service of ``/shop/service``: it answers when ``answers`` is set."""
    state = import_module("modora.addons.webshop.controllers").SERVICE
    state["answers"].clear()
    yield state
    state["answers"].set()


def _wait_for(state, count):
    deadline = time.monotonic() + 15
    while state["waiting"] < count:
        assert time.monotonic() < deadline, f"only {state['waiting']} calls wait"
        time.sleep(0.01)


def test_a_waiting_call_gives_back_its_connection_and_thread(
    client, login, rpc, server, databases, monkeypatch, service
):
    login(client)
    rpc(client, "web.order", "search_count", args=[[]])
    database = databases["one"].database
    monkeypatch.setattr(database.engine.pool, "_timeout", 0.5)
    monkeypatch.setattr(server, "_threads", anyio.CapacityLimiter(1))
    taken = take_all(database)
    taken.pop().close()  # one connection and one thread for all requests
    try:
        with ThreadPoolExecutor(1) as pool:
            call = pool.submit(client.post, "/shop/service", json={"name": "the only one"})
            try:
                _wait_for(service, 1)
                rpc(client, "web.order", "search_count", args=[[]])
                assert service["waiting"] == 1  # it has no answer yet
            finally:
                service["answers"].set()
            assert call.result().status_code == 200
    finally:
        for connection in taken:
            connection.close()


@pytest.mark.skipif(
    bool(sysconfig.get_config_var("Py_GIL_DISABLED")),
    reason="40 threads that wrap functions (the test client does) take 300 times as long on 3.14t",
)
def test_a_list_opens_while_40_calls_wait_for_a_service(client, login, rpc, env, service):
    login(client)
    arguments = {"kwargs": {"domain": [], "fields": ["name"], "limit": 80}}
    rpc(client, "web.order", "search_read", **arguments)
    with ThreadPoolExecutor(WAITING) as pool:
        calls = [
            pool.submit(client.post, "/shop/service", json={"name": f"call-{n}"})
            for n in range(WAITING)
        ]
        try:
            _wait_for(service, WAITING)
            started = time.monotonic()
            for _ in range(3):
                rpc(client, "web.order", "search_read", **arguments)
            elapsed = time.monotonic() - started
            assert service["waiting"] == WAITING  # none has its answer yet
        finally:
            service["answers"].set()
        answers = [call.result() for call in calls]
    assert elapsed < 2  # not after the calls, and not one connection after the other
    assert {answer.status_code for answer in answers} == {200}
    env.invalidate_all()
    orders = env["web.order"].browse([answer.json() for answer in answers])
    assert set(orders.mapped("notes")) == {"answered: True"}


def test_threads_are_given_back(client, login, server, service):
    login(client)
    service["answers"].set()
    assert client.post("/shop/service", json={"name": "one"}).status_code == 200
    from modora.http.server import THREADS

    assert server._threads.total_tokens == THREADS


def test_what_was_committed_before_a_call_is_not_done_twice(client, login, env, service):
    login(client)
    service["answers"].set()
    response = client.post("/shop/service", json={"name": "only once", "conflict": True})
    assert response.status_code == 409
    env.invalidate_all()
    order = env["web.order"].search([("name", "=", "only once")])
    assert len(order) == 1 and not order.notes  # the second part was rolled back


def test_a_full_pool_answers_503_quickly(client, login, databases, monkeypatch):
    login(client)
    database = databases["one"].database
    monkeypatch.setattr(database.engine.pool, "_timeout", 0.2)
    taken = take_all(database)
    try:
        started = time.monotonic()
        response = client.post("/rpc/web.order/search_count", json={"args": [[]]})
        assert time.monotonic() - started < 2
    finally:
        for connection in taken:
            connection.close()
    assert response.status_code == 503
    assert response.headers["retry-after"] == "2"
    assert response.json()["error"]["type"] == "ServiceUnavailable"
    assert client.post("/rpc/web.order/search_count", json={"args": [[]]}).status_code == 200
