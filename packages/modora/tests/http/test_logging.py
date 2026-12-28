# SPDX-License-Identifier: Apache-2.0
"""Logging: one setup for the CLI and the worker processes, the request's database and user
on each line, refused and slow requests, and errors reported by the browser."""

from __future__ import annotations

import asyncio
import io
import logging
import sys

import pytest

from modora.config import Config, ConfigError
from modora.http.request import current_request
from modora.log import QUIET_LOGGERS, RequestContextFilter, StderrHandler, setup_logging


@pytest.fixture
def root_logging():
    """Restore the root logger's handlers and levels after the test."""
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    quiet = {name: logging.getLogger(name).level for name in QUIET_LOGGERS}
    yield root
    root.handlers[:] = handlers
    root.setLevel(level)
    for name, value in quiet.items():
        logging.getLogger(name).setLevel(value)


def test_setup_is_idempotent_and_quiets_chatty_libraries(root_logging, monkeypatch):
    stream = io.StringIO()
    monkeypatch.setattr(sys, "stderr", stream)
    setup_logging(Config.load({"log_level": "info"}, environ={}))
    setup_logging(Config.load({"log_level": "info"}, environ={}))
    assert sum(isinstance(h, StderrHandler) for h in root_logging.handlers) == 1
    assert logging.getLogger("httpx2").level == logging.WARNING
    logging.getLogger("modora.test").info("hello")
    logging.getLogger("httpx2").info("POST https://example.com")
    line = stream.getvalue()
    assert " INFO modora.test - -: hello" in line and "example.com" not in line
    setup_logging(Config.load({"log_level": "debug"}, environ={}))
    assert logging.getLogger("httpx2").level == logging.DEBUG
    with pytest.raises(ConfigError, match="unknown level"):
        setup_logging(Config.load({"log_level": "loud"}, environ={}))


def test_lines_name_the_request_database_and_user():
    record = logging.LogRecord("x", logging.INFO, __file__, 1, "m", None, None)
    RequestContextFilter().filter(record)
    assert (record.db, record.uid) == ("-", "-")  # type: ignore[attr-defined]

    class Req:
        db, uid = "one", 7

    token = current_request.set(Req())  # type: ignore[arg-type]
    try:
        RequestContextFilter().filter(record)
    finally:
        current_request.reset(token)
    assert (record.db, record.uid) == ("one", "uid=7")  # type: ignore[attr-defined]


def test_refused_requests_are_logged(client, login, caplog):
    login(client)
    with caplog.at_level(logging.INFO, logger="modora.http"):
        response = client.post("/rpc/web.order/nope", json={})
    assert response.status_code >= 400
    assert f"POST /rpc/web.order/nope: {response.status_code}" in caplog.text


@pytest.mark.parametrize(
    ("path", "kind"),
    [
        ("/web/session/login", b"application/json"),
        ("/web/upload", b"multipart/form-data; boundary=x"),
    ],
)
def test_a_client_that_leaves_while_sending_is_no_error(server, client, caplog, path, kind):
    """A phone that loses its network halfway through a picture: a line, no traceback."""
    client.get("/web/login")  # the registry is there
    messages = [
        {"type": "http.request", "body": b"--x\r\n", "more_body": True},
        {"type": "http.disconnect"},
    ]
    sent = []

    async def receive():
        return messages.pop(0)

    async def send(message):
        sent.append(message)

    scope = {
        "type": "http", "http_version": "1.1", "method": "POST", "path": path,
        "raw_path": path.encode(), "query_string": b"db=one", "scheme": "http",
        "root_path": "", "server": ("testserver", 80), "client": ("127.0.0.1", 1),
        "headers": [(b"host", b"testserver"), (b"content-type", kind), (b"content-length", b"900")],
    }  # fmt: skip
    with caplog.at_level(logging.INFO, logger="modora.http"):
        asyncio.run(client.app(scope, receive, send))
    assert f"POST {path}: the client left while sending" in caplog.text
    assert not [record for record in caplog.records if record.levelno >= logging.WARNING]


def test_slow_requests_are_logged(server, client, caplog, monkeypatch):
    monkeypatch.setattr(server, "slow_seconds", 1e-9)
    with caplog.at_level(logging.WARNING, logger="modora.http"):
        assert client.get("/shop/hello/ann").status_code == 200
    assert "GET /shop/hello/ann: slow request" in caplog.text
    assert "(status 200)" in caplog.text


def test_browser_errors_reach_the_server_log(client, login, caplog):
    body = {"kind": "error", "message": "TypeError: x is undefined", "url": "/web/contacts/4",
            "stack": "at Form (form.tsx:12)"}  # fmt: skip
    assert client.post("/web/client/error", json=body).status_code in (401, 403)  # signed in only
    login(client)
    with caplog.at_level(logging.WARNING, logger="modora.client"):
        response = client.post("/web/client/error", json={**body, "message": "y" * 5000})
    assert response.status_code == 200
    [record] = [r for r in caplog.records if r.name == "modora.client"]
    text = record.getMessage()
    assert text.startswith("error on /web/contacts/4: yyy") and "form.tsx:12" in text
    assert len(text) < 2200  # clipped
