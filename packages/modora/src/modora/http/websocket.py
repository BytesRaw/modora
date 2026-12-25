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
(``sys.presence``); such a frame has no answer.

``subscribe`` replaces the channels followed; only those the user may follow are kept
(``sys.bus._check_channels``), and the session is checked again each time. With ``last``,
messages after that id still in the bus are sent first, so a client that reconnects misses
nothing; without it (or ``null``) the connection starts from now. A message may come twice and
after one with a higher id: clients skip the ids they have seen. Errors close the connection
with code 4401 (not authenticated), 4403 (forbidden), 4404 (no database), 4400 (malformed
frame) or 1013 (all database connections are in use: try again).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from starlette.concurrency import run_in_threadpool
from starlette.websockets import WebSocket, WebSocketDisconnect

from modora.db.errors import PoolFull
from modora.http.errors import HTTPError, NotFound, Unauthorized
from modora.http.request import SESSION_COOKIE
from modora.tools import json as fast_json

if TYPE_CHECKING:
    from modora.http.server import Server
    from modora.orm import Registry

__all__ = ["serve_websocket"]

_logger = logging.getLogger(__name__)

MAX_FRAME = 64 * 1024
MAX_CHANNELS = 1000


class _Closed(Exception):
    def __init__(self, code: int, reason: str) -> None:
        super().__init__(reason)
        self.code = code
        self.reason = reason


def _authenticate(server: Server, ws: WebSocket, registry: Registry) -> tuple[int, dict[str, Any]]:
    """The user id and context of the connection (in a worker thread)."""
    from modora.orm import SUPERUSER_ID, Environment

    with registry.cursor() as cr:
        root = Environment(cr, SUPERUSER_ID, {}, su=True)
        authorization = ws.headers.get("authorization", "")
        scheme, _, credentials = authorization.partition(" ")
        if authorization and scheme.lower() == "bearer":
            try:
                uid = root["sys.api_key"]._authenticate(credentials.strip())
            except Exception as exc:
                raise Unauthorized("Invalid API key") from exc
        else:
            origin = ws.headers.get("origin")
            if origin and (urlsplit(origin).hostname or "").lower() != server.request_host(ws):
                raise _Closed(4403, "Cross-origin connection refused")
            token = ws.cookies.get(SESSION_COOKIE)
            session = root["sys.session"]._lookup(token) if token else None
            if not session:
                raise Unauthorized()
            uid = session.user_id.id
        user = root["auth.user"].browse(uid)
        return uid, {"lang": user.lang or "en_US", "tz": user.tz or "UTC"}


def _subscribe(
    server: Server,
    ws: WebSocket,
    registry: Registry,
    channels: list[str],
    last: int | None,
    follow: Callable[[list[str]], None],
) -> tuple[list[str], list[dict[str, Any]], int]:
    """Check the session and the channels, and ``follow`` those allowed; returns (allowed,
    backlog, last id). The backlog is read once they are followed, in a transaction of its own:
    a message committed meanwhile comes twice rather than never."""
    from modora.orm import Environment

    uid, context = _authenticate(server, ws, registry)
    hub = server.bus.get(registry.database)
    while True:
        seen = hub.revocations
        with registry.cursor() as cr:
            allowed = Environment(cr, uid, context)["sys.bus"]._check_channels(channels)
        follow(allowed)
        if hub.revocations == seen:  # else a channel may have been taken away in between
            break
    with registry.cursor() as cr:
        messages, top = Environment(cr, uid, context)["sys.bus"]._since(allowed, last)
    return allowed, messages, top


async def serve_websocket(server: Server, ws: WebSocket) -> None:
    """Serve one bus connection until the client goes away."""
    try:
        db = await run_in_threadpool(server.select_database, ws)
        if not db:
            raise _Closed(4404, "No database selected")
        registry = await run_in_threadpool(server.registry, db)
        uid, _context = await run_in_threadpool(_authenticate, server, ws, registry)
    except _Closed as exc:
        await ws.close(code=exc.code, reason=exc.reason)
        return
    except NotFound as exc:
        await ws.close(code=4404, reason=str(exc))
        return
    except HTTPError as exc:
        await ws.close(code=4401 if exc.status == 401 else 4403, reason=str(exc))
        return
    except PoolFull:
        await ws.close(code=1013, reason="Try again later")
        return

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
                subscription.tell(frame["presence"])
                continue
            requested = frame.get("subscribe") if isinstance(frame, dict) else None
            last = frame.get("last") if isinstance(frame, dict) else None
            if (
                not isinstance(requested, list)
                or len(requested) > MAX_CHANNELS
                or not all(isinstance(c, str) for c in requested)
                or not (last is None or type(last) is int)
            ):
                raise _Closed(4400, 'Expected {"subscribe": [channels], "last": id}')
            answered.clear()
            try:
                allowed, backlog, top = await run_in_threadpool(
                    _subscribe, server, ws, registry, requested, last, subscription.update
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
