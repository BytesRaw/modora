# SPDX-License-Identifier: Apache-2.0
"""Team chat at scale on PostgreSQL (PLAN P17.8): 1,000,000 messages in 200 rooms, 5,000 people
in one of them and online, 100 messages a second.

Each case has a target (ARCHITECTURE §9.9), met on the development server (docs/benchmarks.md).
A case above its target is named; one above ``LIMIT`` times it fails the suite, in CI too: times
do not carry over between machines, but a query that stopped using its index, or work that
grew with the number of members, costs more than that. ``MODORA_BENCH_DISCUSS_MESSAGES`` makes
a smaller run (targets still apply).
"""

from __future__ import annotations

import itertools
import multiprocessing
import os
import tempfile
import time
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import flows as reference
from bench_core import report, suite

from modora.db import Database, errors
from modora.modules import Loader
from modora.orm import SUPERUSER_ID, Command, Environment
from modora.presence import beat
from modora.tools import sql

MESSAGES = int(os.environ.get("MODORA_BENCH_DISCUSS_MESSAGES", "1000000"))
ROOMS = 200
PEOPLE = 5_000
RATE = 100
"""Messages a second."""
ROUNDS = 8
LIMIT = 3
"""Above this many times its target a case fails."""
WORKERS = 4
"""Server processes."""

WORDS = (
    "order", "invoice", "leaflet", "meeting", "friday", "customer", "price", "offer", "truck",
    "pallet", "station", "coffee", "budget", "draft", "answer", "sample", "colour", "window",
    "report", "deadline", "holiday", "printer", "contract", "delivery", "warehouse", "question",
)  # fmt: skip


def bench_discuss(url: str, suite_name: str) -> None:
    suite(suite_name)
    print(f"{suite_name}: {MESSAGES:,} messages in {ROOMS} rooms, {PEOPLE:,} people online")
    above: list[str] = []
    failed: list[str] = []

    def case(label: str, target: float, run: Callable[[], Any], repeat: int = 7) -> None:
        # the fastest run: other programs on the machine only make a run slower
        run()  # the statement is compiled and its pages are read once
        seconds = float("inf")
        for _ in range(repeat):
            start = time.perf_counter()
            run()
            seconds = min(seconds, time.perf_counter() - start)
        report(f"{label} (target {target:g} ms)", seconds)
        if seconds * 1000 > target:
            above.append(f"{label}: {seconds * 1000:.1f} ms, target {target:g} ms")
        if seconds * 1000 > LIMIT * target:
            failed.append(above[-1])

    with (
        tempfile.TemporaryDirectory(prefix="modora-discuss-") as folder,
        reference.shop_database(url, Path(folder), ["discuss"]) as registry,
    ):
        rooms, people = _populate(registry)
        me = people[0]
        hall = rooms[0]
        cr = registry.cursor()
        env = Environment(cr, me, {"lang": "en_US", "tz": "UTC"})
        room = env["discuss.room"]

        def fresh(run: Callable[[], Any]) -> Callable[[], Any]:
            def call() -> Any:
                env.invalidate_all()
                return run()

            return call

        case("overview of 200 rooms with unread counts", 150, fresh(room.overview))
        case("latest page of a room", 40, fresh(room.browse(hall).history))
        middle = MESSAGES // 2
        case("page around a message", 40, fresh(lambda: room.browse(hall).history(around=middle)))
        # a word only a few messages hold, two words, and one that every tenth message holds
        assert len(room.find_messages("needle")) == 10
        case("search: rare word", 50, fresh(lambda: room.find_messages("needle")))
        case("search: two words", 50, fresh(lambda: room.find_messages("warehouse coffee")))
        case("search: common word", 50, fresh(lambda: room.find_messages("friday")))
        case("search: word nobody wrote", 50, fresh(lambda: room.find_messages("zeppelin")))
        case(
            "search in one room", 50, fresh(lambda: room.browse(hall).find_messages("needle", hall))
        )
        cr.rollback()
        cr.close()

        # everybody's browser says it is there, every 15 seconds
        case(f"presence of {PEOPLE:,} people", 1_000,
             lambda: beat(registry.database, people, people), repeat=3)  # fmt: skip

        # one message a request from four worker processes, as fast as they come: a fourth in
        # the room of everybody, the others all over (the messages of one room wait for each
        # other, the commit included)
        numbers = itertools.count(1)
        with ProcessPoolExecutor(
            WORKERS, multiprocessing.get_context("spawn"), _start_worker,
            (url, registry.database.schema, folder),
        ) as pool:  # fmt: skip

            def second() -> None:
                jobs = []
                for i in itertools.islice(numbers, RATE):
                    author, room_id = (
                        (people[i % 50], hall) if i % 4 == 0 else (me, rooms[i % ROOMS])
                    )
                    jobs.append((author, room_id, f"Message {i} about the delivery"))
                list(pool.map(_post, jobs))

            case(f"{RATE} messages, 25 of them to {PEOPLE:,} members", 1_000, second, ROUNDS)
    if above:
        print("above target:\n  " + "\n  ".join(above))
    if failed:
        raise SystemExit(f"above {LIMIT} times the target:\n  " + "\n  ".join(failed))


_worker: Any = None
"""The registry of a worker process."""


def _start_worker(url: str, schema: str | None, folder: str) -> None:
    global _worker
    _worker = Loader(Database(url, schema=schema), data_dir=Path(folder) / "data").registry()


def _post(job: tuple[int, int, str]) -> None:
    author, room_id, text = job
    for _attempt in range(3):  # as the server does: one author twice at once writes one row
        try:
            with _worker.cursor() as cr:
                env = Environment(cr, author, {"lang": "en_US"})
                env["discuss.room"].browse(room_id).post(text)
                cr.commit()
            return
        except errors.SerializationFailure:
            continue
    raise RuntimeError("posting failed three times")


def _populate(registry: Any) -> tuple[list[int], list[int]]:
    """The people, the rooms (all in the first, a few hundred in each other) and messages."""
    with registry.cursor() as cr:
        env = Environment(cr, SUPERUSER_ID, {}, su=True)
        group = env.ref("base.group_user").id
        first = env["auth.user"].create(
            {"name": "Person 0", "login": "p0", "group_ids": [Command.link(group)]}
        )
        env.flush_all()
        # the others are written as rows: 5,000 passwords and contacts are not what is measured
        cr.execute(sql(
            "INSERT INTO auth_user (name, login, active, company_id, contact_id)"
            " SELECT 'Person ' || n, 'p' || n, true, u.company_id, u.contact_id"
            " FROM auth_user u, generate_series(1, :last) n WHERE u.id = :one"
        ), {"last": PEOPLE - 1, "one": first.id})  # fmt: skip
        people = list(cr.execute(sql(
            "SELECT id FROM auth_user WHERE login ~ '^p[0-9]+$' ORDER BY id")).scalars())  # fmt: skip
        rooms = env["discuss.room"].create(
            [{"name": f"Room {i}", "kind": "open"} for i in range(ROOMS)]
        ).ids  # fmt: skip
        env.flush_all()
        cr.execute(sql(
            "INSERT INTO discuss_member (room_id, user_id, role, notify, muted, pinned, last_read_id)"
            " SELECT r.id, u.id, 'member', 'all', false, false, 0"
            " FROM discuss_room r, auth_user u"
            " WHERE u.id = ANY(:people) AND r.id = ANY(:rooms)"
            " AND (r.id = :hall OR u.id = :me OR (u.id + r.id) % 25 = 0)"
        ), {"people": people, "rooms": rooms, "hall": rooms[0], "me": people[0]})  # fmt: skip
        # the indexes afterwards: filling them row by row would take minutes
        indexes = cr.execute(sql(
            "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = current_schema()"
            " AND tablename = 'discuss_message' AND indexname NOT LIKE '%pkey'"
        )).all()  # fmt: skip
        for name, _definition in indexes:
            cr.execute(sql(f'DROP INDEX "{name}"'))
        cr.execute(sql(
            "INSERT INTO discuss_message (room_id, author_id, date, text, body, source, everyone)"
            " SELECT (CAST(:rooms AS int[]))[1 + (n * 7) % :nrooms],"
            " (CAST(:people AS int[]))[1 + n % :npeople],"
            " now() at time zone 'utc' - make_interval(secs => (:count - n) * 20),"
            " t.text, '<p>' || t.text || '</p>', true, false"
            " FROM generate_series(1, :count) n, LATERAL (SELECT"
            " (CAST(:words AS text[]))[1 + abs(hashint4(n)) % :nwords] || ' ' ||"
            " (CAST(:words AS text[]))[1 + abs(hashint4(n + 10000000)) % :nwords] || ' ' ||"
            " (CAST(:words AS text[]))[1 + abs(hashint4(n + 20000000)) % :nwords] || ' ' || md5(n::text) ||"
            " CASE WHEN n % (:count / 10) = 0 THEN ' needle' ELSE '' END AS text) t"
        ), {"rooms": rooms, "nrooms": ROOMS, "people": people, "npeople": PEOPLE,
            "count": MESSAGES, "words": list(WORDS), "nwords": len(WORDS)})  # fmt: skip
        cr.execute(sql("SET LOCAL maintenance_work_mem = '256MB'"))
        for _name, definition in indexes:
            cr.execute(sql(definition))
        # half of the rooms are read to the end, the others are behind
        cr.execute(sql(
            "UPDATE discuss_member SET last_read_id ="
            " (SELECT max(id) FROM discuss_message) - (room_id % 2) * 100000"
        ))  # fmt: skip
        cr.commit()
    with registry.database.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        for table in ("discuss_message", "discuss_member", "auth_user"):
            conn.execute(sql(f"VACUUM ANALYZE {table}"))
    return rooms, people
