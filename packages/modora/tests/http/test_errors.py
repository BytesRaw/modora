# SPDX-License-Identifier: Apache-2.0
"""P18.9: what goes wrong is found in Settings, *Errors*: failed requests, jobs and browser
errors, equal ones as one row."""

from __future__ import annotations

import logging
from datetime import timedelta

import pytest

from modora import error_log
from modora.exceptions import AccessError
from modora.jobs import JobRunner

ALL = {"active_test": False}


@pytest.fixture
def errors(databases, server):
    """``errors()``: what is kept now, by message; emptied before each test."""
    registry = databases["one"]
    error_log.flush()
    with registry.environment() as env:
        env["sys.error"].with_context(**ALL).search([]).unlink()

    def read(**context):
        error_log.flush()
        with registry.environment() as env:
            rows = env["sys.error"].with_context(**context).search_read([])
            return {row["message"]: row for row in rows}

    return read


def test_a_failed_request(client, login, errors, databases) -> None:
    info = login(client, "demo", "demo")
    for _ in range(3):
        assert client.get("/shop/crash").status_code == 500
    [(message, row)] = errors().items()
    assert (message, row["kind"], row["source"], row["count"]) == ("boom", "RuntimeError", "server", 3)  # fmt: skip
    assert row["place"] == "GET /shop/crash"
    assert row["user_id"] == info["uid"]
    assert row["module"] == "webshop" and "in crash" in row["line"]
    assert "Traceback" in row["traceback"] and row["traceback"].endswith("RuntimeError: boom\n")
    assert row["first_date"] <= row["last_date"]
    # the other database has its own
    with databases["two"].environment() as env:
        assert not env["sys.error"].search([("message", "=", "boom")])


def test_refused_requests_are_no_errors(client, login, errors) -> None:
    login(client, "demo", "demo")
    assert client.post("/shop/fail", json={"name": "x"}).status_code == 400
    assert client.post("/rpc/web.order/nope", json={}).status_code >= 400
    assert errors() == {}


def test_done_until_it_happens_again(client, errors, databases) -> None:
    client.get("/shop/crash")
    assert errors()
    with databases["one"].environment() as env:
        admin = env["sys.error"].with_user(env.ref("base.user_admin"))
        error = admin.search([])
        assert "webshop" in error.advice
        error.action_done()
    assert errors() == {}
    client.get("/shop/crash")
    assert errors()["boom"]["count"] == 2


def test_an_error_of_the_browser(client, login, errors) -> None:
    login(client, "demo", "demo")
    for contact in (4, 57):
        body = {"kind": "error", "message": f"Cannot show {contact}", "stack": "at Form (a.js:12)",
                "url": f"/web/contacts/{contact}"}  # fmt: skip
        assert client.post("/web/client/error", json=body).status_code == 200
    [row] = errors().values()  # the same but for the numbers
    assert (row["source"], row["count"], row["place"]) == ("client", 2, "/web/contacts/57")
    assert "a.js:12" in row["traceback"]


def test_a_failed_job(server, databases, errors) -> None:
    registry = databases["one"]
    with registry.environment() as env:
        job = env["sys.job"].create({
            "name": "Broken job", "uuid": "broken", "model": "web.order", "method": "no_such",
            "eta": "2020-01-01 00:00:00", "max_retries": 0, "priority": 0,
            "user_id": env.ref("base.user_admin").id,
        })  # fmt: skip
    runner = JobRunner(server.registries, [registry.database])
    assert runner.run_job(registry, job.id) == "failed"
    [row] = errors().values()
    assert row["source"] == "job" and row["place"] == f"Broken job (job {job.id})"
    with registry.environment() as env:
        env["sys.job"].browse(job.id).unlink()


def test_who_sees_them_and_for_how_long(client, env, errors) -> None:
    client.get("/shop/crash")
    errors()
    env.invalidate_all()
    with pytest.raises(AccessError):
        env["sys.error"].with_user(env.ref("base.user_demo")).search([])
    row = env["sys.error"].search([])
    assert env["sys.error"]._gc() == 0
    row.write({"last_date": row.last_date - timedelta(days=31)})
    assert env["sys.error"]._gc() == 1


def test_no_database_no_row_and_a_broken_record_is_no_second_error(errors) -> None:
    logger = logging.getLogger("modora.test")
    logger.error("outside of everything")
    with error_log.origin(object(), "job", "x"):  # type: ignore[arg-type]
        raised = logging.raiseExceptions
        logging.raiseExceptions = False
        try:
            logger.error("nowhere to keep it")
        finally:
            logging.raiseExceptions = raised
    assert errors() == {}
