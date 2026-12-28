# SPDX-License-Identifier: Apache-2.0
"""P25.5: scheduled backups: when they are due, how many are kept, and who hears of a failure."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from modora import backup
from modora.exceptions import AccessError
from modora.orm import fields
from modora.tools.filestore import Storage, StoreError


def _set(env, **values):
    for name, value in values.items():
        env["sys.config"].set_param(f"backup.{name}", value)


def _made(env, date, state="done", **values):
    return env["sys.backup"].create({"date": date, "state": state, "scheduled": True, **values})


def test_when_the_next_one_is_due(env):
    Backup = env["sys.backup"]
    assert Backup._next_backup() is None  # nobody chose
    _set(env, interval="daily", hour="2", tz="Asia/Riyadh")  # 23:00 UTC
    now = fields.Datetime.now()
    assert abs(Backup._next_backup() - now) < timedelta(minutes=1)
    _made(env, datetime(2026, 3, 10, 14, 0))
    assert Backup._next_backup() == datetime(2026, 3, 10, 23, 0)
    _made(env, datetime(2026, 3, 10, 23, 0, 5))
    assert Backup._next_backup() == datetime(2026, 3, 11, 23, 0)
    _set(env, interval="weekly")
    assert Backup._next_backup() == datetime(2026, 3, 17, 23, 0)
    Backup.create({"date": datetime(2026, 3, 12), "state": "done"})  # by hand: does not count
    assert Backup._next_backup() == datetime(2026, 3, 17, 23, 0)
    for state in ("failed", "running"):  # tried again soon
        _made(env, datetime(2026, 3, 18), state)
        assert Backup._next_backup() == datetime(2026, 3, 18, 1, 0)


def test_an_hour_that_is_skipped_or_repeated(env):
    _set(env, interval="daily", hour="2", tz="Europe/Paris")
    _made(env, datetime(2026, 3, 28, 1, 0, 3))  # the clocks go forward at 2:00 the next night
    due = env["sys.backup"]._next_backup()
    assert datetime(2026, 3, 29, 0, 0) <= due <= datetime(2026, 3, 29, 1, 0)
    _made(env, due + timedelta(seconds=3))
    assert env["sys.backup"]._next_backup() == datetime(2026, 3, 30, 0, 0)


@pytest.mark.parametrize("wrong", ["", "0", "-3", "many"])
def test_values_that_make_no_sense_never_remove_backups(env, wrong):
    _set(env, interval="daily", hour="99", tz="Mars/Base", keep=wrong)
    schedule = env["sys.backup"]._schedule()
    assert (schedule["keep"], schedule["hour"]) == ("7", "2")
    _made(env, datetime(2026, 3, 10, 14, 0))
    assert env["sys.backup"]._next_backup() == datetime(2026, 3, 11, 2, 0)


@pytest.fixture
def folder(env, tmp_path, monkeypatch):
    loader = env.registry.loader
    monkeypatch.setattr(loader, "storage", Storage(tmp_path, backup_to=str(tmp_path / "safe")))
    monkeypatch.setattr("modora.modules.archive.dump", lambda _loader, path: path.write_bytes(b"x"))
    return tmp_path / "safe"


def test_scheduled_ones_replace_the_oldest(env, folder, monkeypatch):
    _set(env, interval="daily", keep="2")
    begin = datetime(2026, 3, 10, 2, 0, tzinfo=UTC)

    class Clock(datetime):
        moment = begin

        @classmethod
        def now(cls, tz=None):
            return cls.moment

    monkeypatch.setattr(backup, "datetime", Clock)
    Backup = env["sys.backup"]
    Clock.moment = begin - timedelta(days=1)
    by_hand = Backup._run()
    for day in range(4):
        Clock.moment = begin + timedelta(days=day)
        assert Backup._run(scheduled=True).state == "done"
    left = sorted(path.name for path in folder.rglob("*.zip"))
    assert len(left) == 3 and by_hand.name in left  # what somebody made stays
    assert sorted(Backup.search([]).mapped("name")) == left
    assert not list(folder.rglob("*.part"))
    if (folder.stat().st_mode & 0o777) != 0o777:  # not on Windows
        assert not any(p.stat().st_mode & 0o077 for p in folder.rglob("*.zip"))


def test_a_failure_is_recorded_and_told_once_a_day(env, folder, monkeypatch, caplog):
    told = []
    monkeypatch.setattr(env.registry["sys.backup"], "_tell", lambda row, users: told.append(users))

    def full(_loader, path):
        path.write_bytes(b"half")
        raise OSError("No space left on device")

    monkeypatch.setattr("modora.modules.archive.dump", full)
    first = env["sys.backup"]._run(scheduled=True)
    assert (first.state, first.error) == ("failed", "No space left on device")
    assert "the backup failed" in caplog.text
    assert not [p for p in folder.rglob("*") if p.is_file()]  # nothing that looks like a backup
    env["sys.backup"]._run(scheduled=True)
    assert [users.mapped("login") for users in told] == [["admin"]]
    first.date = fields.Datetime.now() - timedelta(days=1)
    env["sys.backup"]._run(scheduled=True)
    assert len(told) == 2


def test_the_cron_runs_only_when_due(env, folder):
    Backup = env["sys.backup"]
    assert Backup._cron_run() is None
    _set(env, interval="daily")
    assert Backup._cron_run() == "done"
    assert Backup._cron_run() is None
    assert len(Backup.search([])) == 1


def test_an_interrupted_one_is_closed(env, folder):
    old = _made(env, fields.Datetime.now() - timedelta(hours=2), "running")
    mine = env["sys.backup"].create({"date": fields.Datetime.now() - timedelta(minutes=5)})
    env["sys.backup"]._run(scheduled=True)
    assert old.state == "failed" and "stopped" in old.error
    assert mine.state == "running"  # it may well be


def test_a_new_schedule_takes_effect_at_once(env):
    cron = env.ref("base.cron_backup")
    later = fields.Datetime.now() + timedelta(hours=1)
    cron.nextcall = later
    env["sys.config"].set_param("web.base_url", "https://erp.example.com")
    assert cron.nextcall > fields.Datetime.now()
    _set(env, interval="daily")
    assert cron.nextcall <= fields.Datetime.now()


def test_settings(env, folder):
    Settings = env["sys.settings"]
    names = ["backup_interval", "backup_hour", "backup_tz", "backup_keep", "backup_last"]
    assert Settings.default_get(names) == {
        "backup_interval": "never", "backup_hour": "2", "backup_tz": "UTC", "backup_keep": 7,
        "backup_last": "None yet",
    }  # fmt: skip
    settings = Settings.create({"backup_interval": "weekly", "backup_keep": 3})
    assert settings.action_back_up()["url"] == "/web/backups"
    assert env["sys.config"].get_param("backup.interval") == "weekly"
    assert env["sys.job"].search([("model", "=", "sys.backup"), ("method", "=", "_run")])
    env["sys.backup"]._run()
    assert "MB" in Settings.default_get(names)["backup_last"]


def test_only_administrators_see_them(env):
    user = env["auth.user"].create({"name": "U", "login": "u-backup"})
    with pytest.raises(AccessError):
        env(user=user.id, su=False)["sys.backup"].search([])
    assert not env["sys.backup"]._access_info("write")[0] or env.su


def test_a_place_that_is_not_one(tmp_path):
    with pytest.raises(ValueError, match="s3://"):
        Storage(tmp_path, backup_to="s3://")
    database = type("Database", (), {"name": "acme", "schema": None})()
    with pytest.raises(StoreError, match="backup_to"):
        backup.place_of(Storage(None), database)
