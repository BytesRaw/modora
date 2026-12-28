# SPDX-License-Identifier: Apache-2.0
"""``/websocket``: bus notifications pushed to clients (ARCHITECTURE §8, PLAN P7.1).

The database is chosen as for HTTP requests (header, ``?db=``, the ``modora_db`` cookie, the
configured one). The client authenticates with its session cookie (browsers; the ``Origin``
must then be the server's own host, so other sites cannot open a connection with the user's
cookie) or an ``Authorization: Bearer`` API key. Then it sends JSON frames::

    {"subscribe": ["user:7", "broadcast"], "last": 120}

and receives::

    {"event": "subscribed", "channels": ["user:7", "broadcast"], "last": 131}
    {"event": "messages", "messages": [{"id": 131, "channel": "user:7", "type": ..., "payload": ...}]}

A page says ``{"presence": "online"}`` or ``"away"`` when that changes and every minute
(``sys.presence``), with ``"looking": false`` while the user is in another window; such a frame
has no answer.

With ``"open": ["record:contact.contact:7"], "client": "<page>"`` the frame also tells the others
who have these records open that this page has them open now (``sys.bus.announce``), once they
are followed, so that no answer is missed.

``subscribe`` replaces the channels followed; only those the user may follow are kept
(``sys.bus._check_channels``), and the session is checked again each time. With ``last``,
messages after that id still in the bus are sent first, so a client that reconnects misses
nothing; without it (or ``null``) the connection starts from now. A message may come twice and
after one with a higher id: clients skip the ids they have seen. Errors close the connection
with code 4401 (not authenticated), 4403 (forbidden), 4404 (no database), 4400 (malformed
frame) or 1013 (all database connections are in use: try again). A connection that is refused
is opened and then closed: browsers tell a page no reason for one that never opened.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from starlette.concurrency import run_in_threadpool
from starlette.websockets import WebSocket, WebSocketDisconnect

from modora.db.errors import PoolFull
from modora.http.errors import HTTPError, NotFound, Unauthorized
from modora.http.request import SESSION_COOKIE
from modora.modules import read_signals
from modora.tools import json as fast_json

if TYPE_CHECKING:
    from modora.addons.base.models.sys_session import Credential
    from modora.db import Cursor
    from modora.http.server import Server
    from modora.orm import Environment, Registry

__all__ = ["serve_websocket"]

_logger = logging.getLogger(__name__)

MAX_FRAME = 64 * 1024
MAX_CHANNELS = 1000


class _Closed(Exception):
    def __init__(self, code: int, reason: str) -> None:
        super().__init__(reason)
        self.code = code
        self.reason = reason


def _authenticate(server: Server, ws: WebSocket, cr: Cursor) -> tuple[Environment, Credential]:
    """The environment of the connection's user in the transaction of ``cr`` (in a worker
    thread) and what authenticated them, from the process's cache as for requests."""
    from modora.orm import SUPERUSER_ID, Environment

    read_signals(cr)
    root = Environment(cr, SUPERUSER_ID, {}, su=True)
    authorization = ws.headers.get("authorization", "")
    scheme, _, credentials = authorization.partition(" ")
    if authorization and scheme.lower() == "bearer":
        try:
            credential = root["sys.api_key"]._credential(credentials.strip())
        except Exception as exc:
            raise Unauthorized("Invalid API key") from exc
    else:
        origin = ws.headers.get("origin")
        if origin and (urlsplit(origin).hostname or "").lower() != server.request_host(ws):
            raise _Closed(4403, "Cross-origin connection refused")
        credential = root["sys.session"]._credential(ws.cookies.get(SESSION_COOKIE))
        if credential is None:
            raise Unauthorized()
    credential.seed(root)
    context = {"lang": credential.lang, "tz": credential.tz}
    return Environment(cr, credential.uid, context), credential


def _connect(server: Server, ws: WebSocket, registry: Registry) -> int:
    """The user id of a new connection."""
    with registry.cursor() as cr:
        return _authenticate(server, ws, cr)[1].uid


@dataclass(frozen=True, slots=True)
class _Wanted:
    """What a ``subscribe`` frame asks for."""

    channels: list[str]
    last: int | None
    opened: list[str]
    client: str | None


def _names(value: Any) -> list[str] | None:
    """``value`` when it is a list of channel names."""
    if not isinstance(value, list) or len(value) > MAX_CHANNELS:
        return None
    return value if all(isinstance(name, str) for name in value) else None


def _wanted(frame: Any) -> _Wanted:
    """The checked content of a ``subscribe`` frame."""
    if isinstance(frame, dict):
        channels, opened = _names(frame.get("subscribe")), _names(frame.get("open", []))
        last, client = frame.get("last"), frame.get("client")
        if (
            channels is not None
            and opened is not None
            and (last is None or type(last) is int)
            and (client is None or isinstance(client, str))
        ):
            return _Wanted(channels, last, opened, (client or "")[:64] or None)
    raise _Closed(4400, 'Expected {"subscribe": [channels], "last": id}')


def _subscribe(
    server: Server,
    ws: WebSocket,
    registry: Registry,
    wanted: _Wanted,
    follow: Callable[[list[str]], None],
) -> tuple[list[str], list[dict[str, Any]], int]:
    """Check the session and the channels, and ``follow`` those allowed; returns (allowed,
    backlog, last id). The backlog is read once they are followed, in a transaction of its own:
    a message committed meanwhile comes twice rather than never."""
    from modora.orm import Environment

    hub = server.bus.get(registry.database)
    while True:
        seen = hub.revocations
        with registry.cursor() as cr:
            env, credential = _authenticate(server, ws, cr)
            allowed = env["sys.bus"]._check_channels(wanted.channels)
        follow(allowed)
        if hub.revocations == seen:  # else a channel may have been taken away in between
            break
    opened = []
    if credential.session_id is not None:  # a page, not a program with an API key
        opened = [c for c in allowed if c in wanted.opened and c.startswith("record:")]
    # it writes after reading: on SQLite, that fails when others wrote in between
    with registry.cursor(immediate=bool(opened)) as cr:
        cr.client = wanted.client
        bus = Environment(cr, env.uid, env.context)["sys.bus"]
        messages, top = bus._since(allowed, wanted.last)
        if opened:
            bus._announce(opened, "open")
    return allowed, messages, top


async def _refuse(ws: WebSocket, code: int, reason: str) -> None:
    await ws.accept()
    await ws.close(code=code, reason=reason)


async def serve_websocket(server: Server, ws: WebSocket) -> None:
    """Serve one bus connection until the client goes away."""
    try:
        await run_in_threadpool(server._check_host, ws)
        db = await run_in_threadpool(server.select_database, ws)
        if not db:
            raise _Closed(4404, "No database selected")
        registry = await run_in_threadpool(server.registry, db)
        uid = await run_in_threadpool(_connect, server, ws, registry)
    except _Closed as exc:
        return await _refuse(ws, exc.code, exc.reason)
    except NotFound as exc:
        return await _refuse(ws, 4404, str(exc))
    except HTTPError as exc:
        return await _refuse(ws, 4401 if exc.status == 401 else 4403, str(exc))
    except PoolFull:
        return await _refuse(ws, 1013, "Try again later")

    await ws.accept()
    metrics = server.metrics
    if metrics is not None:
        metrics.add("modora_live_connections")
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[list[dict[str, Any]]] = asyncio.Queue()

    def deliver(messages: list[dict[str, Any]]) -> None:  # in the hub thread
        loop.call_soon_threadsafe(queue.put_nowait, messages)

    subscription = server.bus.get(registry.database).subscribe((), deliver, uid)

    # cleared while a subscription is being answered: a message of a channel sent before the
    # answer that names the channel would be dropped by the client
    answered = asyncio.Event()
    answered.set()

    async def send_loop() -> None:
        while True:
            messages = await queue.get()
            await answered.wait()
            await ws.send_text(_dumps({"event": "messages", "messages": messages}))

    sender = asyncio.create_task(send_loop())
    try:
        while True:
            text = await ws.receive_text()
            if len(text) > MAX_FRAME:
                raise _Closed(4400, "Frame too large")
            try:
                frame = fast_json.loads(text)
            except fast_json.JSONDecodeError:
                raise _Closed(4400, "Frames are JSON objects") from None
            if isinstance(frame, dict) and frame.get("presence") in ("online", "away"):
                subscription.tell(frame["presence"], frame.get("looking"))
                continue
            wanted = _wanted(frame)
            answered.clear()
            try:
                allowed, backlog, top = await run_in_threadpool(
                    _subscribe, server, ws, registry, wanted, subscription.update
                )
            except HTTPError as exc:
                raise _Closed(4401 if exc.status == 401 else 4403, str(exc)) from None
            await ws.send_text(_dumps({"event": "subscribed", "channels": allowed, "last": top}))
            answered.set()
            if backlog:
                queue.put_nowait(backlog)
    except WebSocketDisconnect:
        pass
    except _Closed as exc:
        await ws.close(code=exc.code, reason=exc.reason)
    except PoolFull:
        await ws.close(code=1013, reason="Try again later")  # the page connects again
    except Exception:
        _logger.exception("bus connection failed")
        await ws.close(code=1011)
    finally:
        if metrics is not None:
            metrics.add("modora_live_connections", value=-1)
        subscription.close()
        sender.cancel()


def _dumps(value: Any) -> str:
    return fast_json.dumps(value).decode()
