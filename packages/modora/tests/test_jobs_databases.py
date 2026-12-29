# SPDX-License-Identifier: Apache-2.0
"""P25.3: one runner serves the jobs of many databases, in fair turns, and unloads idle ones."""

import gc
import os
import threading
import time
from contextlib import contextmanager, suppress
from datetime import timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa

from modora import jobs
from modora.config import Config
from modora.db import Database
from modora.db.hosts import HostTable, databases_with_jobs
from modora.db.listen import Listener
from modora.db.manage import copy_database, create_database, database_name, drop_database
from modora.jobs import JobRunner
from modora.modules import Loader, Registries
from modora.orm.fields import Datetime
from modora.tests import run_jobs


@pytest.fixture(scope="module")
def urls(db_kind, db_url, tmp_path_factory):
    """Three databases of one server, with ``base`` alone."""
    import uuid

    from sqlalchemy.engine import make_url

    folder = tmp_path_factory.mktemp("many")
    prefix = f"modora_test_{uuid.uuid4().hex[:8]}"

    def url(name):
        if db_kind == "pg":
            found = make_url(db_url).set(database=f"{prefix}_{name}")
            return found.render_as_string(hide_password=False)
        return f"sqlite:///{(folder / f'{prefix}_{name}.db').as_posix()}"

    made = [url(name) for name in ("a", "b", "c")]
    create_database(made[0])
    loader = Loader(made[0])
    with loader.init().environment() as env:
        env["sys.cron"].search([]).write({"active": False})
    loader.database.dispose()
    for other in made[1:]:
        copy_database(made[0], other)
    yield made
    for one in made:
        drop_database(one)


@contextmanager
def _env(url):
    loader = Loader(url)
    try:
        with loader.registry().environment() as env:
            yield env
    finally:
        loader.database.dispose()


def _queue(url, count=1, **options):
    with _env(url) as env:
        return [
            env["sys.config"].browse().with_delay(**options).get_param("nothing").id
            for _ in range(count)
        ]


def _states(url, ids):
    with _env(url) as env:
        return env["sys.job"].browse(ids).mapped("state")


def _open_files(urls):
    """The files of these SQLite databases that this process has open (Linux)."""
    folder = Path("/proc/self/fd")
    names = [database_name(url) or "" for url in urls]
    found = []
    for link in folder.iterdir() if folder.is_dir() else ():
        with suppress(OSError):  # the one of the listing itself
            target = os.readlink(link)
            if any(name in target for name in names):
                found.append(target)
    return found


@contextmanager
def _serving(targets, **options):
    registries = Registries()
    runner = JobRunner(registries, targets, **{"poll_interval": 0.1, **options})
    thread = threading.Thread(target=runner.serve)
    thread.start()
    try:
        yield runner
    finally:
        runner.stop()
        thread.join(timeout=30)
        registries.close()
    assert not thread.is_alive()


def _until(check, seconds=60.0):
    end = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < end, "it did not happen in time"
        time.sleep(0.05)


def test_jobs_of_every_database_run(urls):
    before = {url: _queue(url, 2) for url in urls}
    with _serving(urls, concurrency=2):
        _until(lambda: all(set(_states(u, ids)) == {"done"} for u, ids in before.items()))
        later = {url: _queue(url) for url in urls}  # while the runner waits
        _until(lambda: all(set(_states(u, ids)) == {"done"} for u, ids in later.items()))


def test_a_full_queue_does_not_hold_up_the_others(urls, monkeypatch):
    """One database fills every thread it may have; the one kept free takes the others' jobs."""
    busy, quiet, _ = urls
    release, began = threading.Event(), []
    ran = JobRunner.run_job

    def slowly(self, registry, job_id):
        if registry.database.name == database_name(busy):
            began.append(job_id)
            release.wait(30)
        return ran(self, registry, job_id)

    monkeypatch.setattr(JobRunner, "run_job", slowly)
    full = _queue(busy, 6)
    with _serving(urls, concurrency=3):
        try:
            _until(lambda: len(began) == 2)
            other = _queue(quiet)
            started = time.monotonic()
            _until(lambda: _states(quiet, other) == ["done"], 10)
            assert time.monotonic() - started < 5
            assert len(began) == 2  # the last thread is not for the busy one
        finally:
            release.set()
        _until(lambda: set(_states(busy, full)) == {"done"})


def test_turns_go_to_who_has_least(urls):
    registries = Registries()
    runner = JobRunner(registries, urls, concurrency=1)
    runner._follow_targets()
    for served in runner._served.values():
        served.ready = True
    order = []
    for _ in range(6):
        served = runner._next()
        assert served is not None
        order.append(served.name)
        served.running -= 1
    assert order[:3] == order[3:]
    assert len(set(order)) == 3
    for served in runner._served.values():
        served.listener.close()
    registries.close()


def test_an_idle_database_is_unloaded_and_comes_back(urls):
    first = {url: _queue(url) for url in urls}
    with _serving(urls, concurrency=2, idle=0.5) as runner:
        _until(lambda: all(set(_states(u, ids)) == {"done"} for u, ids in first.items()))
        _until(lambda: not any(runner.registries.peek(url) for url in urls))
        again = _queue(urls[1])
        _until(lambda: _states(urls[1], again) == ["done"])
        assert runner.registries.peek(urls[0]) is None  # only the one with work was loaded


def test_maintenance_leaves_nothing_behind(urls):
    """Scheduled actions wake a database every hour: that is no reason to keep it loaded."""
    ids = {url: _queue(url, queue="cron") for url in urls}
    with _serving(urls, concurrency=2, idle=3600) as runner:
        _until(lambda: all(set(_states(u, i)) == {"done"} for u, i in ids.items()))
        _until(lambda: not any(runner.registries.peek(url) for url in urls))
        asked = _queue(urls[0])
        _until(lambda: _states(urls[0], asked) == ["done"])
        registry = runner.registries.peek(urls[0])
        assert registry is not None  # somebody works with it, but its connections get closed
        _until(lambda: "Connections in pool: 0" in registry.database.engine.pool.status())
        assert runner.registries.peek(urls[0]) is registry


def test_only_so_many_are_loaded_at_a_time(urls, monkeypatch):
    """A database makes room for another one, also with work left, and still gets it done."""
    monkeypatch.setattr(jobs, "LOADED", 2)
    monkeypatch.setattr(jobs, "TURN", 0.0)  # every job another database
    most = []
    ran = JobRunner.run_job

    def counted(self, registry, job_id):
        most.append(len(self.registries.databases()))
        return ran(self, registry, job_id)

    monkeypatch.setattr(JobRunner, "run_job", counted)
    ids = {url: _queue(url, 3) for url in urls}
    with _serving(urls, concurrency=1, idle=3600):
        _until(lambda: all(set(_states(u, i)) == {"done"} for u, i in ids.items()))
    assert max(most) == 2


def test_a_runner_that_stopped_has_no_connection_left(urls, db_kind):
    """Windows cannot delete a file that is open, and PostgreSQL counts connections."""
    if db_kind == "pg":
        pytest.skip("read from the open files")
    gc.collect()  # what other tests left
    assert not _open_files(urls)
    ids = {url: _queue(url, 2) for url in urls}
    gc.disable()
    try:
        with _serving(urls, concurrency=2):
            _until(lambda: all(set(_states(u, i)) == {"done"} for u, i in ids.items()))
        assert not _open_files(urls)
    finally:
        gc.enable()


def test_waiting_asks_little(urls, monkeypatch):
    """Nothing is loaded and nothing claimed while no job is due."""
    looked = []
    look = JobRunner._look
    monkeypatch.setattr(JobRunner, "_look", lambda self, s: (looked.append(s.name), look(self, s)))
    with _serving(urls, concurrency=2, poll_interval=1.0) as runner:
        _until(lambda: len(looked) >= 3)
        time.sleep(2.0)
        assert not runner.registries.databases()
        assert len(looked) <= 15  # SQLite looks every second, PostgreSQL waits to be told


def test_databases_that_come_and_go(urls, monkeypatch):
    monkeypatch.setattr(jobs, "LIST_EVERY", 0.2)
    served = [urls[0]]
    waiting = _queue(urls[1])
    with _serving(lambda: served, concurrency=1) as runner:
        time.sleep(0.6)
        assert _states(urls[1], waiting) == ["pending"]
        served.append(urls[1])
        _until(lambda: _states(urls[1], waiting) == ["done"])
        served.remove(urls[0])
        _until(lambda: len(runner._served) == 1)


def test_a_database_that_is_none(urls, db_kind, tmp_path):
    """Something else on the same server is left alone, and does not stop the others."""
    from sqlalchemy.engine import make_url

    if db_kind == "pg":
        other = make_url(urls[0]).set(database=f"{make_url(urls[0]).database}_other")
        url = other.render_as_string(hide_password=False)
    else:
        url = f"sqlite:///{(tmp_path / 'other.db').as_posix()}"
    create_database(url)
    try:
        ids = _queue(urls[0])
        with _serving([url, urls[0]], concurrency=1):
            _until(lambda: _states(urls[0], ids) == ["done"])
        registries = Registries()
        more = _queue(urls[0])
        assert JobRunner(registries, [url, urls[0]]).run_pending() >= 1
        assert _states(urls[0], more) == ["done"]
        registries.close()
    finally:
        drop_database(url)


def test_which_databases_have_their_jobs_run(urls):
    home = urls[0]
    names = [database_name(url) or "" for url in urls]

    def served(**options):
        found = databases_with_jobs(Config.load({"db_url": home, **options}, environ={}))
        return [database_name(url) for url in found]

    # every database of the server matches the default filter: a copy must not send emails
    assert served() == [names[0]]
    prefix = names[0].removesuffix("_a")
    assert served(dbfilter=f"^{prefix}_[abc]$") == names
    assert served(dbfilter=f"^{prefix}_[bc]$") == names  # the configured one always
    HostTable(home).add("other.example", names[1])
    try:
        assert served() == names[:2]
        HostTable(home).add("gone.example", "dropped")
        assert served() == names[:2]
    finally:
        HostTable(home).remove("other.example")
        HostTable(home).remove("gone.example")


def test_a_listener_answers_questions(urls):
    database = Database(urls[0], pool_size=1)
    listener = Listener(database, "sys_job")
    listener.open()
    table = sa.table("sys_job", sa.column("state", sa.String()))
    question = sa.select(sa.func.count()).select_from(table).where(table.c.state.in_(["never"]))
    assert listener.fetch(question) == [(0,)]
    assert listener.notified() is False
    _queue(urls[0])
    if listener.notifies:
        assert listener.fetch(question) == [(0,)]  # what comes in meanwhile is not lost
        _until(listener.notified, 5)
        assert listener.notified() is False
        with pytest.raises(Exception, match="nowhere"):
            listener.fetch(sa.select(sa.column("x")).select_from(sa.table("nowhere")))
        assert listener.fetch(question) == [(0,)]
    listener.close()
    database.dispose()


# ---------------------------------------------------------------- actions that rest


def test_a_scheduled_action_without_work_rests(urls):
    with _env(urls[2]) as env:
        crons = env["sys.cron"].with_context(active_test=False)
        crons.search([]).write({"active": False})
        cron = env.ref("base.cron_automation_time")
        past = Datetime.now() - timedelta(minutes=3)
        cron.write({"active": True, "nextcall": past})
        assert crons._schedule_due() == 0  # no time rule: no job
        assert timedelta(minutes=59) < cron.nextcall - Datetime.now() <= timedelta(hours=1)
        rule = env["sys.automation_rule"].create({
            "name": "Old keys", "model": "auth.user", "trigger": "time",
            "date_field": "create_date", "offset": 1, "offset_unit": "days",
        })  # fmt: skip
        assert cron.nextcall <= Datetime.now()  # woken by the rule
        assert crons._schedule_due() == 1
        assert Datetime.now() < cron.nextcall <= Datetime.now() + timedelta(minutes=5)
        asleep = cron.nextcall
        run_jobs(env)
        assert cron.nextcall == asleep  # what a run writes on the rule wakes nothing
        rule.active = False
        cron.nextcall = past
        assert crons._schedule_due() == 0
        env.cr.rollback()
