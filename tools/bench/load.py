# SPDX-License-Identifier: Apache-2.0
"""The workload of ARCHITECTURE §12 (PLAN P20.1): many people working at the same time, played
against any address.

    # once: a database with the apps, 500 people and their data (PostgreSQL)
    uv run --group bench python tools/bench/load.py prepare postgresql://…/modora_load
    # play it: repeat --url for several servers without a proxy
    uv run python tools/bench/load.py run --url http://localhost:8069 --seconds 600

Each person signs in, keeps one page open with its live connection (``/websocket``) and starts
an action every ``--think`` seconds on average: the requests the web client sends for it,
recorded in a browser, those of one screen at the same time. A page follows what others change
as the client does (``frontend/packages/core/src/live.ts``) and reads its screen again. The time
of an action ends with the last byte of its last request.

``run`` prints the actions with their times against the targets (:data:`ACTIONS`) and ends with
an error when more than :data:`MAX_ERRORS` of the requests failed or an action took longer than
``--limit`` times its target. It needs nothing but the standard library and ``wsproto``.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import collections
import json
import random
import re
import ssl
import sys
import time
import uuid
from collections.abc import Awaitable, Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

PEOPLE = 500
THINK = 10.0
"""Seconds between the actions of one person (on average)."""
PASSWORD = "load-test-only"
TOGETHER = 5
"""How many calls the client puts in one request (`MOST_TOGETHER` in `rpc.ts`)."""
MAX_ERRORS = 0.001
"""The share of requests that may fail."""
TIMEOUT = 60.0
CONNECTIONS = 6
"""Connections a browser opens to one server."""
CLIENT = "load"

# ---------------------------------------------------------------- what people do


@dataclass(frozen=True)
class Action:
    """One kind of action: how often (parts of all actions) and the target of its 95th
    percentile, in milliseconds."""

    label: str
    weight: float
    target: float


ACTIONS = {
    "list": Action("open a list", 22, 400),
    "search": Action("search a list or a customer", 12, 400),
    "form": Action("open a record", 24, 400),
    "save": Action("save a change", 13, 500),
    "create": Action("create an order or a contact", 4, 600),
    "board": Action("open the board of deals", 7, 800),
    "move": Action("move a deal on the board", 4, 500),
    "chat": Action("open a room", 4, 400),
    "post": Action("write a message", 6, 400),
    "dashboard": Action("open a dashboard", 2, 1500),
    "page": Action("load the page", 1.2, 1000),
    "report": Action("print an order (PDF)", 0.6, 2000),
    "import": Action("import 200 contacts", 0.2, 5000),
}
OTHERS = {
    "refresh": Action("a page reads its screen again", 0, 1500),
    "arrival": Action("a message reaches a page", 0, 1000),
}
"""What happens without anybody asking for it."""


def _named(*more: str) -> dict[str, Any]:
    return {"fields": {"display_name": {}, **{name: {} for name in more}}}


ORDER_LIST = {"name": {}, "date": {}, "customer_id": _named(), "line_count": {},
              "amount_total": {}, "state": {}, "display_name": {}}  # fmt: skip
ORDER_FORM = {
    "state": {}, "name": {}, "customer_id": _named(), "date": {}, "currency_id": _named(),
    "amount_total": {},
    "line_ids": {"fields": {"sequence": {}, "product": {}, "quantity": {}, "price": {},
                            "subtotal": {}, "display_name": {}, "note": {}},
                 "limit": 80, "rest": True, "totals": ["sequence:max", "subtotal:sum"]},
    "note": {}, "customer_order_count": {}, "display_name": {}, "__version": {},
}  # fmt: skip
CONTACT_CARD = {"image": {"size": True}, "display_name": {}, "function": {}, "email": {},
                "city": {}, "tag_ids": _named("color"), "write_date": {}}  # fmt: skip
CONTACT_FORM = {
    **{name: {} for name in (
        "is_company", "name", "function", "tax_id", "erased", "email", "phone", "mobile", "website",
        "street", "street2", "zip", "city", "comment", "ref", "active", "write_date",
        "contact_count", "meeting_count", "order_count", "deal_count", "display_name", "__version")},
    **{name: _named() for name in (
        "parent_id", "root_company_id", "industry_id", "state_id", "country_id")},
    "tag_ids": _named("color"), "image": {"size": True},
    "child_ids": {"fields": {"image": {"size": True}, "name": {}, "function": {}, "email": {},
                             "phone": {}, "write_date": {}, "display_name": {}},
                  "limit": 80, "rest": True},
    "address_ids": {"fields": {"type": {}, "name": {}, "street": {}, "zip": {}, "city": {},
                               "country_id": _named(), "phone": {}, "display_name": {}},
                    "limit": 80, "rest": True},
    "bank_ids": {"fields": {"acc_number": {}, "bank_name": {}, "display_name": {}},
                 "limit": 80, "rest": True},
}  # fmt: skip
DEAL_CARD = {"name": {}, "organization_id": _named(), "contact_id": _named(), "value": {},
             "expected_close": {}, "is_response_late": {}, "is_stale": {},
             "label_ids": _named("color"), "activity_summary": {}, "activity_state": {},
             "priority": {}, "user_id": _named(), "display_name": {}}  # fmt: skip
DEAL_FORM = {
    **{name: {} for name in (
        "name", "kind", "value", "amount", "probability", "expected_close", "priority",
        "display_name", "__version")},
    **{name: _named() for name in (
        "stage_id", "pipeline_id", "organization_id", "contact_id", "user_id", "team_id",
        "source_id", "currency_id")},
    "label_ids": _named("color"),
}  # fmt: skip


# ---------------------------------------------------------------- HTTP and WebSocket


class Failed(Exception):
    """A request that did not succeed; the first word groups the reasons."""


class Browser:
    """The connections of one person to one server: keep-alive, at most :data:`CONNECTIONS`,
    cookies kept. Small on purpose: hundreds of them must not slow down what they measure."""

    def __init__(self, url: str, database: str | None) -> None:
        parts = urlsplit(url)
        self.tls = ssl.create_default_context() if parts.scheme == "https" else None
        self.host = parts.hostname or "localhost"
        self.port = parts.port or (443 if self.tls else 80)
        self.netloc = parts.netloc
        self.database = database
        self.cookies: dict[str, str] = {}
        self.headers: dict[str, str] = {}
        self._idle: list[tuple[asyncio.StreamReader, asyncio.StreamWriter]] = []
        self._slots = asyncio.Semaphore(CONNECTIONS)

    async def open(self) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        return await asyncio.open_connection(self.host, self.port, ssl=self.tls, limit=1 << 20)

    def head(self, method: str, path: str, headers: dict[str, str]) -> bytes:
        lines = [f"{method} {path} HTTP/1.1", f"Host: {self.netloc}"]
        if self.cookies:
            cookies = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
            lines.append(f"Cookie: {cookies}")
        if self.database:
            lines.append(f"X-Modora-Database: {self.database}")
        lines += [f"{k}: {v}" for k, v in {**self.headers, **headers}.items()]
        return ("\r\n".join(lines) + "\r\n\r\n").encode()

    async def request(self, method: str, path: str, body: bytes = b"") -> bytes:
        """The body of the answer; raises :class:`Failed` for any status but 2xx."""
        headers = {"Accept": "application/json", "Accept-Encoding": "identity"}
        if method != "GET":
            headers |= {"Content-Type": "application/json", "Content-Length": str(len(body))}
        async with self._slots:
            try:
                async with asyncio.timeout(TIMEOUT):
                    status, answer = await self._send(self.head(method, path, headers) + body)
            except TimeoutError:
                raise Failed("timeout") from None
            except (OSError, asyncio.IncompleteReadError, ValueError) as exc:
                raise Failed(f"connection: {type(exc).__name__}") from None
        if not 200 <= status < 300:
            raise Failed(f"{status} {path}: {answer[:200].decode(errors='replace')}")
        return answer

    async def _send(self, data: bytes) -> tuple[int, bytes]:
        while True:
            kept = bool(self._idle)
            reader, writer = self._idle.pop() if kept else await self.open()
            try:
                writer.write(data)
                line = await reader.readline()
                if not line and kept:  # closed while it was idle: a new one, as browsers do
                    writer.close()
                    continue
                status, answer, keep = await self._read(reader, line)
            except ConnectionError:
                writer.close()
                if kept:
                    continue
                raise
            except BaseException:
                writer.close()
                raise
            if keep:
                self._idle.append((reader, writer))
            else:
                writer.close()
            return status, answer

    async def _read(self, reader: asyncio.StreamReader, line: bytes) -> tuple[int, bytes, bool]:
        if not line:
            raise ConnectionResetError("closed without an answer")
        status = int(line.split(b" ", 2)[1])
        length, chunked, keep = 0, False, True
        while (line := await reader.readline()) not in (b"\r\n", b""):
            name, _, value = line.decode("latin-1").partition(":")
            name, value = name.lower(), value.strip()
            if name == "content-length":
                length = int(value)
            elif name == "transfer-encoding":
                chunked = "chunked" in value.lower()
            elif name == "connection":
                keep = value.lower() != "close"
            elif name == "set-cookie":
                key, _, content = value.split(";", 1)[0].partition("=")
                self.cookies[key] = content
        if not chunked:
            return status, await reader.readexactly(length) if length else b"", keep
        parts = []
        while size := int((await reader.readline()).split(b";")[0], 16):
            parts.append(await reader.readexactly(size))
            await reader.readexactly(2)
        await reader.readline()
        return status, b"".join(parts), keep

    def close(self) -> None:
        for _reader, writer in self._idle:
            writer.close()
        self._idle.clear()


class Live:
    """The live connection of a page: opened again after a second when it is lost."""

    def __init__(self, browser: Browser, received: Callable[[str], None],
                 failed: Callable[[str], None]) -> None:  # fmt: skip
        self.browser, self.received, self.failed = browser, received, failed
        self.channels: list[str] = []
        self.last: int | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._ws: Any = None

    def follow(self, channels: list[str]) -> None:
        """Follow these channels; the others hear of a record among them that was opened."""
        if channels != self.channels:
            opened = [c for c in channels if c.startswith("record:") and c not in self.channels]
            self.channels = channels
            page = self.browser.headers["X-Modora-Client"]
            told = {"open": opened, "client": page} if opened else {}
            self._say({"subscribe": channels, "last": self.last, **told})

    def present(self) -> None:
        self._say({"presence": "online"})

    def _say(self, frame: dict[str, Any]) -> None:
        from wsproto.events import TextMessage

        if self._ws is not None and self._writer is not None and not self._writer.is_closing():
            self._writer.write(self._ws.send(TextMessage(json.dumps(frame))))

    async def run(self) -> None:
        while True:
            try:
                await self._serve()
                self.failed("live connection closed")
            except (OSError, asyncio.IncompleteReadError) as exc:
                self.failed(f"live connection: {type(exc).__name__}")
            finally:
                if self._writer is not None:
                    self._writer.close()
                self._writer = self._ws = None
            await asyncio.sleep(1 + random.random())

    async def _serve(self) -> None:
        from wsproto import WSConnection
        from wsproto.connection import ConnectionType
        from wsproto.events import (
            AcceptConnection,
            CloseConnection,
            Ping,
            RejectConnection,
            Request,
            TextMessage,
        )

        reader, writer = await self.browser.open()
        ws = WSConnection(ConnectionType.CLIENT)
        cookies = "; ".join(f"{k}={v}" for k, v in self.browser.cookies.items())
        database = f"?db={self.browser.database}" if self.browser.database else ""
        headers = [(b"cookie", cookies.encode())]
        writer.write(ws.send(Request(host=self.browser.netloc, target=f"/websocket{database}",
                                     extra_headers=headers)))  # fmt: skip
        text: list[str] = []
        self._writer = writer
        while data := await reader.read(1 << 16):
            ws.receive_data(data)
            for event in ws.events():
                match event:
                    case AcceptConnection():
                        self._ws = ws
                        self._say({"subscribe": self.channels, "last": self.last})
                        self.present()
                    case TextMessage():
                        text.append(event.data)
                        if event.message_finished:
                            self.received("".join(text))
                            text.clear()
                    case Ping():
                        writer.write(ws.send(event.response()))
                    case CloseConnection() | RejectConnection():
                        return


# ---------------------------------------------------------------- the results


@dataclass
class Results:
    """What was measured while :attr:`on`."""

    on: bool = False
    times: dict[str, list[float]] = field(default_factory=lambda: collections.defaultdict(list))
    requests: int = 0
    errors: collections.Counter[str] = field(default_factory=collections.Counter)
    first: list[str] = field(default_factory=list)
    """Actions to do before chance decides: one of each when measuring starts, or a short run
    may have none of the rare ones."""
    working: int = 0
    """People who have signed in."""
    refused: int = 0
    """Sign-ins that failed and were tried again."""

    def request(self) -> None:
        self.requests += self.on

    def error(self, reason: str) -> None:
        if self.on:
            # without the numbers: the same reason for another record counts as the same
            self.errors[re.sub(r"\d{2,}", "…", reason)] += 1

    def time(self, kind: str, seconds: float) -> None:
        if self.on:
            self.times[kind].append(seconds)

    def summary(self, seconds: float) -> dict[str, Any]:
        rows = {}
        for kind, action in {**ACTIONS, **OTHERS}.items():
            times = sorted(self.times.get(kind, ()))
            if times:
                rows[kind] = {"label": action.label, "count": len(times), "target": action.target,
                              **{f"p{p}": round(percentile(times, p) * 1000, 1)
                                 for p in (50, 95, 99)},
                              "max": round(times[-1] * 1000, 1)}  # fmt: skip
        failed = sum(self.errors.values())
        return {"seconds": round(seconds), "requests": self.requests,
                "requests_per_second": round(self.requests / seconds, 1),
                "errors": failed, "error_rate": failed / max(self.requests, 1),
                "reasons": dict(self.errors.most_common(20)), "actions": rows}  # fmt: skip


def percentile(times: list[float], percent: float) -> float:
    return times[min(int(len(times) * percent / 100), len(times) - 1)]


def verdict(summary: dict[str, Any], limit: float) -> list[str]:
    """What does not hold: errors above the limit, actions above ``limit`` times their target."""
    found = []
    if summary["error_rate"] > MAX_ERRORS:
        found.append(f"{summary['error_rate']:.2%} errors (at most {MAX_ERRORS:.1%})")
    if summary["away"]:
        found.append(f"{summary['away']} people had not signed in when measuring started")
    for row in summary["actions"].values():
        if row["p95"] > limit * row["target"]:
            found.append(f"{row['label']}: p95 {row['p95']:.0f} ms, target {row['target']:.0f} ms")
    missing = [a.label for kind, a in ACTIONS.items() if kind not in summary["actions"]]
    if missing and summary["requests"] and summary["seconds"] >= 60:
        found.append(f"never measured: {', '.join(missing)}")
    return found


def show(summary: dict[str, Any]) -> None:
    print(f"\n{'action':<34}{'count':>8}{'p50':>8}{'p95':>8}{'p99':>8}{'max':>8}{'target':>8}  ms")
    for row in summary["actions"].values():
        mark = "" if row["p95"] <= row["target"] else "  above"
        print(f"{row['label']:<34}{row['count']:>8}{row['p50']:>8.0f}{row['p95']:>8.0f}"
              f"{row['p99']:>8.0f}{row['max']:>8.0f}{row['target']:>8.0f}{mark}")  # fmt: skip
    print(f"\n{summary['requests']:,} requests in {summary['seconds']} s: "
          f"{summary['requests_per_second']} a second, {summary['errors']} failed "
          f"({summary['error_rate']:.3%})")  # fmt: skip
    for reason, count in summary["reasons"].items():
        print(f"  {count} x {reason}")
    if summary["refused_sign_ins"]:
        print(f"{summary['refused_sign_ins']} sign-ins failed and were tried again")


# ---------------------------------------------------------------- a person


class Person:
    """Somebody at work: signs in, then one action after the other."""

    PAUSE, LONGEST_SHOWN, LONGEST = 3.0, 15.0, 60.0
    """A page reads its screen again at most this often for the changes of others: at first,
    and in a steady stream of changes of records on the screen and of other records (the rules
    of ``frontend/packages/core/src/live.ts``)."""

    def __init__(self, number: int, url: str, options: argparse.Namespace, out: Results) -> None:
        self.login = f"s{number}"
        self.options, self.out = options, out
        self.rng = random.Random(number)
        self.browser = Browser(url, options.database)
        self.page = uuid.uuid4().hex  # the page, as the client names it
        self.browser.headers["X-Modora-Client"] = f"{CLIENT}-{self.page}"
        self.live = Live(self.browser, self._received, out.error)
        self.uid = 0
        self.context: dict[str, Any] = {}
        self.rooms: list[int] = []
        self.orders: list[int] = []
        self.contacts: list[int] = []
        self.cards: dict[int, int] = {}  # deals on the board and their stage
        self.stages: list[int] = []
        # the screen: its model, what reads it again, and the record a form shows
        self.model = ""
        self.record: int | None = None
        self.screen: Callable[[], Awaitable[Any]] | None = None
        self.shown: set[int] = set()  # the records a list or board shows
        self._refreshing: asyncio.TimerHandle | None = None
        self._refreshed = 0.0
        self._pause = self.PAUSE
        self._steps_read = float("-inf")
        self._tasks: set[asyncio.Task[Any]] = set()

    # ------------------------------------------------------------ requests
    async def call(self, model: str, method: str, *args: Any, ids: list[int] | None = None,
                   **kwargs: Any) -> Any:  # fmt: skip
        return json.loads(await self.raw(model, method, *args, ids=ids, **kwargs))

    async def raw(self, model: str, method: str, *args: Any, ids: list[int] | None = None,
                  **kwargs: Any) -> bytes:  # fmt: skip
        body = {"ids": ids or [], "args": args, "kwargs": kwargs, "context": self.context}
        return await self.send("POST", f"/rpc/{model}/{method}", body)

    async def reads(self, *calls: dict[str, Any]) -> list[Any]:
        """The answers of what a page reads at one moment, asked for as the client does: up to
        :data:`TOGETHER` calls in a request, spread evenly."""
        count = -(-len(calls) // TOGETHER)

        async def ask(some: Sequence[dict[str, Any]]) -> list[Any]:
            if len(some) == 1:
                body = dict(some[0])
                path = f"/rpc/{body.pop('model')}/{body.pop('method')}"
                return [json.loads(await self.send("POST", path, body))]
            answers = json.loads(await self.send("POST", "/rpc", {"calls": some}))
            for call, answer in zip(some, answers, strict=True):
                if "error" in answer:
                    text = f"{call['model']}.{call['method']}: {answer['error']['message']}"
                    self.out.error(text)
                    raise Failed(text)
            return [answer["result"] for answer in answers]

        parts = await together(*[ask(calls[n::count]) for n in range(count)])
        return [parts[at % count][at // count] for at in range(len(calls))]

    def read(self, model: str, method: str, *args: Any, ids: list[int] | None = None,
             **kwargs: Any) -> dict[str, Any]:  # fmt: skip
        """One of the calls of :meth:`reads`."""
        return {"model": model, "method": method, "ids": ids or [], "args": args,
                "kwargs": kwargs, "context": self.context}  # fmt: skip

    async def send(self, method: str, path: str, body: Any = None) -> bytes:
        self.out.request()
        try:
            return await self.browser.request(
                method, path, json.dumps(body).encode() if body is not None else b""
            )
        except Failed as exc:
            self.out.error(str(exc))
            raise

    async def measured(self, kind: str, work: Awaitable[Any]) -> bool:
        start = time.perf_counter()
        try:
            await work
        except Failed:
            return False
        self.out.time(kind, time.perf_counter() - start)
        return True

    # ------------------------------------------------------------ what others change
    def show(self, model: str, screen: Callable[[], Awaitable[Any]] | None,
             record: int | None = None) -> None:  # fmt: skip
        """The page shows something else now, and follows it."""
        if model != self.model:
            self._refreshed, self._pause = 0.0, self.PAUSE
        self.model, self.screen, self.record = model, screen, record
        if self._refreshing is not None:
            self._refreshing.cancel()
            self._refreshing = None
        channels = [f"user:{self.uid}", "presence", "broadcast"]
        channels += [f"discuss.room:{room}" for room in self.rooms]
        if model:
            channels.append(f"records:{model}")
        if record is not None:
            channels.append(f"record:{model}:{record}")
        self.live.follow(channels)

    def _received(self, text: str) -> None:
        now = time.time()
        for sent in re.findall(r"load-at:(\d+)", text):
            self.out.time("arrival", now - int(sent) / 1000)
        if '"records/changed"' not in text or self.screen is None:
            return
        for message in json.loads(text)["messages"]:
            change = message["payload"]
            if message["type"] != "records/changed" or change["model"] != self.model:
                continue
            if change["client"] == self.browser.headers["X-Modora-Client"]:
                continue
            if self.record is not None and change["ids"] and self.record not in change["ids"]:
                continue
            on_screen = (
                self.record is not None or not change["ids"]
                or not self.shown.isdisjoint(change["ids"])
            )  # fmt: skip
            pause = min(self._pause, self.LONGEST_SHOWN) if on_screen else self._pause
            loop = asyncio.get_running_loop()
            at = max(self._refreshed + pause, loop.time() + 0.1 + self.rng.random() / 2)
            if self._refreshing is not None:
                if self._refreshing.when() <= at:
                    continue
                self._refreshing.cancel()
            self._refreshing = loop.call_at(at, self._refresh)

    def _refresh(self) -> None:
        self._refreshing = None
        now = asyncio.get_running_loop().time()
        steady = now - self._refreshed < 2 * self._pause
        self._pause = min(2 * self._pause, self.LONGEST) if steady else self.PAUSE
        self._refreshed = now
        if self.screen is not None:
            task = asyncio.create_task(self.measured("refresh", self.screen()))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    # ------------------------------------------------------------ signing in
    async def sign_in(self) -> None:
        payload = {"login": self.login, "password": self.options.password}
        info = json.loads(await self.send("POST", "/web/session/login", payload))
        self.browser.headers["X-CSRF-Token"] = info["csrf_token"]
        self.uid = info["uid"]
        self.context = {"lang": info["lang"], "tz": info["tz"], "uid": self.uid,
                        "allowed_company_ids": info["company_ids"]}  # fmt: skip
        await self._load()
        self.stages = [
            stage["id"] for stage in await self.call(
                "crm.pipeline.stage", "search_read", domain=[["kind", "=", "open"]], fields=["id"]
            )
        ]  # fmt: skip
        self.show("", None)

    async def _load(self) -> None:
        """What every page load asks for."""
        rooms, *_ = await self.reads(
            self.read("discuss.room", "overview"),
            self.read("sys.presence", "who"),
            self.read("mail.inbox", "load", limit=30),
            self.read("mail.activity", "load_mine", limit=100),
            self.read("sys.menu", "load_menus"),
        )
        self.rooms = [room["id"] for room in rooms]

    async def work(self, start: float) -> None:
        """Sign in after ``start`` seconds, then act until cancelled."""
        await asyncio.sleep(start)
        while True:
            try:
                await self.sign_in()
                break
            except Failed as exc:
                self.out.refused += 1
                print(f"{self.login} cannot sign in: {exc}", file=sys.stderr)
                await asyncio.sleep(5)
        self.out.working += 1
        live = asyncio.create_task(self.live.run())
        kinds = list(ACTIONS)
        weights = [action.weight for action in ACTIONS.values()]
        due = time.monotonic() + self.rng.random() * self.options.think
        beat = time.monotonic() + 60
        try:
            while True:
                await asyncio.sleep(max(0.0, due - time.monotonic()))
                due = max(due, time.monotonic() - self.options.think)
                due += self.rng.expovariate(1 / self.options.think)
                if time.monotonic() > beat:
                    beat = time.monotonic() + 60
                    self.live.present()
                kind = self.rng.choices(kinds, weights)[0]
                if self.out.first:
                    kind = self.out.first.pop()
                with suppress(Failed):  # counted; the person goes on
                    await getattr(self, f"do_{kind}")(kind)
        finally:
            live.cancel()
            self.browser.close()

    # ------------------------------------------------------------ the actions
    def _orders(self, domain: list[Any], offset: int = 0) -> Awaitable[bytes]:
        return self.raw("shop.order", "search_read_spec", ORDER_LIST, domain=domain, offset=offset,
                        limit=80, order=None, count_limit=10000)  # fmt: skip

    def _contacts(self, domain: list[Any], offset: int = 0) -> Awaitable[bytes]:
        return self.raw("contact.contact", "search_read_spec", CONTACT_CARD, domain=domain,
                        offset=offset, limit=40, order="name", count_limit=10000)  # fmt: skip

    async def do_list(self, kind: str) -> None:
        offset = 0 if self.rng.random() < 0.8 else self.rng.randrange(1, 10)
        if self.rng.random() < 0.6:
            model, read = "shop.order", lambda: self._orders([], offset * 80)
        else:
            model, read = "contact.contact", lambda: self._contacts([], offset * 40)
        self.show(model, read)
        self._keep(model, await self._timed(kind, read()))

    def _keep(self, model: str, answer: bytes) -> None:
        """What a list showed is what is opened next."""
        ids = [row["id"] for row in json.loads(answer)["records"]]
        self.shown = set(ids)
        if ids:
            setattr(self, "orders" if model == "shop.order" else "contacts", ids)

    async def _timed(self, kind: str, work: Awaitable[Any]) -> Any:
        start = time.perf_counter()
        result = await work
        self.out.time(kind, time.perf_counter() - start)
        return result

    async def do_search(self, kind: str) -> None:
        number = self.rng.randrange(200)
        choice = self.rng.random()
        if choice < 0.4:
            text = f"Person {self.rng.randrange(1000, 9999)}"
            await self._timed(kind, self.raw("contact.contact", "name_search", text, limit=8))
            return
        if choice < 0.8:
            domain = [["state", "=", "draft"], ["customer_id", "ilike", f"Customer {number:04d}"]]
            read = lambda: self._orders(domain)  # noqa: E731
            model = "shop.order"
        else:
            read = lambda: self._contacts([["name", "ilike", f"Customer {number:04d}"]])  # noqa: E731
            model = "contact.contact"
        self.show(model, read)
        await self._timed(kind, read())

    async def _open(self, model: str, id_: int, spec: dict[str, Any]) -> dict[str, Any]:
        """A form: the record and its messages; who else has it open hears of it."""
        read = lambda: self.raw(model, "read_spec", spec, ids=[id_])  # noqa: E731
        self.show(model, read, id_)
        calls = [self.read(model, "read_spec", spec, ids=[id_]),
                 self.read(model, "message_fetch", ids=[id_])]  # fmt: skip
        if model == "crm.deal":
            calls.append(self.read(model, "record_access", ids=[id_]))
            if time.monotonic() - self._steps_read > 60:  # the page keeps them for a minute
                self._steps_read = time.monotonic()
                calls.append(self.read("crm.pipeline.stage", "name_search", "", limit=30))
        rows, *_ = await self.reads(*calls)
        return rows[0]

    async def _any_order(self) -> int:
        if not self.orders:
            self._keep("shop.order", await self._orders([], self.rng.randrange(20) * 80))
        return self.rng.choice(self.orders)

    async def _any_contact(self) -> int:
        if not self.contacts:
            self._keep("contact.contact", await self._contacts([], self.rng.randrange(20) * 40))
        return self.rng.choice(self.contacts)

    async def do_form(self, kind: str) -> None:
        choice = self.rng.random()
        if choice < 0.5:
            opened = "shop.order", await self._any_order(), ORDER_FORM
        elif choice < 0.75 or not self.cards:
            opened = "contact.contact", await self._any_contact(), CONTACT_FORM
        else:
            opened = "crm.deal", self.rng.choice(list(self.cards)), DEAL_FORM
        await self._timed(kind, self._open(*opened))

    async def do_save(self, kind: str) -> None:
        """Open an order or a contact (measured as such), then save a change of it."""
        text = f"Changed {uuid.uuid4().hex}"
        if self.rng.random() < 0.7:
            model, id_, spec = "shop.order", await self._any_order(), ORDER_FORM
            values: dict[str, Any] = {"note": text}
        else:
            model, id_, spec = "contact.contact", await self._any_contact(), CONTACT_FORM
            values = {"comment": text}
        row = await self._timed("form", self._open(model, id_, spec))
        lines = row.get("line_ids")
        if model == "shop.order" and lines and row["state"] == "draft" and self.rng.random() < 0.5:
            line = lines["records"][0] if isinstance(lines, dict) else lines[0]
            values = {"line_ids": [["update", line["id"], {"quantity": self.rng.randint(1, 9)}]]}
        await self._timed(
            kind, self.raw(model, "save", values, spec, row["__version"], ids=[id_])
        )  # fmt: skip

    async def do_create(self, kind: str) -> None:
        if self.rng.random() < 0.5:
            customer = await self._any_contact()
            lines = [["create", 0, {"product": f"Item {self.rng.randrange(500)}",
                             "quantity": self.rng.randint(1, 9), "price": 10.5}]
                     for _ in range(3)]  # fmt: skip
            work = self.raw("shop.order", "save", {"customer_id": customer, "line_ids": lines},
                            ORDER_FORM)  # fmt: skip
        else:
            name = f"New {uuid.uuid4().hex[:12]}"
            work = self.raw("contact.contact", "save",
                            {"name": name, "email": f"{name[4:]}@load.example"}, CONTACT_FORM)  # fmt: skip
        await self._timed(kind, work)

    async def _board(self) -> None:
        board = [["is_current", "=", True]]
        answer = await self.call(
            "crm.deal", "read_board", DEAL_CARD, board, ["stage_id"],
            ["__count", "value:sum", "weighted_value:sum"], limit=40, order=None, folded=[],
        )  # fmt: skip
        self.cards = {
            row["id"]: column["value"]
            for column in answer["columns"] for row in column["records"]
        }  # fmt: skip
        self.shown = set(self.cards)

    async def do_board(self, kind: str) -> None:
        self.show("crm.deal", self._board)
        await self._timed(kind, self._board())

    async def do_move(self, kind: str) -> None:
        if not self.cards:
            await self.do_board("board")
        if not self.cards:
            return
        deal, stage = self.rng.choice(list(self.cards.items()))
        to = self.rng.choice([s for s in self.stages if s != stage])
        await self._timed(kind, self.raw("crm.deal", "write", {"stage_id": to}, ids=[deal]))
        self.cards[deal] = to

    async def do_chat(self, kind: str) -> None:
        self.show("", None)
        if self.rooms:
            room = self.rng.choice(self.rooms)
            answer = json.loads(
                await self._timed(kind, self.raw("discuss.room", "history", ids=[room]))
            )
            if answer["messages"]:
                await self.raw(
                    "discuss.room", "mark_read", answer["messages"][-1]["id"], ids=[room]
                )

    async def do_post(self, kind: str) -> None:
        if self.rooms:
            room = self.rng.choice(self.rooms)
            await self.raw("discuss.room", "typing", ids=[room])
            text = f"The delivery is on its way load-at:{int(time.time() * 1000)}"
            await self._timed(kind, self.raw("discuss.room", "post", text=text, ids=[room]))

    async def _dashboard(self) -> None:
        now = datetime.now().replace(microsecond=0)
        month = now.replace(day=1, hour=0, minute=0, second=0)
        before = month - timedelta(days=30)
        ran = {
            "period": [str(month), str(now)],
            "previous": [str(before), str(now - (month - before))],
        }
        half_year = str((month - timedelta(days=150)).replace(day=1))
        year = str(month.replace(year=month.year - 1))
        kpi: dict[str, Any] = {"date": None, "period": None, "previous": None}
        deal = "crm.deal"
        await self.reads(
            self.read(deal, "aggregate_spec", "value:sum", [["kind", "=", "won"]],
                     date="date_closed", **ran),
            self.read("crm.win_rate", "aggregate_spec", "rate:avg", [], date="date", **ran),
            self.read(deal, "aggregate_spec", "weighted_value:sum", [["kind", "=", "open"]], **kpi),
            self.read(deal, "aggregate_spec", "__count", [["is_response_late", "=", True]], **kpi),
            self.read(deal, "aggregate_spec", "__count", [["is_stale", "=", True]], **kpi),
            self.read("crm.forecast", "read_group_spec", [["is_current", "=", True]], ["date:month"],
                     ["__count", "weighted:sum", "commit:sum", "target:sum"], limit=20_000),
            self.read(deal, "read_group_spec", [["date_open", ">=", half_year]], ["date_open:month"],
                     ["__count", "value:sum"], limit=20_000),
            self.read("crm.funnel", "read_group_spec", [["date", ">=", year]], ["stage_id"],
                     ["__count"], limit=20_000),
            self.read("crm.win_rate", "read_group_spec", [["date", ">=", year]], ["source_id"],
                     ["__count", "rate:sum", "rate:count"], limit=20_000),
            self.read(deal, "search_read_spec",
                     {"name": {}, "stage_id": _named(), "expected_close": {}, "value": {},
                      "display_name": {}},
                     domain=[["kind", "=", "open"]], limit=5, order="value desc", count_limit=0),
        )  # fmt: skip

    async def do_dashboard(self, kind: str) -> None:
        self.show("crm.deal", self._dashboard)
        await self._timed(kind, self._dashboard())

    async def do_page(self, kind: str) -> None:
        async def load() -> None:
            await self.send("GET", "/web/session/info")
            await self._load()

        await self._timed(kind, load())

    async def do_report(self, kind: str) -> None:
        order = await self._any_order()
        await self._timed(kind, self.send("GET", f"/report/pdf/shop.report_order/{order}"))

    async def do_import(self, kind: str) -> None:
        tag = uuid.uuid4().hex[:8]
        rows = [f"Imported {tag} {i},{tag}{i}@load.example,Lyon" for i in range(200)]
        content = base64.b64encode("\n".join(["Name,Email,City", *rows]).encode()).decode()

        async def run() -> None:
            made = await self.call("sys.import", "create", {
                "res_model": "contact.contact", "file": content, "file_name": "contacts.csv"})  # fmt: skip
            ids = made if isinstance(made, list) else [made]
            await self.raw("sys.import", "preview", {}, ids=ids)
            await self.raw("sys.import", "execute", ["name", "email", "city"], {}, ids=ids)

        await self._timed(kind, run())


async def together(*requests: Awaitable[Any]) -> list[Any]:
    """The answers of requests sent at the same time; the first failure is raised once all
    have ended."""
    results = await asyncio.gather(*requests, return_exceptions=True)
    for result in results:
        if isinstance(result, BaseException):
            raise result
    return list(results)


# ---------------------------------------------------------------- the commands


async def play(options: argparse.Namespace) -> dict[str, Any]:
    out = Results()
    urls = options.url
    people = [Person(n, urls[n % len(urls)], options, out) for n in range(options.people)]
    loop = asyncio.get_running_loop()
    print(f"{len(people)} people, an action every {options.think:g} s each, signing in over "
          f"{options.ramp:g} s, then {options.seconds:g} s: {', '.join(urls)}", flush=True)  # fmt: skip
    tasks = [
        asyncio.create_task(p.work(options.ramp * n / len(people))) for n, p in enumerate(people)
    ]
    cpu = time.process_time()
    try:
        await asyncio.sleep(options.ramp + options.settle)
        away = len(people) - out.working
        out.first = list(ACTIONS)
        out.on, started, cpu = True, loop.time(), time.process_time()
        while (left := started + options.seconds - loop.time()) > 0:
            await asyncio.sleep(min(left, 60))
            stopped = [task for task in tasks if task.done()]
            if stopped:
                stopped[0].result()  # a mistake of this program: do not measure half a crowd
            if left > 60:
                print(f"  {loop.time() - started:4.0f} s: {out.requests:,} requests, "
                      f"{sum(out.errors.values())} failed", flush=True)  # fmt: skip
        out.on = False
        elapsed = loop.time() - started
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    summary = out.summary(elapsed)
    # a client that is itself busy measures its own waiting
    summary.update(away=away, refused_sign_ins=out.refused)
    summary["client_cpu"] = round((time.process_time() - cpu) / elapsed, 2)
    return summary


def run(options: argparse.Namespace) -> int:
    summary = asyncio.run(play(options))
    summary.update(people=options.people, think=options.think, urls=options.url)
    show(summary)
    print(f"this program used {summary['client_cpu']:.0%} of a CPU core")
    if options.json:
        Path(options.json).write_text(json.dumps(summary, indent=2) + "\n")
    problems = verdict(summary, options.limit)
    if problems:
        print(f"\nnot met (limit: {options.limit:g} x the target):\n  " + "\n  ".join(problems))
    return 1 if problems else 0


def prepare(options: argparse.Namespace) -> int:
    """A database with the shop, the CRM and the chat, their data and the people ``s0`` …"""
    import bench_crm
    import flows

    from modora.db import Database
    from modora.db.manage import create_database, database_exists
    from modora.modules import Loader
    from modora.orm import SUPERUSER_ID, Command, Environment
    from modora.tools import sql
    from modora.tools.passwords import hash_password

    if database_exists(options.database_url):
        print("the database exists: drop it first", file=sys.stderr)
        return 1
    create_database(options.database_url)
    start = time.perf_counter()
    database = Database(options.database_url)
    registry = Loader(database, data_dir=options.data_dir).init(["shop", "crm", "discuss"])
    with registry.environment() as env:
        env["sys.config"].set_param("mail.transport", "none")
    flows.populate(registry, options.orders)
    bench_crm.populate(registry, deals=options.deals, contacts=2 * options.deals,
                       people=options.people, unassigned=0)  # fmt: skip
    with registry.cursor() as cr:
        env = Environment(cr, SUPERUSER_ID, {}, su=True)
        people = env["auth.user"].search([("login", "=like", "s%")]).filtered(
            lambda user: user.login[1:].isdigit()
        )  # fmt: skip
        assert len(people) == options.people, len(people)
        group = env.ref("shop.group_shop_user").id
        people.write({"group_ids": [Command.link(group)]})
        # rooms of about 20 people, each person in one or two of them
        size = 20
        for at in range(0, len(people), size):
            others = people.ids[at + size // 2 : at + size // 2 + size]
            for name, members in (
                (f"Team {at}", people.ids[at : at + size]),
                (f"Project {at}", others),
            ):
                env["discuss.room"].create({
                    "name": name, "kind": "open",
                    "member_ids": [Command.create({"user_id": user}) for user in members],
                })  # fmt: skip
        env.flush_all()
        cr.execute(
            sql("UPDATE auth_user SET password_hash = :hash WHERE id = ANY(:ids)"),
            {"hash": hash_password(options.password), "ids": people.ids},
        )
        cr.execute(sql(
            "INSERT INTO discuss_message (room_id, author_id, date, text, body, source, everyone)"
            " SELECT r.id, (SELECT min(m.user_id) FROM discuss_member m WHERE m.room_id = r.id),"
            " now() at time zone 'utc' - make_interval(mins => 2000 - n),"
            " 'Message ' || n, '<p>Message ' || n || '</p>', true, false"
            " FROM discuss_room r, generate_series(1, 2000) n ORDER BY n, r.id"
        ))  # fmt: skip
        cr.execute(
            sql("UPDATE discuss_member SET last_read_id = (SELECT max(id) FROM discuss_message)")
        )
        cr.commit()
    with database.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(sql("VACUUM ANALYZE"))
        # what docs/deployment.md says for a server with SSDs, for this database alone
        name = conn.dialect.identifier_preparer.quote(database.name)
        for setting in ("random_page_cost = 1.1", "work_mem = '16MB'"):
            conn.execute(sql("ALTER DATABASE " + name + " SET " + setting))
    database.dispose()
    print(f"ready in {time.perf_counter() - start:.0f} s: s0 … s{options.people - 1}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="The workload of ARCHITECTURE §12.")
    commands = parser.add_subparsers(required=True)
    one = commands.add_parser("prepare", help="create a database for the workload")
    one.add_argument("database_url", help="postgresql://… of a database that does not exist")
    one.add_argument("--data-dir", default=".modora", help="the data_dir of the servers")
    one.add_argument("--orders", type=int, default=10_000)
    one.add_argument("--deals", type=int, default=100_000, help="and twice as many contacts")
    one.set_defaults(run=prepare)
    two = commands.add_parser("run", help="play the workload")
    two.add_argument("--url", action="append", required=True,
                     help="a server or the proxy in front of them; repeat it to share the people out")  # fmt: skip
    two.add_argument("--database", help="when the server serves several")
    two.add_argument("--think", type=float, default=THINK, help="seconds between actions")
    two.add_argument("--ramp", type=float, default=120, help="seconds over which all sign in")
    two.add_argument("--settle", type=float, default=15, help="seconds before measuring")
    two.add_argument("--seconds", type=float, default=600, help="how long to measure")
    two.add_argument("--limit", type=float, default=1, help="fail above this many times a target")
    two.add_argument("--json", help="write the results to this file")
    two.set_defaults(run=run)
    for command in (one, two):
        command.add_argument("--people", type=int, default=PEOPLE)
        command.add_argument("--password", default=PASSWORD, help="of the people")
    options = parser.parse_args()
    return options.run(options)


if __name__ == "__main__":
    sys.exit(main())
