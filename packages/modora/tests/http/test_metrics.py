# SPDX-License-Identifier: Apache-2.0
"""P20.2: ``/web/metrics`` of a server (the sums over processes: tests/cli/test_metrics.py)."""

from __future__ import annotations

import re
import time
from contextlib import suppress

import pytest
from starlette.testclient import TestClient

from modora.config import Config
from modora.db.errors import PoolFull
from modora.http import Server, StaticDatabases
from modora.modules import Registries

TOKEN = "let-me-read"


@pytest.fixture
def counting(databases, http_addons):
    """A server that counts, on database ``one``."""
    registry = databases["one"]
    config = Config.load(
        {"addons_path": [str(http_addons)], "data_dir": str(registry.data_dir),
         "metrics_token": TOKEN}, environ={},
    )  # fmt: skip
    registries = Registries(addons_path=[http_addons], data_dir=registry.data_dir)
    server = Server(
        config, databases=StaticDatabases({"one": registry.database}, default="one"),
        registries=registries,
    )  # fmt: skip
    yield server
    registries.close()


@pytest.fixture
def measured(counting):
    with TestClient(counting.app()) as client:
        yield client


def read(client) -> dict[str, float]:
    response = client.get("/web/metrics", headers={"Authorization": f"Bearer {TOKEN}"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain; version=0.0.4")
    lines = [line for line in response.text.splitlines() if not line.startswith("#")]
    return {name: float(value) for name, value in (line.rsplit(" ", 1) for line in lines)}


def test_off_by_default_and_protected(client, measured):
    assert client.get("/web/metrics").status_code == 404
    for headers in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": TOKEN}):
        response = measured.get("/web/metrics", headers=headers)
        assert response.status_code == 401 and "modora_" not in response.text


def test_what_is_counted(measured, login, rpc, env):
    login(measured)
    for _ in range(3):
        rpc(measured, "web.order", "search_count", args=[[["name", "=", "Private Name"]]])
    measured.get("/shop/hello/Someone")
    measured.get("/no/such/Private-Path")
    env["auth.user"].with_delay(queue="metered").search([])
    env["auth.user"].with_delay(queue="metered", eta=3600).search([])
    env.cr.commit()
    numbers = read(measured)
    route = 'route="/rpc/{model}/{method}"'
    assert numbers[f'modora_http_requests_total{{method="POST",{route},status="200"}}'] == 3
    assert numbers[f"modora_http_request_seconds_count{{{route}}}"] == 3
    assert numbers[f"modora_http_queries_total{{{route}}}"] >= 6
    assert numbers['modora_http_requests_total{method="GET",route="",status="404"}'] == 1
    assert numbers['modora_jobs{queue="metered",state="waiting"}'] == 1
    assert numbers['modora_jobs{queue="metered",state="scheduled"}'] == 1
    assert numbers["modora_db_connections_limit"] == 15
    assert any(name.startswith("modora_info") for name in numbers)
    # nothing of records, users or databases is in a label
    labels = " ".join(numbers)
    for word in ("Private", "Someone", "demo", "web.order", "one"):
        assert not re.search(rf'"[^"]*\b{re.escape(word)}\b[^"]*"', labels), word


def test_live_connections_and_waits(measured, login, databases, monkeypatch):
    login(measured)
    with measured.websocket_connect("/websocket") as ws:
        ws.send_json({"subscribe": ["broadcast"]})
        assert ws.receive_json()["event"] == "subscribed"
        assert read(measured)["modora_live_connections"] == 1
    database = databases["one"].database
    # PostgreSQL: the listener for live connections gives its own back a moment later
    deadline = time.monotonic() + 10
    while database.engine.pool.checkedout():
        assert time.monotonic() < deadline, "a connection is still in use"
        time.sleep(0.01)
    monkeypatch.setattr(database.engine.pool, "_timeout", 0.1)
    taken = []
    with suppress(PoolFull):
        while True:
            taken.append(database.connect())
    try:
        assert measured.post("/rpc/web.order/search_count", json={"args": [[]]}).status_code == 503
    finally:
        for connection in taken:
            connection.close()
    numbers = read(measured)
    assert numbers["modora_live_connections"] == 0
    assert numbers["modora_db_connection_waits_total"] >= 1
    assert numbers["modora_db_connection_refused_total"] >= 1
    assert numbers["modora_db_connection_wait_seconds_total"] >= 0.1


def test_measuring_costs_little(counting, measured, login, rpc):
    """Less than 2% of a small request."""
    login(measured)

    def fastest(work, times):
        best = 1e9
        for _ in range(times):
            started = time.perf_counter()
            work()
            best = min(best, time.perf_counter() - started)
        return best

    metrics = counting.metrics

    def measure():  # what one request adds
        for _ in range(100):
            metrics.serves("one")
            metrics.add("modora_db_connections")
            metrics.add("modora_db_connections", value=-1)
            metrics.request("POST", "/rpc/{model}/{method}", 200, 0.004, 3)

    request = fastest(lambda: rpc(measured, "web.order", "search_count", args=[[]]), 30)
    assert fastest(measure, 30) / 100 < 0.02 * request
