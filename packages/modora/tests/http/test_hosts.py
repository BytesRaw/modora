# SPDX-License-Identifier: Apache-2.0
"""P25.2: a host name leads to its database and to nothing else."""

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from modora.config import Config
from modora.http import Server, StaticDatabases


@pytest.fixture
def serve(databases, http_addons):
    """``serve(hosts, **options)``: a client of a server with these hosts."""
    opened = []

    def make(hosts=None, **options):
        catalogue = StaticDatabases(
            {n: r.database for n, r in databases.items()}, default="one", hosts=hosts
        )
        config = Config.load({"addons_path": [str(http_addons)], **options}, environ={})
        server = Server(config, databases=catalogue)
        client = TestClient(server.app()).__enter__()
        opened.append((server, client))
        return client

    yield make
    for server, client in opened:
        client.__exit__(None, None, None)
        server.registries.close()


def _get(client, host, path="/shop/hello/a", **headers):
    return client.get(path, headers={"Host": host, **headers})


def test_a_host_leads_to_its_database(serve):
    client = serve({"one.example": "one", "two.example": "two", "www.two.example": "two"})
    assert "extended" not in _get(client, "one.example").json()
    for host in ("two.example", "www.two.example", "TWO.example:8069", "two.example."):
        assert _get(client, host).json()["extended"] is True
        assert _get(client, host, "/web/database/list").json() == ["two"]


def test_nothing_leads_out_of_a_hosts_database(serve):
    client = serve({"one.example": "one", "two.example": "two"})
    assert _get(client, "one.example", "/shop/hello/a?db=two").status_code == 404
    header = {"X-Modora-Database": "two"}
    assert _get(client, "one.example", **header).status_code == 404
    client.cookies.set("modora_db", "two")
    assert "extended" not in _get(client, "one.example").json()
    forwarded = {"X-Forwarded-Host": "two.example"}  # believed only behind a proxy
    assert "extended" not in _get(client, "one.example", **forwarded).json()


def test_an_unknown_host_gets_nothing(serve):
    client = serve({"one.example": "one"})
    for path in ("/", "/web", "/web/login", "/shop/hello/a", "/shop/hello/a?db=one",
                 "/web/database/list", "/web/session/info"):  # fmt: skip
        response = _get(client, "other.example", path)
        assert response.status_code == 404, path
        assert "Nothing is served at this address" in response.text, path
        assert "two" not in response.text
    assert _get(client, "other.example", "/web/health").status_code == 200
    assert _get(client, "10.0.0.7:8069", "/web/ready").status_code == 200  # a load balancer
    with pytest.raises(WebSocketDisconnect) as closed, client.websocket_connect(
        "/websocket", headers={"Host": "other.example"}
    ) as ws:  # fmt: skip
        ws.receive_json()
    assert closed.value.code == 4404


def test_a_host_whose_database_is_gone(serve):
    client = serve({"one.example": "one", "old.example": "dropped"})
    assert _get(client, "old.example").status_code == 404
    assert _get(client, "old.example", "/web/database/host?domain=old.example").status_code == 404


def test_listed_hosts_beside_a_filter_by_host(serve):
    client = serve({"shop.example": "two"}, dbfilter="^%d$")
    assert _get(client, "shop.example").json()["extended"] is True
    assert _get(client, "one.modora.example").status_code == 200  # by its first label
    assert _get(client, "three.modora.example").status_code == 404


def test_a_proxy_asks_for_hosts(serve):
    def known(client, domain):
        return _get(client, "127.0.0.1", f"/web/database/host?domain={domain}").status_code == 200

    client = serve({"one.example": "one"})
    assert known(client, "one.example")
    assert known(client, "ONE.example")
    assert not known(client, "other.example")
    assert not known(client, "")
    assert not known(client, "https://one.example")
    assert not known(serve(), "one.example")  # any host is served: no reason for a certificate
    assert known(serve(dbfilter="^%h$"), "one")
    # by the first label alone, anybody's domain would do
    assert not known(serve(dbfilter="^%d$"), "one.attacker.example")


def test_an_idle_database_is_unloaded(databases, http_addons):
    """P25.3: its memory and connections are given back, unless somebody has a page open."""
    catalogue = StaticDatabases({n: r.database for n, r in databases.items()}, default="one")
    config = Config.load({"addons_path": [str(http_addons)], "metrics_token": "t"}, environ={})
    server = Server(config, databases=catalogue)

    def limit(client):
        shown = client.get("/web/metrics", headers={"Authorization": "Bearer t"}).text
        return next(line for line in shown.splitlines()
                    if line.startswith("modora_db_connections_limit "))  # fmt: skip

    one, two = (databases[name].database for name in ("one", "two"))
    with TestClient(server.app()) as client:
        assert client.get("/shop/hello/a").status_code == 200
        before = limit(client)
        assert client.get("/shop/hello/a?db=two").status_code == 200
        assert limit(client) != before
        assert server.unload_idle(3600) == []
        subscription = server.bus.get(server.registry("one").database).subscribe([], print)
        assert client.get("/shop/hello/a?db=two").status_code == 200  # the one used last stays
        assert server.unload_idle(0) == []
        subscription.close()
        assert client.get("/shop/hello/a?db=two").status_code == 200
        assert server.unload_idle(0) == ["one"]
        assert server.registries.peek(one) is None
        assert server.registries.peek(two) is not None
        assert limit(client) == before
        assert client.get("/shop/hello/a").status_code == 200  # back when it is asked for
        assert server.unload_idle(0) == ["two"]
