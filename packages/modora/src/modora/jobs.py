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
* **crons:** the dispatcher queues a job for every due ``sys.cron`` on each wake;
* **lost workers:** a worker holds a lock in the database for as long as it is connected
  (PostgreSQL). The jobs of a worker whose lock is gone are queued again within half a minute;
  those of a worker without a lock (SQLite, ``--once``) when they started longer ago than
  ``timeout``.

Tests run the jobs a transaction queued with :func:`modora.tests.run_jobs`, inside that
transaction.
"""

from __future__ import annotations

import logging
import os
import random
import socket
import threading
import time
import traceback
import uuid
from collections.abc import Iterable, Mapping, Sequence
from datetime import timedelta
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa

from modora import error_log
from modora.db import Cursor, Database
from modora.db.errors import is_retryable
from modora.db.listen import Listener, is_alive
from modora.exceptions import AccessError, UserError
from modora.modules.loader import DatabaseOutdated
from modora.orm import SUPERUSER_ID, Environment
from modora.orm.fields import Datetime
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
GONE_AFTER = 10.0
"""A worker is gone when its lock is free for as long as this."""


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
        raise AccessError(f"{records._name}.{values['method']} does not run as a job.")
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


class JobRunner:
    """Runs the jobs and crons of some databases with ``concurrency`` threads.

    ``targets`` are what :class:`~modora.modules.Registries` opens (URLs or databases).
    ``queues`` limits the queues served (default: all).
    """

    def __init__(
        self,
        registries: Registries,
        targets: Sequence[str | Database],
        *,
        concurrency: int = 1,
        queues: Iterable[str] | None = None,
        poll_interval: float = 1.0,
        timeout: float = 3600.0,
    ) -> None:
        if concurrency < 1:
            raise ValueError("concurrency must be at least 1")
        self.registries = registries
        self.targets = list(targets)
        self.concurrency = concurrency
        self.queues = sorted(set(queues)) if queues else None
        self.poll_interval = poll_interval
        self.timeout = timeout
        self.name = f"{WORKER}:{uuid.uuid4().hex[:8]}"
        """The runner's name while it serves and holds the lock of that name."""
        self._listeners: dict[int, Listener] = {}
        self._gone: dict[int, dict[str, float]] = {}
        self._stop = threading.Event()
        self._work = threading.Condition()
        self._last_recovery: dict[int, float] = {}
        self._memory = FreeMemory()
        error_log.install()

    # ------------------------------------------------------------ steps
    def registry(self, target: str | Database) -> Registry:
        return self.registries.get(target)

    def _worker_of(self, registry: Registry) -> str:
        """The name a job is claimed with: the runner's own once others can see it is alive."""
        listener = self._listeners.get(id(registry.database))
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
            job_id = cr.execute(stmt).scalar()
            cr.commit()
            return int(job_id) if job_id is not None else None
        except Exception as exc:
            if is_retryable(exc):  # another worker took it meanwhile
                return None
            raise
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
        before = self._gone.get(id(registry.database), {})
        free_since = {name: before.get(name, now) for name in free}
        self._gone[id(registry.database)] = free_since
        return [name for name, since in free_since.items() if now - since >= GONE_AFTER], alive

    def run_pending(self, limit: int | None = None) -> int:
        """Queue due crons, then run due jobs until none is left (or ``limit`` ran), in this
        thread; returns how many jobs ran."""
        ran = 0
        for target in self.targets:
            registry = self.registry(target)
            self.schedule_crons(registry)
            while limit is None or ran < limit:
                job_id = self.claim(registry)
                if job_id is None:
                    break
                self.run_job(registry, job_id)
                ran += 1
        return ran

    # ------------------------------------------------------------ serving
    def _work_once(self) -> bool:
        for target in self.targets:
            try:
                registry = self.registry(target)
                job_id = self.claim(registry)
            except DatabaseOutdated:
                continue  # logged once; its jobs wait for the upgrade
            except Exception:
                _logger.exception("claiming a job failed")
                continue
            if job_id is not None:
                self.run_job(registry, job_id)
                return True
        return False

    def _worker(self) -> None:
        while not self._stop.is_set():
            if self._work_once():
                continue
            with self._work:
                self._work.wait(self.poll_interval)

    def serve(self) -> None:
        """Run until :meth:`stop`: worker threads plus this thread, which listens for new
        jobs, queues due crons and recovers lost jobs."""
        self._stop.clear()
        listeners = [
            Listener(self.registry(target).database, "sys_job", interval=self.poll_interval,
                     alive=self.name)
            for target in self.targets
        ]  # fmt: skip
        for listener in listeners:
            listener.open()
            self._listeners[id(listener.database)] = listener
        threads = [
            threading.Thread(target=self._worker, name=f"modora-job-{n}", daemon=True)
            for n in range(self.concurrency)
        ]
        for thread in threads:
            thread.start()
        try:
            while not self._stop.is_set():
                for target in self.targets:
                    try:
                        registry = self.registry(target)
                        if self.schedule_crons(registry):
                            self._wake()
                        self._maybe_recover(registry)
                    except DatabaseOutdated:
                        continue
                    except Exception:
                        _logger.exception("scheduling crons failed")
                slice_ = 5.0 / max(len(listeners), 1)
                for listener in listeners:
                    if listener.wait(slice_ if listener.notifies else self.poll_interval):
                        self._wake()
                    if self._stop.is_set():
                        break
        finally:
            self._stop.set()
            self._wake()
            for thread in threads:
                thread.join(timeout=30)
            self._listeners.clear()
            for listener in listeners:  # last: others may take what still runs from now on
                listener.close()

    def _maybe_recover(self, registry: Registry) -> None:
        now = time.monotonic()
        key = id(registry.database)
        if now - self._last_recovery.get(key, -RECOVER_EVERY) >= RECOVER_EVERY:
            self._last_recovery[key] = now
            self.recover(registry)

    def _wake(self) -> None:
        with self._work:
            self._work.notify_all()

    def stop(self) -> None:
        """Ask :meth:`serve` to finish (the running jobs complete first)."""
        self._stop.set()
        self._wake()
