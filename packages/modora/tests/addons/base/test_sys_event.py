# SPDX-License-Identifier: Apache-2.0
"""P11.11: model events in the transaction (outbox), outgoing webhooks and their deliveries."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from modora.addons.base.models.sys_event import SIGNATURE_HEADER, check_signature, retry_delay
from modora.exceptions import ValidationError
from modora.orm import Environment
from modora.orm import events as ev
from modora.orm.fields import Datetime
from modora.tests import assert_query_count, run_jobs
from modora.tools import json as fast_json


@pytest.fixture(scope="module")
def registry(install_modules):
    with install_modules("contact", with_demo=True) as registry:
        yield registry


@pytest.fixture
def env(registry):
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {}, su=True)
    finally:
        cr.close()
        with registry.cursor() as own:  # drop the subscriptions a test left in the registry
            ev.reload(registry, own)


class Receiver:
    """A local HTTP endpoint answering ``status`` and keeping what it received."""

    def __init__(self) -> None:
        self.status = 200
        self.received: list[tuple[dict[str, str], bytes]] = []
        receiver = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                receiver.received.append((dict(self.headers), body))
                self.send_response(receiver.status)
                self.end_headers()
                self.wfile.write(b"ok")

            def log_message(self, *args: Any) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/hook"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def events(self) -> list[dict[str, Any]]:
        return [event for _, body in self.received for event in fast_json.loads(body)["events"]]


@pytest.fixture
def receiver() -> Iterator[Receiver]:
    found = Receiver()
    yield found
    found.server.shutdown()
    found.server.server_close()


def _hook(env, url="http://127.0.0.1:9/hook", **values):
    return env["sys.webhook"].create(
        {"name": "Contacts", "url": url, "model": "contact.contact", **values}
    )


def _events(env):
    env.flush_all()
    return env["sys.event"].search([], order="id")


def test_nothing_recorded_without_subscription(env):
    contact = env["contact.contact"].create({"name": "Quiet"})
    contact.write({"phone": "+1"})
    contact.unlink()
    assert not _events(env)
    assert "contact.contact" not in env.registry.event_interest


def test_events_follow_the_subscription(env):
    _hook(env, on_create=True, on_write=True, write_fields="phone, email", on_unlink=True)
    assert env.registry.event_interest["contact.contact"] == ev.Interest(
        create=True, write=frozenset({"phone", "email"}), unlink=True
    )
    contacts = env["contact.contact"].create([{"name": "A"}, {"name": "B"}])
    contacts.write({"function": "Buyer"})  # not a watched field
    contacts[0].write({"phone": "+1", "function": "Seller"})
    contacts[1].unlink()
    rows = [(e.event, e.res_ids, e.field_names) for e in _events(env)]
    assert rows == [
        ("create", contacts.ids, []),
        ("write", [contacts[0].id], ["function", "phone"]),
        ("unlink", [contacts[1].id], []),
    ]
    # one dispatch job per flush that wrote events
    assert env["sys.job"].search_count([("method", "=", "_dispatch")]) >= 1


def test_10000_writes_in_a_constant_number_of_queries(env):
    contacts = env["contact.contact"].create([{"name": f"C{i}"} for i in range(10_000)])
    _hook(env, on_write=True)
    env.flush_all()
    for size in (100, 10_000):
        for record in contacts[:size]:  # one write per record
            record.write({"phone": f"+33 {size}"})
        env["contact.contact"].flush_model()  # the records themselves
        # their events: one INSERT, then the dispatch job (one INSERT; the company once)
        with assert_query_count(env.cr, 3, exact=False):
            env.flush_all()
    rows = _events(env)
    assert [len(row.res_ids) for row in rows] == [100, 10_000]


def test_rolled_back_changes_send_nothing(env):
    _hook(env, on_write=True)
    contact = env["contact.contact"].create({"name": "Savepoint"})
    env.flush_all()
    with pytest.raises(RuntimeError), env.cr.savepoint():
        contact.write({"phone": "+1"})
        raise RuntimeError
    assert not _events(env)


def test_delivery_is_signed_and_carries_values(env, receiver):
    hook = _hook(env, url=receiver.url, on_create=True, on_write=True, on_unlink=True,
                 field_names="name,phone", batch_size=2)  # fmt: skip
    contact = env["contact.contact"].create({"name": "Signed", "phone": "+1"})
    env.flush_all()
    contact.write({"phone": "+2"})
    env.flush_all()
    other = env["contact.contact"].create({"name": "Gone"})
    env.flush_all()
    other.unlink()
    run_jobs(env)
    assert len(receiver.received) == 2  # 4 events in batches of 2
    headers, body = receiver.received[0]
    assert check_signature(hook.secret, headers[SIGNATURE_HEADER], body)
    assert not check_signature("other secret", headers[SIGNATURE_HEADER], body)
    events = receiver.events()
    assert [(e["event"], e["record_id"]) for e in events] == [
        ("create", contact.id), ("write", contact.id), ("create", other.id), ("unlink", other.id)
    ]  # fmt: skip
    assert events[1]["fields"] == ["phone"]
    assert events[0]["values"] == {"name": "Signed", "phone": "+2"}  # values when sent
    assert "values" not in events[2] and "values" not in events[3]  # deleted since
    deliveries = hook.delivery_ids
    assert set(deliveries.mapped("state")) == {"done"} and deliveries.mapped("attempts") == [1, 1]
    assert set(_events(env).mapped("state")) == {"done"}


def test_failing_endpoint_is_retried_then_failed(env, receiver):
    receiver.status = 500
    hook = _hook(env, url=receiver.url, on_create=True, max_attempts=3)
    env["contact.contact"].create({"name": "Unlucky"})
    run_jobs(env)
    delivery = hook.delivery_ids
    assert (delivery.state, delivery.attempts, delivery.status_code) == ("pending", 1, 500)
    assert delivery.error.startswith("HTTP 500")
    assert delivery.next_try > Datetime.now() + timedelta(seconds=retry_delay(1) - 5)
    later = Datetime.now()
    for _ in range(2):
        later += timedelta(hours=7)
        run_jobs(env, now=later)
    assert (delivery.state, delivery.attempts) == ("failed", 3)
    assert len(receiver.received) == 3
    # sent again by hand once the endpoint works
    receiver.status = 204
    delivery.action_retry()
    run_jobs(env)
    assert (delivery.state, delivery.attempts) == ("done", 1)


def test_unreachable_endpoint(env):
    hook = _hook(env, url="http://127.0.0.1:9/nothing", on_create=True, timeout=2)
    env["contact.contact"].create({"name": "Nobody home"})
    run_jobs(env)
    assert hook.delivery_ids.state == "pending" and hook.delivery_ids.error


def test_custom_events(env, receiver):
    _hook(env, url=receiver.url, custom_events="shipped")
    contact = env["contact.contact"].create({"name": "Custom"})
    assert env["sys.event"].emit(contact, "shipped", {"carrier": "Post"}) is True
    assert env["sys.event"].emit(contact, "lost") is False
    with pytest.raises(ValueError):
        env["sys.event"].emit(contact, "write")
    run_jobs(env)
    [event] = receiver.events()
    assert (event["event"], event["payload"]) == ("shipped", {"carrier": "Post"})


def test_checks_and_subscription_changes(env):
    with pytest.raises(ValidationError, match="http"), env.cr.savepoint():
        _hook(env, url="ftp://example.com")
    with pytest.raises(ValidationError, match="not found"), env.cr.savepoint():
        _hook(env, on_write=True, write_fields="nope")
    with pytest.raises(ValidationError, match="Custom events"), env.cr.savepoint():
        _hook(env, custom_events="write")
    hook = _hook(env, on_create=True)
    assert env.registry.event_interest["contact.contact"].create
    hook.active = False
    assert "contact.contact" not in env.registry.event_interest
    hook.write({"active": True, "on_create": False, "on_unlink": True})
    assert env.registry.event_interest["contact.contact"] == ev.Interest(unlink=True)
    hook.unlink()
    assert not env.registry.event_interest
    # changes commit a stamp so other processes reload; a rollback restores this one
    _hook(env, on_create=True)
    env.cr.rollback()
    assert not env.registry.event_interest


def test_signature_window():
    body = b'{"a": 1}'
    from modora.addons.base.models.sys_event import sign

    header = sign("s3cret", body, timestamp=1_000_000)
    assert check_signature("s3cret", header, body, now=1_000_100)
    assert not check_signature("s3cret", header, body, now=1_001_000)  # too old
    assert not check_signature("s3cret", header, body + b" ", now=1_000_100)
    assert not check_signature("s3cret", "garbage", body)
