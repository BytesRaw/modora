# SPDX-License-Identifier: Apache-2.0
"""Job workers: run queued ``sys.job`` rows and due ``sys.cron`` actions (ARCHITECTURE §9.1).

::

    orders.with_delay(priority=5, eta=timedelta(minutes=5)).action_send_confirmation()

queues a job (:class:`modora.addons.base.models.sys_job.SysJob`). ``modora jobs`` runs a
:class:`JobRunner`:

* **claim:** ``UPDATE sys_job SET state = 'started' WHERE id = (SELECT id … WHERE state =
  'pending' AND eta <= now ORDER BY priority, eta, id LIMIT 1 FOR UPDATE SKIP LOCKED)``,
  committed at once. ``SKIP LOCKED`` lets PostgreSQL workers claim different jobs in
  parallel; SQLite has one writer at a time, so the statement is atomic there anyway;
* **run:** in a new transaction, as the job's user and company, then mark it ``done`` in that
  same transaction, so the job's changes and its state commit together;
* **fail:** roll back, then record the traceback and either queue the next attempt (after
  10 s, 20 s, 40 s … at most an hour; :class:`RetryableJobError` chooses the delay) or, after
  ``max_retries`` failures or on a :class:`~modora.exceptions.UserError`, set ``failed``;
* **wake:** on PostgreSQL ``NOTIFY sys_job`` (sent when a transaction that queued jobs commits)
  wakes the workers at once; on SQLite they poll every second;
* **crons:** a worker queues a job for every ``sys.cron`` that is due;
* **many databases:** one thread, the dispatcher, asks each database when its next job or cron is
  due: a small query over the connection that listens, for which nothing of the database has to
  be loaded. The worker threads serve the databases with something due in turns: the one with the
  fewest running jobs first, and the last free thread only takes a job of a database that has none
  running, so a full queue does not hold up the others. A turn is five seconds of work, or one longer
  job; then the connections to that database are closed. A database is unloaded when only
  scheduled actions ran, or ``idle`` seconds after the last other job, or when :data:`LOADED`
  others have work; the one listening connection stays;
* **lost workers:** a worker holds a lock in the database for as long as it is connected
  (PostgreSQL). The jobs of a worker whose lock is gone are queued again within half a minute;
  those of a worker without a lock (SQLite, ``--once``) when they started longer ago than
  ``timeout``.

Tests run the jobs a transaction queued with :func:`modora.tests.run_jobs`, inside that
transaction.
"""

from __future__ import annotations

import gc
import logging
import math
import os
import random
import selectors
import socket
import sys
import threading
import time
import traceback
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from sqlalchemy.exc import SQLAlchemyError

from modora import error_log
from modora.db import Cursor, Database
from modora.db.errors import DatabaseError, is_retryable
from modora.db.listen import Listener, is_alive
from modora.exceptions import AccessError, UserError
from modora.modules.discovery import ModuleError
from modora.modules.loader import DatabaseNewer, DatabaseOutdated
from modora.orm import SUPERUSER_ID, Environment
from modora.orm.fields import Datetime
from modora.tools.i18n import _
from modora.tools.memory import FreeMemory

if TYPE_CHECKING:
    from modora.modules import Registries
    from modora.orm import Registry
    from modora.orm.models import BaseModel

__all__ = ["DelayedRecordset", "JobRunner", "RetryableJobError", "perform"]

_logger = logging.getLogger(__name__)

WORKER = f"{socket.gethostname()}:{os.getpid()}"
MAX_DELAY = 3600
CONFLICT_RETRIES = 5
RECOVER_EVERY = 15.0
"""Seconds between two looks for jobs whose worker is gone."""
CLAIM_TRIES = 5
TURN = 5.0
"""Seconds a thread stays with one database while others wait: long enough for the hourly
scheduled actions, so that one can be unloaded before the next is loaded; short enough for who
waits behind a full queue."""
LOOK_EVERY = 15.0
"""Seconds between two looks at a database that says nothing (PostgreSQL)."""
LOADED = 16
"""Databases loaded at a time (or two per thread): a process stays about as large as it once was,
so the one unused for longest makes room."""
COLLECT_AFTER = 4
"""Databases unloaded before their memory is collected while there is work."""
LIST_EVERY = 20.0
"""Seconds between two looks for databases that were added or dropped."""
GONE_AFTER = 10.0
"""A worker is gone when its lock is free for as long as this."""


_JOB = sa.table("sys_job", sa.column("state", sa.String()), sa.column("queue", sa.String()),
                sa.column("eta", sa.DateTime()), sa.column("worker", sa.String()))  # fmt: skip
_CRON = sa.table(
    "sys_cron", sa.column("active", sa.Boolean()), sa.column("nextcall", sa.DateTime())
)


class RetryableJobError(Exception):
    """Raise from a job to have it tried again after ``seconds`` (default: the usual backoff).

    It counts as a failure towards ``max_retries``.
    """

    def __init__(self, message: str = "", seconds: float | None = None) -> None:
        super().__init__(message)
        self.seconds = seconds


def backoff(retry: int) -> float:
    """Seconds before attempt ``retry + 1``: 10, 20, 40 … at most an hour."""
    return float(min(10 * 2 ** max(retry - 1, 0), MAX_DELAY))


class DelayedRecordset:
    """``records.with_delay(...)``: calling a method on it queues a job and returns it."""

    __slots__ = ("_options", "_records")

    def __init__(self, records: BaseModel, options: Mapping[str, Any]) -> None:
        self._records = records
        self._options = dict(options)

    def __getattr__(self, method: str) -> Any:
        records = self._records
        if method.startswith("__") or not callable(getattr(type(records), method, None)):
            raise AttributeError(f"{records._name} has no method {method!r}")
        if "sys.job" not in records.env.registry:
            raise RuntimeError("jobs need the base module (sys.job)")

        def queue(*args: Any, **kwargs: Any) -> Any:
            return records.env["sys.job"]._enqueue(records, method, args, kwargs, **self._options)

        return queue

    def __repr__(self) -> str:
        return f"<delayed {self._records!r}>"


# ---------------------------------------------------------------- running one job


def _job_env(cr: Cursor, values: Mapping[str, Any]) -> Environment:
    from modora.addons.base.models.sys_job import decode_value

    uid = values["user_id"] or SUPERUSER_ID
    context = dict(values["context"] or {})
    if values["company_id"]:
        context["allowed_company_ids"] = [values["company_id"]]
    # jobs may handle their last failure themselves (e.g. mark an email failed)
    context["job_final_attempt"] = (values["retry"] or 0) >= (values["max_retries"] or 0)
    context = decode_value(Environment(cr, SUPERUSER_ID, {}, su=True), context)
    return Environment(cr, uid, context, su=uid == SUPERUSER_ID)


_FIELDS = ["model", "method", "record_ids", "args", "kwargs", "context", "user_id",
           "company_id", "retry", "max_retries", "state"]  # fmt: skip


def _values(root: Environment, job_id: int) -> dict[str, Any]:
    job = root["sys.job"].browse(job_id)
    job.invalidate_recordset()
    return job.read(_FIELDS)[0]


def perform(cr: Cursor, job_id: int) -> Any:
    """Run job ``job_id`` on ``cr`` (no commit) and mark it done; returns the result."""
    from modora.addons.base.models.sys_job import decode_value, encode_value
    from modora.orm import live

    live.sync(cr.registry, cr)
    root = Environment(cr, SUPERUSER_ID, {}, su=True)
    values = _values(root, job_id)
    env = _job_env(cr, values)
    records = env[values["model"]].browse(values["record_ids"] or [])
    args = decode_value(env, values["args"] or [])
    kwargs = decode_value(env, values["kwargs"] or {})
    allowed = type(records)._job_methods
    if allowed is not None and values["method"] not in allowed:
        raise AccessError(
            _(
                "{records}.{values} does not run as a job.",
                records=records._name,
                values=values["method"],
            )
        )
    result = getattr(records, values["method"])(*args, **kwargs)
    try:
        stored = encode_value(result)
        from modora.tools import json as fast_json

        fast_json.dumps(stored)
    except (TypeError, ValueError):
        stored = repr(result)
    root["sys.job"].browse(job_id).write(
        {"state": "done", "date_done": Datetime.now(), "result": stored, "exc_info": False}
    )
    env.flush_all()
    return result


def record_failure(cr: Cursor, job_id: int, exc: BaseException) -> str:
    """Store the failure of job ``job_id`` (after a rollback); returns its new state."""
    root = Environment(cr, SUPERUSER_ID, {}, su=True)
    values = _values(root, job_id)
    retry = (values["retry"] or 0) + 1
    text = "".join(traceback.format_exception(exc))
    final = isinstance(exc, UserError) or retry > (values["max_retries"] or 0)
    if isinstance(exc, RetryableJobError):
        final = retry > (values["max_retries"] or 0)
    changes: dict[str, Any] = {"retry": retry, "exc_info": text, "date_done": False}
    if final:
        changes.update(state="failed", date_done=Datetime.now())
    else:
        delay = exc.seconds if isinstance(exc, RetryableJobError) and exc.seconds else None
        if delay is None:
            delay = 1.0 if is_retryable(exc) else backoff(retry)
        changes.update(state="pending", eta=Datetime.now() + timedelta(seconds=delay))
    root["sys.job"].browse(job_id).write(changes)
    root.flush_all()
    return changes["state"]


# ---------------------------------------------------------------- the runner


@dataclass(eq=False)
class _Served:
    """What a serving runner knows of one database. ``ready``, ``running`` and ``turn`` belong to
    the runner's lock, the rest to the dispatcher."""

    target: str | Database
    listener: Listener
    ready: bool = False
    """Something is due: the workers may claim."""
    running: int = 0
    turn: float = 0.0
    """When a worker came by last."""
    used: float = -math.inf
    """When it had work last, scheduled actions aside."""
    wanted: bool = False
    """Its work is more than scheduled actions."""
    look_at: float = 0.0
    quiet: bool = False
    """The last look, after the last work, found nothing due."""
    cron_due: bool = False
    failing: bool = False

    @property
    def name(self) -> str:
        return self.listener.database.name


class JobRunner:
    """Runs the jobs and crons of some databases with ``concurrency`` threads.

    ``targets`` are what :class:`~modora.modules.Registries` opens (URLs or databases), or a
    function that lists them, asked again every :data:`LIST_EVERY` seconds. ``queues`` limits the
    queues served (default: all). With several databases, one without work for ``idle`` seconds is
    unloaded (0: never).
    """

    def __init__(
        self,
        registries: Registries,
        targets: Sequence[str | Database] | Callable[[], Sequence[str | Database]],
        *,
        concurrency: int = 1,
        queues: Iterable[str] | None = None,
        poll_interval: float = 1.0,
        timeout: float = 3600.0,
        idle: float = 0.0,
    ) -> None:
        if concurrency < 1:
            raise ValueError("concurrency must be at least 1")
        self.registries = registries
        self._list: Callable[[], Sequence[str | Database]] = (
            targets if callable(targets) else lambda: targets
        )
        self.concurrency = concurrency
        self.queues = sorted(set(queues)) if queues else None
        self.poll_interval = poll_interval
        self.timeout = timeout
        self.idle = idle
        self.name = f"{WORKER}:{uuid.uuid4().hex[:8]}"
        """The runner's name while it serves and holds the lock of that name."""
        self._listeners: dict[str, Listener] = {}
        self._gone: dict[str, dict[str, float]] = {}
        self._stop = threading.Event()
        self._ended = threading.Event()  # nothing runs: not started, or finished
        self._ended.set()
        self._work = threading.Condition()
        self._served: dict[str, _Served] = {}
        self._last_recovery: dict[str, float] = {}
        self._doorbell: socket.socket | None = None
        self._unloaded = 0  # databases since the last garbage collection
        self._question = self._what_is_due()
        self._memory = FreeMemory()
        error_log.install()

    @property
    def targets(self) -> list[str | Database]:
        """The databases to serve now."""
        return list(self._list())

    # ------------------------------------------------------------ steps
    def registry(self, target: str | Database) -> Registry:
        return self.registries.get(target)

    def _worker_of(self, registry: Registry) -> str:
        """The name a job is claimed with: the runner's own once others can see it is alive."""
        listener = self._listeners.get(registry.database.name)
        return self.name if listener is not None and listener.holds else WORKER

    def claim(self, registry: Registry) -> int | None:
        """Mark the next due job ``started`` and commit; returns its id."""
        if "sys.job" not in registry:
            return None
        table = registry["sys.job"]._sa_table
        now = Datetime.now()
        conditions = [table.c.state == "pending", table.c.eta <= now]
        if self.queues:
            conditions.append(table.c.queue.in_(self.queues))
        candidate = (
            sa.select(table.c.id)
            .where(*conditions)
            .order_by(table.c.priority, table.c.eta, table.c.id)
            .limit(1)
            .with_for_update(skip_locked=True)
            .scalar_subquery()
        )
        stmt = (
            sa.update(table)
            .where(table.c.id == candidate, table.c.state == "pending")
            .values(
                state="started", date_started=now, worker=self._worker_of(registry), write_date=now
            )
            .returning(table.c.id)
        )
        cr = registry.cursor(immediate=True)
        try:
            for _ in range(CLAIM_TRIES):
                try:
                    job_id = cr.execute(stmt).scalar()
                    cr.commit()
                    return int(job_id) if job_id is not None else None
                except Exception as exc:
                    if not is_retryable(exc):
                        raise
                    cr.rollback()  # another worker took that one meanwhile: there may be more
            return None
        finally:
            cr.close()

    def run_job(self, registry: Registry, job_id: int) -> str:
        """Run a claimed job; returns its final state (``done``, ``pending``, ``failed``).

        Serialization failures and lock timeouts run the job again at once (up to 5 times,
        with random backoff), like HTTP requests; other errors are recorded on the job.
        """
        started = time.monotonic()
        cr = registry.cursor(immediate=True)
        cr.releasable = True  # a job that calls another service commits first (cr.outside)
        try:
            attempt = 0
            while True:
                try:
                    if attempt and not self._still_ours(cr, registry, job_id):
                        _logger.warning("job %s was given to another worker", job_id)
                        return "lost"
                    perform(cr, job_id)
                    cr.commit()
                    _logger.debug("job %s done", job_id)
                    return "done"
                except Exception as exc:
                    if cr.closed:  # it called another service and got no connection back
                        cr = registry.cursor(immediate=True)
                        cr.releasable = True
                    cr.rollback()
                    if is_retryable(exc) and attempt < CONFLICT_RETRIES:
                        attempt += 1
                        time.sleep(random.uniform(0, min(0.05 * 2**attempt, 1.0)))
                        continue
                    state = record_failure(cr, job_id, exc)
                    cr.commit()
                    log = _logger.error if state == "failed" else _logger.warning
                    table = registry["sys.job"]._sa_table
                    name = cr.execute(sa.select(table.c.name).where(table.c.id == job_id)).scalar()
                    cr.commit()
                    with error_log.origin(registry, "job", f"{name} (job {job_id})"):
                        log("job %s failed (%s): %s", job_id, state, exc, exc_info=exc)
                    return state
        finally:
            cr.close()
            self._memory.after(seconds=time.monotonic() - started)

    def _still_ours(self, cr: Cursor, registry: Registry, job_id: int) -> bool:
        """Whether nobody took this runner for lost and queued the job again."""
        table = registry["sys.job"]._sa_table
        row = cr.execute(
            sa.select(table.c.state, table.c.worker).where(table.c.id == job_id)
        ).first()
        return row is not None and row.state == "started" and row.worker in (self.name, WORKER)

    def schedule_crons(self, registry: Registry) -> int:
        """Queue the due crons of a database; returns how many."""
        if "sys.cron" not in registry:
            return 0
        try:
            with registry.cursor(immediate=True) as cr:
                return Environment(cr, SUPERUSER_ID, {}, su=True)["sys.cron"]._schedule_due()
        except Exception as exc:
            if is_retryable(exc):  # another process scheduled them
                return 0
            raise

    def recover(self, registry: Registry) -> int:
        """Queue again the jobs of workers that are gone: those whose lock was free at two
        looks at least :data:`GONE_AFTER` seconds apart, and those without a lock whose job
        started longer than ``timeout`` ago. Returns how many jobs."""
        if "sys.job" not in registry:
            return 0
        table = registry["sys.job"]._sa_table
        limit = Datetime.now() - timedelta(seconds=self.timeout)
        with registry.cursor(immediate=True) as cr:
            gone, alive = self._workers(cr, registry)
            result = cr.execute(
                sa.update(table)
                .where(
                    table.c.state == "started",
                    sa.or_(
                        table.c.worker.in_(gone),
                        sa.and_(
                            table.c.date_started < limit,
                            sa.func.coalesce(table.c.worker, "").not_in(alive),
                        ),
                    ),
                )
                .values(
                    state="pending",
                    retry=table.c.retry + 1,
                    exc_info="The worker running this job stopped before it finished.",
                )
            )
            count = int(result.rowcount or 0)  # type: ignore[attr-defined]
        if count:
            _logger.warning("requeued %d jobs of lost workers", count)
        return count

    def _workers(self, cr: Cursor, registry: Registry) -> tuple[list[str], list[str]]:
        """The workers with started jobs that are gone, and those that are certainly there."""
        if cr.dialect != "postgresql":
            return [], []
        table = registry["sys.job"]._sa_table
        stmt = sa.select(table.c.worker).where(table.c.state == "started").distinct()
        named = [name for name in cr.execute(stmt).scalars() if name and name.count(":") >= 2]
        alive = [name for name in named if name == self.name or is_alive(cr, name)]
        now = time.monotonic()
        free = set(named).difference(alive)
        # (a connection that broke for a moment is not a worker that is gone)
        before = self._gone.get(registry.database.name, {})
        free_since = {name: before.get(name, now) for name in free}
        self._gone[registry.database.name] = free_since
        return [name for name, since in free_since.items() if now - since >= GONE_AFTER], alive

    def run_pending(self, limit: int | None = None) -> int:
        """Queue due crons, then run due jobs until none is left (or ``limit`` ran), in this
        thread; returns how many jobs ran."""
        ran = 0
        targets = self.targets
        for target in targets:
            try:
                registry = self.registry(target)
            except ModuleError as exc:
                if len(targets) == 1:
                    raise
                _logger.warning("no jobs of a database: %s", exc)
                continue
            self.schedule_crons(registry)
            while limit is None or ran < limit:
                job_id = self.claim(registry)
                if job_id is None:
                    break
                self.run_job(registry, job_id)
                ran += 1
        return ran

    # ------------------------------------------------------------ the workers
    def _next(self) -> _Served | None:
        """The database whose turn it is, counted as running a job (``None``: nothing to do, or
        only for threads that are kept for the others)."""
        with self._work:
            free = self.concurrency - sum(s.running for s in self._served.values())
            last = free <= 1 and self.concurrency > 1 and len(self._served) > 1
            waiting = [s for s in self._served.values() if s.ready and not (last and s.running)]
            if not waiting:
                return None
            chosen = min(waiting, key=lambda s: (s.running, s.turn))
            chosen.running += 1
            chosen.quiet = False
            chosen.turn = time.monotonic()
            self._make_room(chosen)
            return chosen

    def _make_room(self, chosen: _Served) -> None:
        """Unload another database when too many are loaded (the lock is held)."""
        if not self.idle or self._loaded(chosen) is not None:
            return
        loaded = [s for s in self._served.values() if self._loaded(s) is not None]
        if len(loaded) >= max(LOADED, 2 * self.concurrency):
            spare = [s for s in loaded if not s.running and isinstance(s.target, str)]
            if spare:
                self._discard(min(spare, key=lambda s: s.turn))

    def _loaded(self, served: _Served) -> Registry | None:
        return self.registries.peek(served.target)

    def _discard(self, served: _Served) -> None:
        self.registries.discard(served.target)
        self._unloaded += 1
        _logger.debug("%s unloaded", served.name)

    def _work_on(self, served: _Served) -> bool:
        """Run jobs of a database for a :data:`TURN`; ``False`` when none is left."""
        # seconds until the dispatcher looks again (another worker may be taking the job now)
        again = 0.05
        worked, more = False, True
        try:
            registry = self.registry(served.target)
            until = time.monotonic() + TURN  # loading it does not count: most finish in one turn
            if served.cron_due:
                served.cron_due = False
                if not self.schedule_crons(registry):
                    again = 1.0  # another worker has them, or they rest: no hurry to look
            while more and not self._stop.is_set():
                job_id = self.claim(registry)
                if job_id is None:
                    more = False
                    break
                worked = True
                self.run_job(registry, job_id)
                if time.monotonic() >= until:
                    break
        except (DatabaseOutdated, DatabaseNewer):
            more = False
            again = LOOK_EVERY  # logged once; its jobs wait for the upgrade
        except Exception:
            _logger.exception("claiming a job of %s failed", served.name)
            more = False
            again = 5.0
        finally:
            with self._work:
                served.running -= 1
                if worked and served.wanted:
                    served.used = time.monotonic()
                if not more and not served.running:
                    served.wanted = False
                if not more:
                    served.ready = False
                    served.look_at = time.monotonic() + again
                self._disconnect(served)
                self._work.notify_all()  # a thread kept for others may be free for this one
            if not more:
                self._ring()
        return more

    def _disconnect(self, served: _Served) -> None:
        """Close the pooled connections of a database nobody works on now (the lock is held): a
        server allows 100 by default, and one to each of many databases would use them up."""
        if served.running or len(self._served) < 2 or not isinstance(served.target, str):
            return
        registry = self._loaded(served)
        if registry is not None:
            registry.database.dispose()

    def _worker(self) -> None:
        while not self._stop.is_set():
            served = self._next()
            if served is not None:
                self._work_on(served)
                continue
            with self._work:
                if not self._stop.is_set():
                    self._work.wait(1.0)

    # ------------------------------------------------------------ the dispatcher
    def serve(self) -> None:
        """Run until :meth:`stop`: worker threads plus this thread, which watches the databases:
        when their next job or cron is due, and whether a worker of theirs is gone."""
        self._stop.clear()
        self._ended.clear()
        self._doorbell, bell = socket.socketpair()
        self._doorbell.setblocking(False)
        bell.setblocking(False)
        threads = [
            threading.Thread(target=self._worker, name=f"modora-job-{n}", daemon=True)
            for n in range(self.concurrency)
        ]
        for thread in threads:
            thread.start()
        listed_at = -LIST_EVERY
        try:
            while not self._stop.is_set():
                now = time.monotonic()
                if now - listed_at >= LIST_EVERY:
                    listed_at = now
                    self._follow_targets()
                for served in list(self._served.values()):
                    if self._heard(served) or served.look_at <= time.monotonic():
                        self._look(served)
                    self._unload(served)
                self._collect()
                due = min([s.look_at for s in self._served.values()] + [listed_at + LIST_EVERY])
                self._sleep(bell, due - time.monotonic())
        finally:
            self._stop.set()
            self._wake()
            for thread in threads:
                thread.join(timeout=30)
            self._listeners.clear()
            for served in self._served.values():  # last: others may take what still runs from now
                self._hang_up(served)
            self._served.clear()
            doorbell, self._doorbell = self._doorbell, None
            doorbell.close()
            bell.close()
            self._ended.set()

    def _follow_targets(self) -> None:
        """Take up new databases and let go of those that are gone."""
        try:
            targets = {t if isinstance(t, str) else f"{t.url}#{t.schema}": t for t in self.targets}
        except (DatabaseError, SQLAlchemyError) as exc:
            if not self._served:
                _logger.warning("the databases cannot be listed: %s", exc)
            return  # the server does not answer: the ones we know may come back with it
        for key in [key for key in self._served if key not in targets]:
            with self._work:
                served = self._served.pop(key)
            self._listeners.pop(served.name, None)
            self._hang_up(served)
            if isinstance(served.target, str):
                self.registries.discard(served.target)
            _logger.info("jobs of %s are no longer served", served.name)
        for key, target in targets.items():
            if key in self._served:
                continue
            database = Database(target, pool_size=1) if isinstance(target, str) else target
            listener = Listener(database, "sys_job", interval=self.poll_interval, alive=self.name)
            served = _Served(target, listener)
            self._listeners[served.name] = listener
            with self._work:
                self._served[key] = served

    @staticmethod
    def _hang_up(served: _Served) -> None:
        """Stop listening to a database, and close the connection made for it."""
        served.listener.close()
        if isinstance(served.target, str):
            served.listener.database.dispose()

    def _heard(self, served: _Served) -> bool:
        """Whether the database told of new jobs (nothing to look for while some are known)."""
        try:
            return served.listener.notified() and not served.ready
        except Exception as exc:
            self._failed(served, exc)
            return False

    def _failed(self, served: _Served, exc: Exception) -> None:
        """A database does not answer: said once, and asked again in a while."""
        log = _logger.debug if served.failing else _logger.warning
        log("the jobs of %s cannot be read: %s", served.name, str(exc).splitlines()[0])
        served.failing = True
        served.look_at = time.monotonic() + 5.0

    def _what_is_due(self) -> sa.Select[*tuple[Any, ...]]:
        """The question :meth:`_look` asks: the first pending job, the next scheduled action, the
        started jobs of other workers, and the first pending job of somebody."""
        pending = [_JOB.c.state == "pending"]
        if self.queues:
            pending.append(_JOB.c.queue.in_(self.queues))
        jobs = sa.select(sa.func.min(_JOB.c.eta)).where(*pending)
        others = sa.select(sa.func.count()).select_from(_JOB).where(
            _JOB.c.state == "started", _JOB.c.worker.is_distinct_from(self.name)
        )  # fmt: skip
        return sa.select(
            jobs.scalar_subquery(),
            sa.select(sa.func.min(_CRON.c.nextcall))
            .where(_CRON.c.active.is_(True))
            .scalar_subquery(),
            others.scalar_subquery(),
            jobs.where(_JOB.c.queue != "cron").scalar_subquery(),
        )

    def _look(self, served: _Served) -> None:
        """Ask a database when something is due, and wake the workers when it is now."""
        try:
            served.listener.open()  # first: what is queued from now on is heard
            eta, nextcall, started, asked = served.listener.fetch(self._question)[0]
        except Exception as exc:
            if _no_table(exc):  # no Modora database, or not yet
                served.look_at = time.monotonic() + LIST_EVERY
            else:
                self._failed(served, exc)
            return
        served.failing = False
        now = datetime.now(UTC).replace(tzinfo=None)
        every = LOOK_EVERY if served.listener.notifies else self.poll_interval
        served.wanted |= asked is not None and asked <= now  # until its work is done
        served.cron_due = nextcall is not None and nextcall <= now
        due = min((moment for moment in (eta, nextcall) if moment is not None), default=None)
        wait = every if due is None else (due - now).total_seconds()
        served.look_at = time.monotonic() + (min(every, wait) if wait > 0 else every)
        if started:
            self._maybe_recover(served)
        with self._work:
            served.quiet = wait > 0 and not served.running
            if wait <= 0:
                served.ready = True
                self._work.notify_all()

    def _maybe_recover(self, served: _Served) -> None:
        now = time.monotonic()
        if now - self._last_recovery.get(served.name, -RECOVER_EVERY) < RECOVER_EVERY:
            return
        self._last_recovery[served.name] = now
        with self._work:
            served.running += 1  # nobody closes the connections meanwhile
        try:
            if self.recover(self.registry(served.target)):
                served.look_at = 0.0
        except (DatabaseOutdated, DatabaseNewer):
            pass
        except Exception:
            _logger.exception("looking for lost jobs of %s failed", served.name)
        finally:
            with self._work:
                served.running -= 1
                self._disconnect(served)

    def _unload(self, served: _Served) -> None:
        """Give back the memory and the connections of a database without work for long."""
        if not self.idle or not isinstance(served.target, str) or len(self._served) < 2:
            return
        if time.monotonic() - served.used < self.idle:
            return
        with self._work:
            if served.running or served.ready or not served.quiet:
                return
            if self._loaded(served) is not None:
                self._discard(served)

    def _collect(self) -> None:
        """Free what was unloaded: a registry is full of cycles. A collection looks at the
        databases still loaded too, so it waits for a few of them or a quiet moment."""
        with self._work:
            quiet = not any(s.ready or s.running for s in self._served.values())
            if not self._unloaded or not (quiet or self._unloaded >= COLLECT_AFTER):
                return
            self._unloaded = 0
        gc.collect()
        self._memory.after(seconds=FreeMemory.SECONDS)

    def _sleep(self, bell: socket.socket, seconds: float) -> None:
        """Until a database has something to say, :meth:`_ring`, or ``seconds`` passed."""
        with selectors.DefaultSelector() as selector:
            selector.register(bell, selectors.EVENT_READ)
            for served in self._served.values():
                fileno = served.listener.fileno()
                if fileno is not None:
                    selector.register(fileno, selectors.EVENT_READ)
            if sys.platform == "win32":  # Ctrl+C does not end this wait there
                seconds = min(seconds, 1.0)
            selector.select(max(seconds, 0.0))
        with suppress(BlockingIOError):
            while bell.recv(1024):
                pass

    def _ring(self) -> None:
        """Have the dispatcher go round now."""
        doorbell = self._doorbell
        if doorbell is not None:
            with suppress(OSError):  # it is ringing already, or was taken down
                doorbell.send(b"!")

    def _wake(self) -> None:
        with self._work:
            self._work.notify_all()
        self._ring()

    def stop(self, wait: float = 0) -> bool:
        """Ask :meth:`serve` to finish (the running jobs complete first), and give it ``wait``
        seconds to: returns whether it has."""
        self._stop.set()
        self._wake()
        return self._ended.wait(wait)


def _no_table(exc: Exception) -> bool:
    """Whether a query failed because the database has no such table."""
    if getattr(exc, "sqlstate", None) == "42P01":  # undefined_table
        return True
    return "no such table" in str(exc)
