"""The database (``pcmole/store.py``) on its own: its schema, what survives a restart, what a
failed write leaves behind, several threads at once, a randomised comparison with a model,
and how long the common operations take.  (Fourth review; the store's basic behaviour is in
tests/test_store.py, migrations and a corrupt file in tests/test_fix_logic.py.)
"""
import json
import os
import random
import sqlite3
import threading
import time
from datetime import date, datetime, timedelta

import pytest

from pcmole.store import CACHE_DAYS, HOURLY_KEEP_DAYS, SCHEMA_VERSION, Store, hour_key

TODAY = date.today()


def reopened(store: Store) -> Store:
    path = store.path
    store.close()
    return Store(path)


@pytest.fixture()
def store(tmp_path):
    s = Store(str(tmp_path / "data" / "pcmole.db"))
    yield s
    try:
        s.close()
    except sqlite3.Error:
        pass


# -- the schema --------------------------------------------------------------------------------------

EXPECTED_TABLES = {
    # table: ([column, declared type, not null, part of the primary key], ...)
    "usage": [("user", "TEXT", 1, 1), ("day", "TEXT", 1, 2), ("active", "REAL", 1, 0), ("gaming", "REAL", 1, 0),
              ("browsing", "REAL", 1, 0)],
    "app_usage": [("user", "TEXT", 1, 1), ("day", "TEXT", 1, 2), ("app", "TEXT", 1, 3), ("seconds", "REAL", 1, 0)],
    "site_usage": [("user", "TEXT", 1, 1), ("day", "TEXT", 1, 2), ("domain", "TEXT", 1, 3), ("seconds", "REAL", 1, 0)],
    "rule_usage": [("user", "TEXT", 1, 1), ("day", "TEXT", 1, 2), ("rule", "TEXT", 1, 3), ("seconds", "REAL", 1, 0)],
    "settings": [("user", "TEXT", 1, 1), ("key", "TEXT", 1, 2), ("value", "TEXT", 0, 0)],
    "events": [("ts", "REAL", 1, 0), ("user", "TEXT", 0, 0), ("kind", "TEXT", 1, 0), ("detail", "TEXT", 0, 0),
               ("origin", "TEXT", 0, 0)],
    "usage_hourly": [("user", "TEXT", 1, 1), ("hour", "TEXT", 1, 2), ("kind", "TEXT", 1, 3), ("name", "TEXT", 1, 4),
                     ("seconds", "REAL", 1, 0)],
    "work_usage": [("user", "TEXT", 1, 1), ("day", "TEXT", 1, 2), ("kind", "TEXT", 1, 3), ("seconds", "REAL", 1, 0)],
}


def test_the_schema_is_exactly_what_the_code_expects(store):
    """A column that is renamed, dropped or added without a migration shows here - together with
    ``SCHEMA_VERSION``, which then has to go up (see ``_MIGRATIONS``)."""
    db = store._db
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert tables == set(EXPECTED_TABLES)
    for table, columns in EXPECTED_TABLES.items():
        found = [(name, kind, notnull, pk) for _cid, name, kind, notnull, _default, pk
                 in db.execute(f"PRAGMA table_info({table})")]
        assert found == columns, table
    indexes = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='index' AND sql IS NOT NULL")}
    assert indexes == {"events_ts"}
    assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 2


def test_a_database_file_is_opened_in_wal_mode_with_normal_synchronisation(store):
    assert store._db.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    assert store._db.execute("PRAGMA synchronous").fetchone()[0] == 1          # NORMAL
    assert store._db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert os.path.isfile(store.path)


def test_the_folder_of_the_database_is_created(tmp_path):
    path = tmp_path / "a" / "b" / "c" / "pcmole.db"
    Store(str(path)).close()
    assert path.is_file()


def test_an_empty_file_becomes_a_database_and_is_not_taken_for_a_corrupt_one(tmp_path):
    path = tmp_path / "pcmole.db"
    path.write_bytes(b"")
    s = Store(str(path))
    assert s.recovered_from is None
    s.set_setting("kevin", "limit_enabled", False)
    assert reopened(s).get_setting("kevin", "limit_enabled") is False
    assert not [f for f in os.listdir(tmp_path) if "corrupt" in f]


# -- what survives a restart ---------------------------------------------------------------------------

def test_everything_that_was_flushed_survives_a_restart(store):
    day, earlier = TODAY, TODAY - timedelta(days=3)
    when = datetime.combine(day, datetime.min.time()).replace(hour=14, minute=30)
    store.add_usage("Kevin", day, active=600, gaming=120, browsing=60)
    store.add_usage("kevin", earlier, active=30)
    store.add_app("kevin", day, "app:winword", 300)
    store.add_app("kevin", day, "game:roblox", 120)
    store.add_site("kevin", day, "khanacademy.org", 60)
    store.add_rule("kevin", day, "youtube", 45)
    store.add_work("kevin", day, "work", 200)
    store.add_work("kevin", day, "idle", 50)
    store.add_hourly("kevin", when, "app", "winword", 300)
    store.add_hourly("kevin", when, "presence", "active", 400)
    store.set_setting("kevin", "bonus:" + day.isoformat(), 900)
    store.set_setting(Store.GLOBAL, "mode", "parental")
    store.log_event("kevin", "time_up", "logoff (daily)")
    again = reopened(store)
    totals = again.usage("kevin", day)
    assert (totals.active, totals.gaming, totals.browsing) == (600.0, 120.0, 60.0)
    assert again.usage("KEVIN", earlier).active == 30.0                         # the user name is not case-sensitive
    assert again.top_apps("kevin", day) == [("app:winword", 300.0), ("game:roblox", 120.0)]
    assert again.top_sites("kevin", day) == [("khanacademy.org", 60.0)]
    assert again.rule_seconds("kevin", day, "youtube") == 45.0
    assert again.work_day("kevin", day) == {"work": 200.0, "idle": 50.0}
    recent = again.recent_usage("kevin", when - timedelta(hours=1))
    assert recent == {"app": {"winword": 300.0}, "presence": {"active": 400.0}}
    assert again.get_setting("kevin", "bonus:" + day.isoformat()) == 900
    assert again.get_setting(Store.GLOBAL, "mode") == "parental"
    events = again.recent_events(5)
    assert [(e["user"], e["kind"], e["detail"]) for e in events] == [("kevin", "time_up", "logoff (daily)")]
    again.close()


def test_counters_are_written_by_flush_and_settings_at_once(store):
    """Counters are batched (a crash costs at most the seconds since the last flush); a setting -
    a bonus, a limit, a block - must never be lost to a crash, so it is on disk when the call returns."""
    other = sqlite3.connect(store.path)
    try:
        store.add_usage("kevin", TODAY, active=60)
        store.set_setting("kevin", "blocked", True)
        assert other.execute("SELECT COUNT(*) FROM usage").fetchone()[0] == 0
        assert other.execute("SELECT value FROM settings WHERE user='kevin' AND key='blocked'").fetchone() == ("true",)
        store.flush()
        assert other.execute("SELECT active FROM usage WHERE user='kevin'").fetchone() == (60.0,)
        store.log_event("kevin", "bonus", "+15")
        assert other.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 1      # events too
    finally:
        other.close()


def test_close_writes_what_was_still_waiting(tmp_path):
    s = Store(str(tmp_path / "pcmole.db"))
    s.add_usage("kevin", TODAY, active=42)
    s.add_hourly("kevin", datetime.now(), "site", "example.com", 42)
    s.close()
    again = Store(str(tmp_path / "pcmole.db"))
    assert again.usage("kevin", TODAY).active == 42.0
    assert again.recent_usage("kevin", datetime.now() - timedelta(hours=1))["site"] == {"example.com": 42.0}
    again.close()


def test_a_second_flush_does_not_count_the_same_seconds_twice(store):
    when = datetime.now()
    store.add_usage("kevin", TODAY, active=10)
    store.add_hourly("kevin", when, "app", "x", 10)       # hourly rows are *added* to what is stored ...
    store.flush()
    store.flush()                                         # ... so what was written must be forgotten
    store.add_usage("kevin", TODAY, active=5)
    store.add_hourly("kevin", when, "app", "x", 5)
    store.flush()
    again = reopened(store)
    assert again.usage("kevin", TODAY).active == 15.0
    assert again.recent_usage("kevin", when - timedelta(hours=1))["app"]["x"] == 15.0
    again.close()


# -- a write that fails ----------------------------------------------------------------------------------

class FailingConnection:
    """The connection, failing on the ``fail_at``-th statement of a flush (the disk is full, say)."""

    def __init__(self, real, fail_at):
        self._real, self._fail_at, self.count, self.active = real, fail_at, 0, True

    def execute(self, sql, *args):
        if self.active and sql.lstrip().upper().startswith("INSERT"):
            self.count += 1
            if self.count == self._fail_at:
                raise sqlite3.OperationalError("database or disk is full")
        return self._real.execute(sql, *args)

    def __getattr__(self, name):
        return getattr(self._real, name)


@pytest.mark.parametrize("fail_at", [1, 2, 3, 5, 6])
def test_a_flush_that_fails_half_way_writes_nothing_and_loses_nothing(store, fail_at, caplog):
    when = datetime.now()
    store.add_usage("kevin", TODAY, active=100)
    store.flush()
    # six rows wait: one hourly, one usage, one app, one site, one rule, one work
    store.add_usage("kevin", TODAY, active=50)
    store.add_app("kevin", TODAY, "app:x", 50)
    store.add_site("kevin", TODAY, "example.com", 50)
    store.add_rule("kevin", TODAY, "rule", 50)
    store.add_work("kevin", TODAY, "work", 50)
    store.add_hourly("kevin", when, "app", "x", 50)
    real = store._db
    store._db = failing = FailingConnection(real, fail_at)
    store.flush()                                          # logs, never raises
    assert "store flush failed" in caplog.text
    other = sqlite3.connect(store.path)
    try:
        # all or nothing: the transaction was rolled back
        assert other.execute("SELECT active FROM usage").fetchone() == (100.0,)
        for table in ("app_usage", "site_usage", "rule_usage", "work_usage", "usage_hourly"):
            assert other.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0, table
        # what is asked meanwhile is still the truth (memory is ahead of the disk, never behind)
        assert store.usage("kevin", TODAY).active == 150.0
        assert store.recent_usage("kevin", when - timedelta(hours=1))["app"]["x"] == 50.0
        # the disk works again: the next flush writes everything, once
        failing.active = False
        store.flush()
        assert other.execute("SELECT active FROM usage").fetchone() == (150.0,)
        assert other.execute("SELECT seconds FROM usage_hourly").fetchone() == (50.0,)
        assert other.execute("SELECT seconds FROM work_usage").fetchone() == (50.0,)
    finally:
        other.close()
        store._db = real


def test_a_setting_that_cannot_be_written_raises_and_is_not_believed(store):
    store.set_setting("kevin", "bonus", 5)
    real = store._db
    store._db = FailingConnection(real, 1)
    try:
        with pytest.raises(sqlite3.OperationalError):
            store.set_setting("kevin", "bonus", 99)
        assert store.get_setting("kevin", "bonus") == 5     # a grant that is not on disk was not made
    finally:
        store._db = real
    assert reopened(store).get_setting("kevin", "bonus") == 5


def test_a_setting_that_is_no_json_is_refused_before_anything_is_stored(store):
    with pytest.raises(TypeError):
        store.set_setting("kevin", "odd", {1, 2, 3})
    assert store.get_setting("kevin", "odd", "nothing") == "nothing"
    assert store._db.execute("SELECT COUNT(*) FROM settings").fetchone()[0] == 0


def test_the_event_log_never_raises(store):
    store.log_event("kevin", "x", "y" * 5000)
    assert len(store.recent_events(1)[0]["detail"]) == 500
    store._db.close()                                      # whatever happened to the database
    store.log_event("kevin", "x", "after the end")         # ... an event is never worth an exception
    assert store.count_events("kevin", "x", 0, time.time() + 1) == 0


# -- values of every kind --------------------------------------------------------------------------------

SETTINGS = [None, True, False, 0, -1, 2 ** 70, 1.5, "", "text", "ünï©ødé ☃ \U0001f600", [1, "a", None],
            {"a": {"b": [1, 2, {"c": None}]}}, {"until": 1790000000.5, "since": 1789990000}]


@pytest.mark.parametrize("value", SETTINGS, ids=[repr(v)[:24] for v in SETTINGS])
def test_a_setting_comes_back_as_it_went_in(store, value):
    store.set_setting("Kevin", "key", value)
    assert store.get_setting("kevin", "key", "default") == (value if value is not None else None)
    again = reopened(store)
    assert again.get_setting("KEVIN", "key", "default") == value
    assert again.settings_for("kevin") == {"key": value}
    again.close()


def test_a_stored_value_that_is_no_json_is_taken_as_text(store):
    """A row written by hand (or by something else): it must not stop the service from starting."""
    store._db.execute("INSERT INTO settings(user, key, value) VALUES('kevin', 'odd', 'not json {')")
    store._db.execute("INSERT INTO settings(user, key, value) VALUES('kevin', 'empty', NULL)")
    again = reopened(store)
    assert again.get_setting("kevin", "odd") == "not json {" and again.get_setting("kevin", "empty", 7) is None
    again.close()


NAMES = ["plain", "with space", "quote'; DROP TABLE usage;--", 'double"quote', "percent%_like", "back\\slash",
         "ünïcødé-дом.рф", "\U0001f3ae game", "x" * 2000, "new\nline", "tab\there", "semi;colon", "NULL", "0"]


@pytest.mark.parametrize("name", NAMES, ids=[repr(n)[:20] for n in NAMES])
def test_names_from_the_outside_are_data_never_sql(store, name):
    """Program and website names come from the agent - that is, from the monitored user."""
    when = datetime.now()
    store.add_app("kevin", TODAY, name, 10)
    store.add_site("kevin", TODAY, name, 20)
    store.add_rule("kevin", TODAY, name, 30)
    store.add_work("kevin", TODAY, name, 40)
    store.add_hourly("kevin", when, "app", name, 50)
    store.set_setting(name, name, name)
    store.log_event(name, name, name)
    again = reopened(store)
    assert again.top_apps("kevin", TODAY) == [(name, 10.0)]
    assert again.top_sites("kevin", TODAY) == [(name, 20.0)]
    assert again.rule_usage("kevin", TODAY) == {name: 30.0}
    assert again.work_day("kevin", TODAY) == {name: 40.0}
    assert again.recent_usage("kevin", when - timedelta(hours=1)) == {"app": {name: 50.0}}
    assert again.get_setting(name, name) == name
    assert again.recent_events(1, user=name, kind=name)[0]["detail"] == name[:500]
    assert {row[0] for row in again._db.execute("SELECT name FROM sqlite_master WHERE type='table'")} == set(EXPECTED_TABLES)
    assert again._db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    again.close()


@pytest.mark.parametrize("seconds", [0, -5, -0.0])
def test_nothing_is_recorded_for_no_time_or_no_name(store, seconds):
    when = datetime.now()
    store.add_usage("kevin", TODAY, active=seconds, gaming=seconds, browsing=seconds)
    store.add_app("kevin", TODAY, "app:x", seconds)
    store.add_site("kevin", TODAY, "x.com", seconds)
    store.add_rule("kevin", TODAY, "r", seconds)
    store.add_work("kevin", TODAY, "work", seconds)
    store.add_hourly("kevin", when, "app", "x", seconds)
    store.add_app("kevin", TODAY, "", 10)
    store.add_site("kevin", TODAY, "", 10)
    store.add_hourly("kevin", when, "app", "", 10)
    store.flush()
    for table in EXPECTED_TABLES:
        assert store._db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0, table


def test_a_negative_part_never_lowers_a_total(store):
    store.add_usage("kevin", TODAY, active=100, gaming=-50, browsing=20)
    totals = store.usage("kevin", TODAY)
    assert (totals.active, totals.gaming, totals.browsing) == (100.0, 0.0, 20.0)


# -- reading ---------------------------------------------------------------------------------------------

def test_ranges_add_up_days_that_are_in_memory_and_days_that_are_not(store):
    days = [TODAY - timedelta(days=n) for n in range(40)]
    for n, day in enumerate(days):
        store.add_usage("kevin", day, active=60 * (n + 1))
        store.add_rule("kevin", day, "youtube", n + 1)
        store.add_work("kevin", day, "work", 2 * (n + 1))
    again = reopened(store)                                 # nothing is in memory now
    expected = sum(60 * (n + 1) for n in range(40))
    assert again.usage_range("kevin", days[-1], days[0]).active == expected
    assert again.rule_seconds_range("kevin", days[-1], days[0], "youtube") == sum(range(1, 41))
    assert again.work_range("kevin", days[-1], days[0]) == {"work": 2.0 * sum(range(1, 41))}
    assert again.usage_range("kevin", TODAY + timedelta(days=1), TODAY).active == 0      # an empty range
    again.close()


def test_old_days_that_are_only_read_do_not_stay_in_memory(store):
    """The history sensor and an old week's summary read far back; a service that runs for months
    must not keep every day it ever looked at."""
    for n in range(CACHE_DAYS + 5, CACHE_DAYS + 205):
        store.add_usage("kevin", TODAY - timedelta(days=n), active=60)
        store.add_app("kevin", TODAY - timedelta(days=n), "app:x", 60)
    store.flush()                                           # written, and evicted (older than CACHE_DAYS)
    assert not store._usage and not store._apps
    start = TODAY - timedelta(days=CACHE_DAYS + 204)
    assert store.usage_range("kevin", start, TODAY).active == 200 * 60
    assert store.summary_range("kevin", start, TODAY)["apps"] == [{"name": "x", "seconds": 12000}]
    assert len(store._usage) <= CACHE_DAYS + 1 and len(store._apps) <= CACHE_DAYS + 1


def test_an_old_day_that_is_written_to_again_keeps_what_it_had(store):
    old = TODAY - timedelta(days=CACHE_DAYS + 30)
    store.add_usage("kevin", old, active=60)
    store.add_site("kevin", old, "a.com", 60)
    store.flush()                                           # evicted
    store.add_usage("kevin", old, active=30)
    store.add_site("kevin", old, "b.com", 30)
    store.flush()
    again = reopened(store)
    assert again.usage("kevin", old).active == 90.0
    assert dict(again.top_sites("kevin", old)) == {"a.com": 60.0, "b.com": 30.0}
    again.close()


def test_recent_usage_counts_from_the_full_hour_and_merges_what_is_not_written_yet(store):
    base = datetime.combine(TODAY, datetime.min.time()).replace(hour=10)
    store.add_hourly("kevin", base.replace(hour=8, minute=59), "app", "early", 60)
    store.add_hourly("kevin", base.replace(hour=9, minute=1), "app", "word", 120)
    store.flush()
    store.add_hourly("kevin", base.replace(hour=9, minute=30), "app", "word", 30)       # not written yet
    store.add_hourly("kevin", base.replace(hour=10, minute=5), "site", "x.com", 10)
    store.add_hourly("anna", base.replace(hour=9, minute=30), "app", "word", 999)       # somebody else
    usage = store.recent_usage("kevin", base.replace(hour=9, minute=45))                # the hour 09:45 falls in
    assert usage == {"app": {"word": 150.0}, "site": {"x.com": 10.0}}
    assert hour_key(base.replace(hour=9, minute=45)) == f"{TODAY.isoformat()}T09"


def test_the_summary_tells_games_from_programs(store):
    monday = TODAY - timedelta(days=TODAY.weekday())
    store.add_usage("kevin", monday, active=3600)
    store.add_app("kevin", monday, "game:roblox", 1800)
    store.add_app("kevin", monday, "app:roblox", 60)        # the launcher: a program of the same name
    store.add_app("kevin", monday, "legacy", 30)            # no prefix: a program
    store.add_app("kevin", monday, "game:", 10)             # a prefix and no name: kept as it is
    store.add_site("kevin", monday, "khanacademy.org", 600)
    summary = store.summary_range("kevin", monday, monday + timedelta(days=6), top=5)
    assert summary["active_seconds"] == 3600 and summary["days"][monday.isoformat()] == 3600
    assert len(summary["days"]) == 7
    assert summary["games"] == [{"name": "roblox", "seconds": 1800}]
    assert summary["apps"] == [{"name": "roblox", "seconds": 60}, {"name": "legacy", "seconds": 30},
                               {"name": "game:", "seconds": 10}]
    assert summary["sites"] == [{"name": "khanacademy.org", "seconds": 600}]
    assert store.summary_range("kevin", monday, monday, top=0)["apps"] == []


def test_events_are_counted_within_a_window_and_listed_newest_first(store):
    for n, (user, kind) in enumerate([("kevin", "time_up"), ("anna", "time_up"), ("kevin", "bonus"), ("kevin", "time_up")]):
        store._db.execute("INSERT INTO events(ts, user, kind, detail) VALUES(?,?,?,?)", (1000.0 + n, user, kind, str(n)))
    assert store.count_events("kevin", "time_up", 1000, 1004) == 2
    assert store.count_events("KEVIN", "time_up", 1000, 1003) == 1          # the end is not included
    assert store.count_events(None, "time_up", 0, 2000) == 3                # everybody
    assert store.count_events("kevin", "nothing", 0, 2000) == 0
    assert [e["detail"] for e in store.recent_events(10)] == ["3", "2", "1", "0"]
    assert [e["detail"] for e in store.recent_events(2)] == ["3", "2"]
    assert [e["detail"] for e in store.recent_events(10, user="Kevin", kind="time_up")] == ["3", "0"]
    assert [e["detail"] for e in store.recent_events(10, since=1002)] == ["3", "2"]


# -- purging -----------------------------------------------------------------------------------------------

def test_purge_keeps_exactly_the_retention_and_the_hourly_detail_its_own(store):
    for n in (0, 5, HOURLY_KEEP_DAYS - 1, HOURLY_KEEP_DAYS + 1, 29, 30, 31, 200):
        day = TODAY - timedelta(days=n)
        store.add_usage("kevin", day, active=60)
        store.add_app("kevin", day, "app:x", 60)
        store.add_site("kevin", day, "x.com", 60)
        store.add_rule("kevin", day, "r", 60)
        store.add_work("kevin", day, "work", 60)
        store.add_hourly("kevin", datetime.combine(day, datetime.min.time()).replace(hour=12), "app", "x", 60)
        store.set_setting("kevin", f"bonus:{day.isoformat()}", n)
    store.set_setting("kevin", "limit_enabled", True)                       # not dated: never purged
    store._db.execute("INSERT INTO events(ts, user, kind, detail) VALUES(?,?,?,?)", (time.time() - 31 * 86400, "kevin", "old", ""))
    store.log_event("kevin", "new", "")
    store.flush()
    store.purge(30, TODAY)

    def days(table, column="day"):
        return sorted({row[0][:10] for row in store._db.execute(f"SELECT {column} FROM {table}")})

    kept = sorted((TODAY - timedelta(days=n)).isoformat() for n in (0, 5, HOURLY_KEEP_DAYS - 1, HOURLY_KEEP_DAYS + 1, 29, 30))
    for table in ("usage", "app_usage", "site_usage", "rule_usage", "work_usage"):
        assert days(table) == kept, table
    assert days("usage_hourly", "hour") == sorted((TODAY - timedelta(days=n)).isoformat() for n in (0, 5, HOURLY_KEEP_DAYS - 1))
    assert sorted(k for k in store.settings_for("kevin") if k.startswith("bonus:")) == [f"bonus:{d}" for d in kept]
    assert store.get_setting("kevin", "limit_enabled") is True
    assert [e["kind"] for e in store.recent_events(10)] == ["new"]
    again = reopened(store)                                                 # and that is what is on disk
    assert sorted(k for k in again.settings_for("kevin") if k.startswith("bonus:")) == [f"bonus:{d}" for d in kept]
    assert again.usage("kevin", TODAY - timedelta(days=31)).active == 0.0
    again.close()


def test_a_clock_set_far_ahead_does_not_purge_the_real_history(store):
    for n in range(10):
        store.add_usage("kevin", TODAY - timedelta(days=n), active=60)
    store.set_setting("kevin", f"limit:{TODAY.isoformat()}", 30)
    store.log_event("kevin", "bonus", "today")
    store.flush()
    store.purge(30, TODAY + timedelta(days=400))            # a flat CMOS battery, or somebody's idea
    assert store._db.execute("SELECT COUNT(*) FROM usage").fetchone()[0] == 10
    assert store.get_setting("kevin", f"limit:{TODAY.isoformat()}") == 30
    assert len(store.recent_events(5)) == 1


def test_purge_with_no_retention_does_nothing(store):
    store.add_usage("kevin", TODAY - timedelta(days=5000), active=60)
    store.flush()
    store.purge(0, TODAY)
    store.purge(-3, TODAY)
    assert store._db.execute("SELECT COUNT(*) FROM usage").fetchone()[0] == 1


# -- several threads -----------------------------------------------------------------------------------------

def test_counters_stay_exact_with_writers_readers_and_flushes_at_once(store):
    """The main loop counts, the API threads read and write settings, a flush or a purge runs in
    between: every second counted must arrive, exactly once."""
    writers, per_writer = 6, 400
    when = datetime.now()
    errors: list[BaseException] = []
    stop = threading.Event()

    def write(n: int) -> None:
        try:
            for i in range(per_writer):
                store.add_usage(f"user{n % 3}", TODAY, active=1, gaming=0.5)
                store.add_app(f"user{n % 3}", TODAY, f"app:{i % 7}", 1)
                store.add_site(f"user{n % 3}", TODAY, f"site{i % 5}.com", 1)
                store.add_hourly(f"user{n % 3}", when, "app", f"{i % 7}", 1)
                if i % 50 == 0:
                    store.set_setting(f"user{n % 3}", f"k{n}", i)
                    store.log_event(f"user{n % 3}", "tick", str(i))
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    def read_and_flush() -> None:
        try:
            while not stop.is_set():
                store.flush()
                store.usage("user0", TODAY)
                store.top_apps("user1", TODAY, 3)
                store.recent_usage("user2", when - timedelta(hours=1))
                store.recent_events(5)
                store.purge(90, TODAY)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=write, args=(n,)) for n in range(writers)]
    helpers = [threading.Thread(target=read_and_flush) for _ in range(2)]
    for t in threads + helpers:
        t.start()
    for t in threads:
        t.join(60)
    stop.set()
    for t in helpers:
        t.join(60)
    assert not errors, errors
    again = reopened(store)
    for user in ("user0", "user1", "user2"):
        totals = again.usage(user, TODAY)
        assert totals.active == 2 * per_writer and totals.gaming == per_writer          # two writers per user
        assert sum(secs for _name, secs in again.top_apps(user, TODAY, 100)) == 2 * per_writer
        assert sum(secs for _name, secs in again.top_sites(user, TODAY, 100)) == 2 * per_writer
        assert sum(again.recent_usage(user, when - timedelta(hours=1))["app"].values()) == 2 * per_writer
    assert again.count_events(None, "tick", 0, time.time() + 1) == writers * (per_writer // 50)
    assert again._db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    again.close()


# -- against a model -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("seed", range(8))
def test_random_operations_match_a_plain_model(tmp_path, seed):
    """Add, flush, restart, purge and read in a random order: the store always says what a plain
    dictionary says that was told the same things."""
    rng = random.Random(seed)
    path = str(tmp_path / "pcmole.db")
    store = Store(path)
    users = ["kevin", "Anna", "BOB"]
    days = [TODAY - timedelta(days=n) for n in (0, 1, 2, 6, 7, 13, CACHE_DAYS + 1, 40)]
    names = ["app:a", "game:b", "c"]
    usage: dict = {}
    apps: dict = {}
    settings: dict = {}
    retention = 60                                          # longer than the oldest day used: purge keeps all of it

    def check() -> None:
        for user in users:
            for day in days:
                expected = usage.get((user.lower(), day), [0.0, 0.0, 0.0])
                totals = store.usage(user, day)
                assert [totals.active, totals.gaming, totals.browsing] == pytest.approx(expected)
                assert dict(store.top_apps(user, day, 10)) == pytest.approx(apps.get((user.lower(), day), {}))
            assert store.settings_for(user) == {k: v for (u, k), v in settings.items() if u == user.lower()}

    for _step in range(250):
        op = rng.random()
        user, day = rng.choice(users), rng.choice(days)
        key = (user.lower(), day)
        if op < 0.35:
            parts = [rng.choice([0, 0, 1.5, 30]), rng.choice([0, 2.25]), rng.choice([0, 7])]
            store.add_usage(user, day, *parts)
            if any(p > 0 for p in parts):
                totals = usage.setdefault(key, [0.0, 0.0, 0.0])
                for i, part in enumerate(parts):
                    totals[i] += max(0.0, part)
        elif op < 0.6:
            name, secs = rng.choice(names), rng.choice([0.5, 10, 120])
            store.add_app(user, day, name, secs)
            bucket = apps.setdefault(key, {})
            bucket[name] = bucket.get(name, 0.0) + secs
        elif op < 0.72:
            name, value = rng.choice(["limit", "bonus", "blocked"]), rng.choice([None, True, 5, "x", [1, 2]])
            store.set_setting(user, name, value)
            settings[(user.lower(), name)] = value
        elif op < 0.78:
            name = rng.choice(["limit", "bonus", "blocked"])
            store.delete_setting(user, name)
            settings.pop((user.lower(), name), None)
        elif op < 0.88:
            store.flush()
        elif op < 0.93:
            store.purge(retention, TODAY)
        elif op < 0.97:
            store.close()
            store = Store(path)
        else:
            check()
    check()
    store.close()
    store = Store(path)
    check()                                                 # and after a last restart
    assert store._db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    store.close()


# -- speed ---------------------------------------------------------------------------------------------------
# Generous limits (a slow CI machine passes easily): they catch an accident - a query per call, a
# sort of everything on every tick - not a few per cent.

def test_reading_todays_figures_costs_no_query(store):
    store.add_usage("kevin", TODAY, active=60)
    for n in range(300):
        store.add_app("kevin", TODAY, f"app:{n}", n + 1)
        store.add_site("kevin", TODAY, f"site{n}.com", n + 1)
    store.flush()
    statements = []
    store._db.set_trace_callback(statements.append)
    started = time.perf_counter()
    for _ in range(2000):                                   # what the ticks of an hour and more ask
        store.usage("kevin", TODAY)
        store.top_apps("kevin", TODAY, 10)
        store.top_sites("kevin", TODAY, 10)
        store.rule_seconds("kevin", TODAY, "youtube")
        store.get_setting("kevin", "limit_enabled", True)
    elapsed = time.perf_counter() - started
    store._db.set_trace_callback(None)
    assert len(statements) <= 1, statements[:5]             # (the day's rule bucket is read once, then cached)
    assert elapsed < 5.0, f"{elapsed:.2f} s"


def test_a_flush_of_a_busy_half_minute_is_one_short_transaction(store):
    when = datetime.now()
    for user in range(6):
        store.add_usage(f"user{user}", TODAY, active=30, gaming=10, browsing=5)
        for n in range(300):                                # MAX_NAMES_PER_DAY programs and websites each
            store.add_app(f"user{user}", TODAY, f"app:{n}", 1)
            store.add_site(f"user{user}", TODAY, f"site{n}.com", 1)
            store.add_hourly(f"user{user}", when, "app", f"{n}", 1)
    statements = []
    store._db.set_trace_callback(statements.append)
    started = time.perf_counter()
    store.flush()
    elapsed = time.perf_counter() - started
    store._db.set_trace_callback(None)
    assert [s for s in statements if s.strip().upper() in ("BEGIN", "COMMIT")] == ["BEGIN", "COMMIT"]
    assert elapsed < 5.0, f"{elapsed:.2f} s"
    assert store._db.execute("SELECT COUNT(*) FROM app_usage").fetchone()[0] == 1800
    store._db.set_trace_callback(statements.append)
    del statements[:]
    store.flush()                                           # nothing changed: nothing is written
    store._db.set_trace_callback(None)
    assert statements == []


def test_the_database_of_a_year_stays_small_and_quick_to_open(tmp_path):
    """Three users, 90 days kept (the default retention), 40 programs and 40 websites a day."""
    path = str(tmp_path / "pcmole.db")
    store = Store(path)
    for n in range(90):
        day = TODAY - timedelta(days=n)
        for user in ("kevin", "anna", "bob"):
            store.add_usage(user, day, active=7200, gaming=1800, browsing=3600)
            for i in range(40):
                store.add_app(user, day, f"app:program{i}", 100 + i)
                store.add_site(user, day, f"website{i}.example.com", 50 + i)
            store.add_rule(user, day, "youtube", 600)
        store.flush()
    store.close()
    assert os.path.getsize(path) < 8 * 1024 * 1024
    started = time.perf_counter()
    store = Store(path)
    opened = time.perf_counter() - started
    started = time.perf_counter()
    assert store.usage_range("kevin", TODAY - timedelta(days=89), TODAY).active == 90 * 7200
    assert len(store.history("kevin", 60, TODAY)) == 60
    summed = time.perf_counter() - started
    store.close()
    assert opened < 5.0 and summed < 5.0, (opened, summed)


def test_the_setting_values_on_disk_are_json(store):
    """What is stored must stay readable by other tools (and by a newer version)."""
    store.set_setting("kevin", "tamper", {"reason": "agent_killed", "ts": 1.5})
    row = store._db.execute("SELECT value FROM settings WHERE key='tamper'").fetchone()[0]
    assert json.loads(row) == {"reason": "agent_killed", "ts": 1.5}
