# SPDX-License-Identifier: Apache-2.0
"""P7.2 + P7.3: the job queue (``sys.job``, ``with_delay``, workers) and ``sys.cron``."""

from __future__ import annotations

import textwrap
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

import modora.addons
from modora import jobs
from modora.addons.base.models.sys_cron import add_interval, next_call
from modora.db.listen import Listener
from modora.jobs import JobRunner, backoff
from modora.modules import Registries
from modora.modules.discovery import forget_addons
from modora.orm import Environment
from modora.orm.fields import Datetime
from modora.tests import run_jobs

ADDON = {
    "__manifest__.py": """\
        {"name": "Job test", "version": "0.1.0", "depends": ["base"],
         "data": ["security/sys.access.csv"]}
    """,
    "__init__.py": "from . import models\n",
    "models.py": """\
        from modora import fields, models
        from modora.exceptions import UserError
        from modora.jobs import RetryableJobError


        class JobRecord(models.Model):
            _name = "job.record"
            _description = "Job test record"

            name = fields.Char()
            counter = fields.Integer()
            note = fields.Char()

            def bump(self, n=1, other=None):
                for record in self:
                    record.counter += n
                if other is not None:
                    other.note = f"bumped by {self.ids}"
                return {"counters": self.mapped("counter")}

            def whoami(self):
                return [self.env.uid, self.env.company.id, self.env.context.get("marker")]

            def fail_user(self):
                raise UserError("not possible")

            def fail_crash(self):
                self.counter += 100  # rolled back with the failure
                raise RuntimeError("crash")

            def fail_later(self):
                raise RetryableJobError("busy", seconds=120)
    """,
    "security/sys.access.csv": """\
        id,name,model,group_id,operations,domain
        access_job_record,Job records,job.record,base.group_user,crud,
    """,
}


@pytest.fixture(scope="module")
def addons(tmp_path_factory):
    folder: Path = tmp_path_factory.mktemp("job_addons")
    for relative, content in ADDON.items():
        target = folder / "jobtest" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(textwrap.dedent(content), encoding="utf-8")
    path = list(modora.addons.__path__)
    yield folder
    modora.addons.__path__[:] = path  # type: ignore[index]
    forget_addons(["jobtest"])


@pytest.fixture(scope="module")
def registry(install_modules, addons):
    with install_modules("jobtest", with_demo=True, addons_path=[addons]) as registry:
        yield registry


@pytest.fixture
def env(registry):
    cr = registry.cursor()
    try:
        yield Environment(cr, 1, {}, su=True)
    finally:
        cr.close()


@pytest.fixture
def runner(registry, addons):
    registries = Registries(addons_path=[addons])
    runner = JobRunner(registries, [registry.database], concurrency=3, poll_interval=0.1)
    yield runner
    registries.close()


def _later(minutes: int = 600) -> datetime:
    return Datetime.now() + timedelta(minutes=minutes)


# ---------------------------------------------------------------- queueing and running


def test_with_delay_queues_a_job(env):
    records = env["job.record"].create([{"name": "a"}, {"name": "b"}])
    other = env["job.record"].create({"name": "c"})
    job = records.with_delay(priority=3, eta=timedelta(hours=1), description="Bump").bump(
        2, other=other
    )
    assert job._name == "sys.job"
    assert (job.name, job.state, job.priority, job.model, job.method) == (
        "Bump", "pending", 3, "job.record", "bump",
    )  # fmt: skip
    assert job.record_ids == records.ids
    assert job.args == [2]
    assert job.kwargs == {"other": {"__records__": "job.record", "ids": [other.id]}}
    assert job.eta > Datetime.now() + timedelta(minutes=59)
    with pytest.raises(AttributeError, match="no method"):
        records.with_delay().nope()
    assert run_jobs(env) == 0  # not due yet
    assert run_jobs(env, now=_later()) == 1
    assert records.mapped("counter") == [2, 2]
    assert other.note == f"bumped by {records.ids}"
    assert (job.state, job.result) == ("done", {"counters": [2, 2]})


def test_jobs_run_as_their_user_and_company(env):
    demo = env.ref("base.user_demo")
    record = env["job.record"].create({"name": "x"})
    job = record.with_user(demo.id).with_context(marker="m").with_delay().whoami()
    assert job.user_id == demo
    run_jobs(env)
    assert job.result == [demo.id, demo.company_id.id, "m"]


def test_failures_are_retried_then_dead_lettered(env):
    record = env["job.record"].create({"name": "x"})
    crash = record.with_delay(max_retries=2).fail_crash()
    run_jobs(env)
    assert (crash.state, crash.retry) == ("pending", 1)
    assert "RuntimeError: crash" in crash.exc_info
    assert crash.eta >= Datetime.now() + timedelta(seconds=backoff(1) - 1)
    assert record.counter == 0  # the failed attempt was rolled back
    run_jobs(env, now=_later())
    run_jobs(env, now=_later())
    assert (crash.state, crash.retry) == ("failed", 3)
    assert crash.date_done
    crash.requeue()
    assert (crash.state, crash.retry) == ("pending", 0)
    crash.cancel()
    assert crash.state == "cancelled"

    user_error = record.with_delay().fail_user()
    run_jobs(env)
    assert (user_error.state, user_error.retry) == ("failed", 1)  # not retried

    later = record.with_delay().fail_later()
    run_jobs(env)
    assert later.state == "pending"
    assert later.eta >= Datetime.now() + timedelta(seconds=110)
    assert [backoff(n) for n in (1, 2, 3, 20)] == [10, 20, 40, 3600]


# ---------------------------------------------------------------- the runner


def _queue(registry, count: int, **options) -> list[int]:
    with registry.environment() as env:
        record = env["job.record"].create({"name": "shared"})
        jobs = [record.with_delay(**options).bump(1) for _ in range(count)]
        return [record.id, *[job.id for job in jobs]]


def _job_states(registry, ids):
    with registry.environment() as env:
        return env["sys.job"].browse(ids).mapped("state")


def _queue_runner(runner, queue: str) -> JobRunner:
    """A runner of one queue only: jobs other tests left (crons) cannot interfere."""
    return JobRunner(runner.registries, runner.targets, queues=[queue])


def test_runner_claims_in_priority_and_eta_order(registry, runner):
    with registry.environment() as env:
        record = env["job.record"].create({"name": "order"})
        low = record.with_delay(priority=20, queue="order").bump(1)
        high = record.with_delay(priority=1, queue="order").bump(1)
        future = record.with_delay(priority=0, eta=timedelta(hours=2), queue="order").bump(1)
        ids = [low.id, high.id, future.id]
    runner = _queue_runner(runner, "order")
    db = runner.registry(registry.database)
    first = runner.claim(db)
    second = runner.claim(db)
    assert (first, second) == (ids[1], ids[0])
    assert first is not None and second is not None
    assert runner.claim(db) is None  # the future job is not due
    assert runner.run_job(db, first) == "done"
    assert runner.run_job(db, second) == "done"
    assert _job_states(registry, ids) == ["done", "done", "pending"]


def test_runner_serves_jobs_once_each_with_threads(registry, runner):
    record_id, *ids = _queue(registry, 30)
    thread = threading.Thread(target=runner.serve)
    thread.start()
    try:
        deadline = Datetime.now() + timedelta(seconds=120)
        while set(_job_states(registry, ids)) != {"done"}:
            assert Datetime.now() < deadline, "the workers did not finish"
            threading.Event().wait(0.1)
    finally:
        runner.stop()
        thread.join(timeout=30)
    with registry.environment() as env:
        assert env["job.record"].browse(record_id).counter == 30  # every job ran exactly once


def test_runner_wakes_on_new_jobs(registry, runner):
    thread = threading.Thread(target=runner.serve)
    thread.start()
    try:
        _record, job_id = _queue(registry, 1)
        deadline = Datetime.now() + timedelta(seconds=90)
        while _job_states(registry, [job_id]) != ["done"]:
            assert Datetime.now() < deadline
            threading.Event().wait(0.05)
    finally:
        runner.stop()
        thread.join(timeout=30)


def test_stopping_waits_for_the_running_jobs(registry, runner, monkeypatch):
    """A process that ended under its job threads would cut the job off."""
    runner = _queue_runner(runner, "stopping")
    assert runner.stop(wait=0)  # nothing was started
    started, go_on, run_job = threading.Event(), threading.Event(), runner.run_job

    def slow(*args):
        started.set()
        go_on.wait(30)
        return run_job(*args)

    monkeypatch.setattr(runner, "run_job", slow)
    thread = threading.Thread(target=runner.serve)
    thread.start()
    try:
        _record, job_id = _queue(registry, 1, queue="stopping")
        assert started.wait(60)
        assert not runner.stop(wait=0.2)  # it is still at it
        go_on.set()
        assert runner.stop(wait=30)
        assert _job_states(registry, [job_id]) == ["done"]
        assert not runner._served  # and let go of the databases
    finally:
        go_on.set()
        runner.stop()
        thread.join(timeout=30)


def test_lost_jobs_are_requeued(registry, runner):
    _record, job_id = _queue(registry, 1, queue="lost")
    runner = _queue_runner(runner, "lost")
    db = runner.registry(registry.database)
    assert runner.claim(db) == job_id
    with registry.environment() as env:
        env["sys.job"].browse(job_id).date_started = Datetime.now() - timedelta(hours=2)
    assert runner.recover(db) == 1
    with registry.environment() as env:
        job = env["sys.job"].browse(job_id)
        assert (job.state, job.retry) == ("pending", 1)
    assert runner.run_pending() >= 1
    assert _job_states(registry, [job_id]) == ["done"]


@pytest.mark.pg
def test_jobs_of_a_lost_server_are_requeued(registry, runner, monkeypatch):
    """The lock of a worker goes with its connection, long before the time limit of its jobs."""
    if registry.database.dialect != "postgresql":
        pytest.skip("PostgreSQL only")
    _record, job_id = _queue(registry, 1, queue="gone")
    lost, other = _queue_runner(runner, "gone"), _queue_runner(runner, "gone")
    db = lost.registry(registry.database)
    listener = Listener(db.database, "sys_job", alive=lost.name)
    listener.open()
    assert listener.holds
    lost._listeners[db.database.name] = listener
    assert lost.claim(db) == job_id
    monkeypatch.setattr(jobs, "GONE_AFTER", 0.2)
    assert other.recover(db) == 0
    time.sleep(0.3)
    assert other.recover(db) == 0  # it is alive, however long this takes
    listener.close()
    assert other.recover(db) == 0  # a connection may break for a moment
    found, until = 0, time.monotonic() + 10  # PostgreSQL may take a moment to free the lock
    while not found and time.monotonic() < until:
        time.sleep(0.3)
        found = other.recover(db)
    assert found == 1
    assert _job_states(registry, [job_id]) == ["pending"]
    assert other.run_pending() >= 1
    assert _job_states(registry, [job_id]) == ["done"]


# ---------------------------------------------------------------- crons


def test_intervals():
    start = datetime(2026, 1, 31, 9, 0)
    assert add_interval(start, 1, "months") == datetime(2026, 2, 28, 9, 0)
    assert add_interval(start, 13, "months") == datetime(2027, 2, 28, 9, 0)
    assert add_interval(start, 2, "weeks") == datetime(2026, 2, 14, 9, 0)
    now = datetime(2026, 1, 31, 12, 30)
    assert next_call(start, 1, "hours", now) == datetime(2026, 1, 31, 13, 0)  # missed runs skipped
    assert next_call(start, 1, "days", now) == datetime(2026, 2, 1, 9, 0)
    assert next_call(start, 1, "months", datetime(2026, 6, 1)) == datetime(2026, 6, 28, 9, 0)


def test_cron_queues_one_job_per_due_run(env):
    record = env["job.record"].create({"name": "cron"})
    with pytest.raises(Exception, match="no method"):
        env["sys.cron"].create({"name": "Bad", "model": "job.record", "method": "nope"})
    cron = env["sys.cron"].create({
        "name": "Bump", "model": "job.record", "method": "whoami",
        "interval_number": 1, "interval_type": "hours",
        "nextcall": Datetime.now() - timedelta(hours=5, minutes=1),
    })  # fmt: skip
    before = cron.nextcall
    others = env["sys.cron"].search([("id", "!=", cron.id)])
    others.write({"active": False})
    assert env["sys.cron"]._schedule_due() == 1
    assert env["sys.cron"]._schedule_due() == 0  # already moved to the next run
    assert Datetime.now() < cron.nextcall <= Datetime.now() + timedelta(hours=1)
    assert (cron.nextcall - before) % timedelta(hours=1) == timedelta(0)
    assert len(cron.job_ids) == 1
    job = cron.job_ids
    assert (job.queue, job.name, job.user_id.id) == ("cron", "Bump", 1)
    run_jobs(env)
    assert job.state == "done"
    assert job.result[0] == 1
    cron.run_now()
    assert len(cron.job_ids) == 2
    assert record.counter == 0


def test_cron_runs_are_claimed_once_across_workers(registry, runner):
    with registry.environment() as env:
        env["sys.cron"].search([]).write({"active": False})
        cron = env["sys.cron"].create({
            "name": "Once", "model": "job.record", "method": "whoami",
            "interval_type": "days", "nextcall": Datetime.now() - timedelta(minutes=1),
        })  # fmt: skip
        cron_id = cron.id
    db = runner.registry(registry.database)
    counts = []
    threads = [threading.Thread(target=lambda: counts.append(runner.schedule_crons(db)))
               for _ in range(4)]  # fmt: skip
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sum(counts) == 1
    with registry.environment() as env:
        assert len(env["sys.cron"].browse(cron_id).job_ids) == 1
        env["sys.cron"].browse(cron_id).active = False


def test_maintenance_crons_run(env):
    crons = env["sys.cron"].with_context(active_test=False).search([("model", "!=", "job.record")])
    assert {env.ref(f"base.{name}") for name in (
        "cron_bus_gc", "cron_session_gc", "cron_job_gc", "cron_attachment_gc",
        "cron_transient_vacuum",
    )} <= set(crons)  # fmt: skip
    crons.write({"active": True, "nextcall": Datetime.now() - timedelta(minutes=1)})
    before = env["sys.job"].search([], order="id desc", limit=1).id or 0
    run_jobs(env, crons=True)
    jobs = crons.mapped("job_ids").filtered(lambda job: job.id > before)
    # there is no time rule and no schedule of backups: no job
    resting = env.ref("base.cron_automation_time") | env.ref("base.cron_backup")
    assert jobs.mapped("cron_id") == crons - resting
    assert min(resting.mapped("nextcall")) > Datetime.now() + timedelta(minutes=59)
    assert set(jobs.mapped("state")) == {"done"}, jobs.mapped("exc_info")


def test_jobs_command_runs_due_jobs_once(registry, addons):
    from urllib.parse import quote

    from typer.testing import CliRunner

    from modora.cli import app

    _record, job_id = _queue(registry, 1)
    database = registry.database
    url = database.url.render_as_string(hide_password=False).replace("+psycopg", "")
    if database.schema:
        url += "?options=" + quote(f"-csearch_path={database.schema}")
    result = CliRunner().invoke(
        app, ["jobs", "-d", url, "--addons-path", str(addons), "--once"], env={}
    )
    assert result.exit_code == 0, result.output
    assert "job(s) ran" in result.output
    assert _job_states(registry, [job_id]) == ["done"]
