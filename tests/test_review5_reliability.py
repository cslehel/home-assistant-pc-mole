"""Reliability and safety work that followed the fourth review (docs/REVIEW-2026-12-SUGGESTIONS.md):
the database's backups and its restore, a start without the database, a flush that writes only
what changed, who asked for a change, the watchdog of the main loop, account changes off the
loop and ``agent.required``."""
import logging
import os
import sqlite3
import threading
import time
from datetime import date, datetime, timedelta

import pytest
import yaml

from pcmole import store as store_module
from pcmole import watchdog as watchdog_module
from pcmole.api import ApiServer
from pcmole.blockworker import BlockWorker, run_block_job
from pcmole.config import ApiConfig, Config, ConfigError
from pcmole.core import Orchestrator
from pcmole.store import SCHEMA_VERSION, Store, backup_files, database_is_sound
from pcmole.watchdog import LoopWatchdog, thread_stacks

from tests.test_orchestrator import FakeApi, FakeBlocker
from tests.test_review4_usecases import Sim, no_hidden_step_failures, shell  # noqa: F401 - the fixtures apply here too

DAY = date(2026, 12, 14)


def filled(path, today=DAY):
    store = Store(str(path))
    store.today = lambda: today
    store.add_usage("kevin", today, active=600)
    store.add_app("kevin", today, "app:notepad", 600)
    store.set_setting("kevin", "blocked_items", ["tiktok.com"])
    store.set_setting("kevin", f"bonus:{today.isoformat()}", 900)
    store.flush()
    return store


def corrupt(path):
    for suffix in ("-wal", "-shm"):
        if os.path.exists(str(path) + suffix):
            os.remove(str(path) + suffix)
    with open(path, "r+b") as fh:
        fh.seek(0)
        fh.write(b"this is not a database any more" * 40)


# -- backups ------------------------------------------------------------------------------------------------

def test_a_backup_is_a_sound_copy_next_to_the_database(tmp_path):
    store = filled(tmp_path / "pcmole.db")
    target = store.backup()
    assert target == str(tmp_path / "pcmole.db") + ".bak-2026-12-14" and os.path.isfile(target)
    assert database_is_sound(target) and store.last_backup == target
    copy = sqlite3.connect(target)
    assert copy.execute("SELECT active FROM usage WHERE user='kevin'").fetchone() == (600.0,)
    assert copy.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    copy.close()
    assert not [f for f in os.listdir(tmp_path) if f.endswith(".tmp")]
    store.close()


def test_what_was_not_flushed_yet_is_in_the_backup(tmp_path):
    store = filled(tmp_path / "pcmole.db")
    store.add_usage("kevin", DAY, active=60)           # in memory only
    copy = sqlite3.connect(store.backup())
    assert copy.execute("SELECT active FROM usage WHERE user='kevin'").fetchone() == (660.0,)
    copy.close()
    store.close()


def test_one_backup_per_day_and_the_oldest_go(tmp_path):
    store = filled(tmp_path / "pcmole.db")
    made = []
    for offset in range(5):
        store.today = lambda offset=offset: DAY + timedelta(days=offset)
        made.append(store.backup(keep=3))
        made.append(store.backup(keep=3))              # the same day again: the same file
    kept = backup_files(store.path)
    assert [os.path.basename(p)[-10:] for p in kept] == ["2026-12-18", "2026-12-17", "2026-12-16"]
    assert len(set(made)) == 5
    store.close()


def test_no_backup_of_a_memory_database_or_with_none_wanted(tmp_path):
    assert Store(":memory:").backup() is None
    store = filled(tmp_path / "pcmole.db")
    assert store.backup(keep=0) is None and backup_files(store.path) == []
    store.close()


def test_a_backup_that_cannot_be_written_is_logged_not_raised(tmp_path, monkeypatch, caplog):
    store = filled(tmp_path / "pcmole.db")
    monkeypatch.setattr(store_module, "database_is_sound", lambda _p: False)
    with caplog.at_level(logging.WARNING, logger="pcmole.store"):
        assert store.backup() is None
    assert "could not be backed up" in caplog.text and backup_files(store.path) == []
    assert not [f for f in os.listdir(tmp_path) if f.endswith(".tmp")]
    store.close()


def test_other_files_are_not_taken_for_backups(tmp_path):
    store = filled(tmp_path / "pcmole.db")
    store.backup()
    for name in ("pcmole.db.bak-yesterday", "pcmole.db.bak-2026-12-13.tmp", "other.db.bak-2026-12-13"):
        (tmp_path / name).write_text("x")
    assert [os.path.basename(p) for p in backup_files(store.path)] == ["pcmole.db.bak-2026-12-14"]
    store.close()


# -- a corrupt database is restored from the newest sound backup ---------------------------------------------------

def test_a_corrupt_database_is_replaced_by_the_newest_backup(tmp_path):
    path = tmp_path / "pcmole.db"
    store = filled(path)
    store.backup()
    store.set_setting("kevin", "after", "the backup")     # lost: it came after the backup
    store.close()
    corrupt(path)
    again = Store(str(path))
    assert again.recovered_from and again.restored_from == str(path) + ".bak-2026-12-14"
    assert again.get_setting("kevin", "blocked_items") == ["tiktok.com"]        # what a parent set is back
    assert again.get_setting("kevin", "bonus:2026-12-14") == 900
    assert again.usage("kevin", DAY).active == 600 and again.get_setting("kevin", "after") is None
    again.set_setting("kevin", "works", True)             # ... and it is a database to write to
    again.close()
    assert Store(str(path)).get_setting("kevin", "works") is True


def test_a_backup_that_is_corrupt_itself_is_passed_over(tmp_path):
    path = tmp_path / "pcmole.db"
    store = filled(path)
    store.backup()
    store.today = lambda: DAY + timedelta(days=1)
    store.set_setting("kevin", "newer", True)
    newest = store.backup()
    store.close()
    corrupt(path)
    corrupt(newest)
    again = Store(str(path))
    assert again.restored_from.endswith("2026-12-14") and again.get_setting("kevin", "newer") is None
    assert again.get_setting("kevin", "blocked_items") == ["tiktok.com"]
    again.close()


def test_without_a_backup_the_database_starts_empty_as_before(tmp_path):
    path = tmp_path / "pcmole.db"
    filled(path).close()
    corrupt(path)
    again = Store(str(path))
    assert again.recovered_from and again.restored_from is None and again.get_setting("kevin", "blocked_items") is None
    again.close()


def test_the_orchestrator_backs_up_with_the_daily_purge_and_says_what_happened(tmp_path):
    cfg = Config.from_dict(yaml.safe_load(f"""
device: {{name: TestPC}}
telemetry: {{interval_seconds: 0}}
storage: {{path: '{(tmp_path / "pcmole.db").as_posix()}', backups: 2}}
time_limits: {{users: [{{name: kevin, daily_limit_minutes: 60}}]}}
"""))
    now = [datetime(2026, 12, 14, 12, 0)]
    orch = Orchestrator(cfg, store=Store(cfg.storage.path), clock=lambda: now[0])
    orch.tick()
    assert [os.path.basename(p) for p in backup_files(cfg.storage.path)] == ["pcmole.db.bak-2026-12-14"]
    orch.tick()
    for day in (15, 16):
        now[0] = datetime(2026, 12, day, 0, 0, 5)
        orch.tick()
    assert [os.path.basename(p)[-10:] for p in backup_files(cfg.storage.path)] == ["2026-12-16", "2026-12-15"]
    assert orch.health()["database"] == "ok"
    orch.store.close()
    corrupt(cfg.storage.path)
    again = Orchestrator(cfg, store=Store(cfg.storage.path), clock=lambda: now[0])
    assert again.health()["database"] == "was corrupt: restored from the backup pcmole.db.bak-2026-12-16"
    assert again.pc_payload([])["service_info"]["database"].startswith("was corrupt")
    again.store.close()


def test_backups_can_be_switched_off_and_are_bounded():
    assert Config.from_dict({"storage": {"backups": 0}}).storage.backups == 0
    assert Config.from_dict({}).storage.backups == 3
    with pytest.raises(ConfigError):
        Config.from_dict({"storage": {"backups": -1}})


# -- a database that cannot be opened is no reason not to start ------------------------------------------------------

@pytest.fixture
def locked_out(monkeypatch):
    """The database file cannot be opened until ``state["open"]`` is set."""
    real = Store._open
    state = {"open": False}

    def open_(path):
        if path != ":memory:" and not state["open"]:
            raise sqlite3.OperationalError("unable to open database file")
        return real(path)

    monkeypatch.setattr(Store, "_open", staticmethod(open_))
    return state


def test_without_the_fallback_a_start_fails_as_it_always_did(tmp_path, locked_out):
    with pytest.raises(sqlite3.OperationalError):
        Store(str(tmp_path / "pcmole.db"))


def test_with_the_fallback_the_store_runs_in_memory_and_says_so(tmp_path, locked_out):
    store = Store(str(tmp_path / "pcmole.db"), fallback=True)
    assert store.unavailable == "unable to open database file"
    store.add_usage("kevin", DAY, active=60)
    store.set_setting("kevin", "blocked", True)
    store.flush()
    assert store.usage("kevin", DAY).active == 60 and store.get_setting("kevin", "blocked") is True
    assert store.backup() is None and store.reopen() is False and store.unavailable


def test_when_the_file_opens_what_was_counted_meanwhile_is_added(tmp_path, locked_out):
    path = tmp_path / "pcmole.db"
    locked_out["open"] = True
    before = Store(str(path))
    before.add_usage("kevin", DAY, active=600, gaming=100)
    before.add_app("kevin", DAY, "game:roblox", 100)
    before.add_site("kevin", DAY, "youtube.com", 50)
    before.add_rule("kevin", DAY, "youtube", 50)
    before.set_setting("kevin", "blocked_items", ["tiktok.com"])
    before.set_setting("kevin", "limit_enabled", True)
    before.log_event("kevin", "bonus", "before")
    before.close()
    locked_out["open"] = False

    store = Store(str(path), fallback=True)
    store.add_usage("kevin", DAY, active=120, gaming=20)
    store.add_app("kevin", DAY, "game:roblox", 20)
    store.add_app("kevin", DAY, "app:notepad", 100)
    store.add_site("kevin", DAY, "youtube.com", 10)
    store.add_rule("kevin", DAY, "youtube", 10)
    store.add_hourly("kevin", datetime(2026, 12, 14, 15, 5), "app", "notepad", 100)
    store.set_setting("kevin", "limit_enabled", False)       # set meanwhile: it wins
    store.log_event("kevin", "bonus", "meanwhile")
    locked_out["open"] = True
    assert store.reopen() is True and store.unavailable is None

    totals = store.usage("kevin", DAY)
    assert (totals.active, totals.gaming) == (720.0, 120.0)
    assert dict(store.top_apps("kevin", DAY)) == {"game:roblox": 120.0, "app:notepad": 100.0}
    assert dict(store.top_sites("kevin", DAY)) == {"youtube.com": 60.0}
    assert store.rule_seconds("kevin", DAY, "youtube") == 60.0
    assert store.get_setting("kevin", "blocked_items") == ["tiktok.com"]       # what the file held is back
    assert store.get_setting("kevin", "limit_enabled") is False
    assert [e["detail"] for e in store.recent_events(5, kind="bonus")] == ["meanwhile", "before"]
    store.add_usage("kevin", DAY, active=30)
    store.close()
    assert Store(str(path)).usage("kevin", DAY).active == 750.0                 # ... and it is on disk
    assert store.reopen() is True                                                # nothing to do any more


def test_the_orchestrator_is_degraded_meanwhile_and_recovers(tmp_path, locked_out):
    path = tmp_path / "pcmole.db"
    locked_out["open"] = True
    earlier = Store(str(path))
    earlier.set_setting("kevin", "blocked_items", ["tiktok.com"])
    earlier.set_setting("_global", "enabled", False)          # the "time limits" switch was off
    earlier.close()
    locked_out["open"] = False

    sim = Sim("""
device: {name: TestPC}
telemetry: {interval_seconds: 0}
time_limits: {users: [{name: kevin, daily_limit_minutes: 60}]}
""")
    orch = sim.orch
    orch.store = orch.timekeeper.store = orch.rules.store = orch.pin.store = Store(str(path), fallback=True)
    orch.store.today = lambda: sim.now.date()
    sim.login()
    sim.show(name="notepad.exe")
    sim.run(60)
    assert sim.api.pc["degraded"] is True and "cannot be opened" in sim.api.pc["health"]["database"]
    assert ("pc", "degraded") in sim.api.events
    assert sim.state()["used_minutes"] == pytest.approx(1.0, abs=0.15) and sim.state()["blocked_count"] == 0   # counted all the same
    locked_out["open"] = True
    sim.run(70)                                               # tried again once a minute
    assert orch.store.unavailable is None
    sim.run(10)
    assert sim.api.pc["degraded"] is False and sim.api.pc["health"]["database"] == "ok"
    assert sim.state()["blocked_count"] == 1                  # what was set from Home Assistant is back
    assert sim.state()["time_limits_enabled"] is False        # ... the switch included
    assert orch.store.recent_events(5, kind="database")


# -- a flush writes the rows that changed ---------------------------------------------------------------------------

def writes(store):
    seen = []
    store._db.set_trace_callback(lambda sql: seen.append(sql) if sql.startswith("INSERT INTO") else None)
    store.flush()
    store._db.set_trace_callback(None)
    return seen


def test_a_flush_writes_only_the_names_that_changed(tmp_path):
    store = Store(str(tmp_path / "pcmole.db"))
    for i in range(300):
        store.add_app("kevin", DAY, f"app:program{i}", 10)
        store.add_site("kevin", DAY, f"site{i}.example", 10)
    assert len(writes(store)) == 600
    store.add_app("kevin", DAY, "app:program7", 5)
    store.add_site("kevin", DAY, "site9.example", 5)
    store.add_rule("kevin", DAY, "games", 5)
    store.add_work("kevin", DAY, "work", 5)
    seen = writes(store)
    assert len(seen) == 4, seen                               # it was 602
    assert writes(store) == []
    store.close()
    again = Store(str(tmp_path / "pcmole.db"))
    apps = dict(again.top_apps("kevin", DAY, 1000))
    assert len(apps) == 300 and apps["app:program7"] == 15 and apps["app:program8"] == 10
    assert dict(again.top_sites("kevin", DAY, 1000))["site9.example"] == 15
    assert again.rule_seconds("kevin", DAY, "games") == 5 and again.work_day("kevin", DAY) == {"work": 5.0}


def test_a_flush_that_fails_writes_the_same_rows_the_next_time(tmp_path, monkeypatch):
    store = Store(str(tmp_path / "pcmole.db"))
    store.add_app("kevin", DAY, "app:a", 10)
    store.flush()
    store.add_app("kevin", DAY, "app:b", 10)
    real = store._rows_to_write
    monkeypatch.setattr(store, "_rows_to_write", lambda *a: (_ for _ in ()).throw(sqlite3.OperationalError("disk full")))
    store.flush()
    assert store._dirty_apps and store._changed["app"]
    monkeypatch.setattr(store, "_rows_to_write", real)
    assert len(writes(store)) == 1
    store.close()
    assert dict(Store(str(tmp_path / "pcmole.db")).top_apps("kevin", DAY)) == {"app:a": 10.0, "app:b": 10.0}


def test_a_day_marked_dirty_as_a_whole_is_written_whole():
    store = Store(":memory:")
    store.add_app("kevin", DAY, "app:a", 10)
    store.add_app("kevin", DAY, "app:b", 10)
    store.flush()
    store._dirty_apps.add(("kevin", DAY.isoformat()))         # (as older code and the tests of the store mark it)
    store.add_app("kevin", DAY, "app:a", 1)
    assert len(writes(store)) == 2


# -- who asked ------------------------------------------------------------------------------------------------------

def test_events_record_who_asked_when_somebody_did():
    store = Store(":memory:")
    store.log_event("kevin", "bonus", "by itself")
    with store.said_by("admin token from 192.168.1.20"):
        store.log_event("kevin", "bonus", "asked for")
        with store.said_by(None):
            store.log_event("kevin", "bonus", "inside")
        store.log_event("kevin", "bonus", "asked again")
    store.log_event("kevin", "bonus", "after")
    events = {e["detail"]: e["origin"] for e in store.recent_events(10)}
    assert events == {"by itself": None, "asked for": "admin token from 192.168.1.20", "inside": None,
                      "asked again": "admin token from 192.168.1.20", "after": None}


def test_who_asked_is_kept_per_thread():
    store = Store(":memory:")
    inside, done = threading.Event(), threading.Event()

    def other():
        inside.wait(5)
        store.log_event("kevin", "bonus", "another thread")
        done.set()

    thread = threading.Thread(target=other)
    thread.start()
    with store.said_by("token from 10.0.0.1"):
        inside.set()
        done.wait(5)
        store.log_event("kevin", "bonus", "this thread")
    thread.join(5)
    assert {e["detail"]: e["origin"] for e in store.recent_events(5)} == {"another thread": None,
                                                                         "this thread": "token from 10.0.0.1"}


def test_a_database_from_before_gets_the_column(tmp_path):
    path = tmp_path / "pcmole.db"
    old = sqlite3.connect(str(path))
    old.executescript("""
        CREATE TABLE events (ts REAL NOT NULL, user TEXT, kind TEXT NOT NULL, detail TEXT);
        CREATE TABLE settings (user TEXT NOT NULL, key TEXT NOT NULL, value TEXT, PRIMARY KEY (user, key));
        INSERT INTO events VALUES (1.0, 'kevin', 'bonus', 'old');
        PRAGMA user_version = 1;
    """)
    old.close()
    store = Store(str(path))
    assert store._db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 2
    with store.said_by("token from 10.0.0.1"):
        store.log_event("kevin", "bonus", "new")
    assert [(e["detail"], e["origin"]) for e in store.recent_events(5)] == [("new", "token from 10.0.0.1"), ("old", None)]
    store.close()
    Store(str(path)).close()                                  # the migration does not run twice


def test_the_api_says_which_token_from_where(tmp_path):
    import json
    import urllib.request

    sim = Sim("""
device: {name: TestPC}
telemetry: {interval_seconds: 0}
time_limits: {users: [{name: kevin, daily_limit_minutes: 60}]}
""")
    sim.login()
    sim.tick()
    server = ApiServer(ApiConfig(enabled=True, host="127.0.0.1", port=0, token="everyday-token-1", admin_token="admin-token-12345"),
                       sim.orch)
    server.start()
    try:
        def post(token, **data):
            request = urllib.request.Request(f"http://127.0.0.1:{server.port}/api/command", method="POST",
                                             data=json.dumps(data).encode(), headers={"Authorization": f"Bearer {token}"})
            with urllib.request.urlopen(request, timeout=5) as response:
                return json.loads(response.read())

        assert post("everyday-token-1", action="add_minutes", user="kevin", minutes=15)["ok"]
        assert post("admin-token-12345", action="set_limit", user="kevin", minutes=90)["ok"]
    finally:
        server.stop()
    assert sim.command(action="add_minutes", user="kevin", minutes=5)["ok"]      # not through the API: nobody to name
    origins = [(e["kind"], e["origin"]) for e in sim.orch.store.recent_events(10, user="kevin")
               if e["kind"] in ("bonus", "limit_today")]
    assert origins == [("bonus", None), ("limit_today", "admin token from 127.0.0.1"), ("bonus", "token from 127.0.0.1")]
    assert sim.orch.api_events(10, "kevin")[0]["origin"] is None                 # the API passes it on


# -- the watchdog of the main loop ------------------------------------------------------------------------------------

class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_a_tick_that_does_not_finish_is_noticed():
    clock, tick = Clock(), [None]
    dog = LoopWatchdog(lambda: tick[0], 300, mono=clock, period=10)
    assert dog.look() is None                       # between ticks
    tick[0] = 1000.0
    for _ in range(30):
        clock.now += 10
        assert dog.look() is None                   # seen running for up to 290 s
    clock.now += 10
    stalled = dog.look()
    assert stalled is not None and stalled >= 300


def test_ticks_that_finish_never_trip_it():
    clock, tick = Clock(), [None]
    dog = LoopWatchdog(lambda: tick[0], 60, mono=clock, period=10)
    for n in range(100):
        tick[0] = float(n)                          # always another tick
        clock.now += 10
        assert dog.look() is None
        tick[0] = None
        clock.now += 10
        assert dog.look() is None


def test_a_pc_that_slept_in_the_middle_of_a_tick_is_no_hung_loop():
    clock, tick = Clock(), [5.0]
    dog = LoopWatchdog(lambda: tick[0], 300, mono=clock, period=10)
    dog.look()
    clock.now += 10
    dog.look()
    clock.now += 8 * 3600                           # the lid was closed
    assert dog.look() is None
    for _ in range(29):
        clock.now += 10
        assert dog.look() is None                   # counted afresh from the wake-up
    clock.now += 10
    assert dog.look() is not None                   # ... but a tick that still hangs is found


def test_the_watchdog_thread_calls_back_once_and_stops(monkeypatch):
    stalled = []
    dog = LoopWatchdog(lambda: 1.0, 0.2, on_stall=stalled.append, period=0.05)
    dog.start()
    deadline = time.monotonic() + 5
    while not stalled and time.monotonic() < deadline:
        time.sleep(0.02)
    time.sleep(0.2)
    dog.stop()
    assert len(stalled) == 1 and stalled[0] >= 0.2


def test_a_limit_of_zero_switches_it_off():
    dog = LoopWatchdog(lambda: 1.0, 0)
    dog.start()
    assert dog._thread is None
    dog.stop()


def test_the_stacks_of_all_threads_are_what_goes_to_the_log():
    text = thread_stacks()
    assert "MainThread" in text and "test_the_stacks_of_all_threads_are_what_goes_to_the_log" in text


def test_the_service_ends_itself_when_its_loop_hangs(monkeypatch, caplog):
    cfg = Config.from_dict(yaml.safe_load("""
device: {name: TestPC}
time_limits: {tick_seconds: 0.2, users: [{name: kevin, daily_limit_minutes: 60}]}
"""))
    orch = Orchestrator(cfg, store=Store(":memory:"))
    ended, release = threading.Event(), threading.Event()
    monkeypatch.setattr(LoopWatchdog, "_end_process", staticmethod(lambda stalled: ended.set()))
    real = watchdog_module.LoopWatchdog.__init__
    monkeypatch.setattr(watchdog_module.LoopWatchdog, "__init__",
                        lambda self, in_progress, limit, **kw: real(self, in_progress, 0.3, period=0.05, **kw))
    ticks = []

    def hang():
        ticks.append(1)
        if len(ticks) == 3:
            release.wait(10)                        # the call into Windows that never returns

    orch._tick = hang
    orch._start_components = orch._shutdown_components = lambda: None
    loop = threading.Thread(target=orch.run, daemon=True)
    loop.start()
    assert ended.wait(10)
    release.set()
    orch.stop()
    loop.join(5)
    assert not loop.is_alive()


def test_the_limit_is_a_setting():
    assert Config.from_dict({}).time_limits.watchdog_seconds == 300
    assert Config.from_dict({"time_limits": {"watchdog_seconds": 0}}).time_limits.watchdog_seconds == 0
    assert Config.from_dict({"time_limits": {"watchdog_seconds": 5}}).time_limits.watchdog_seconds == 60   # (with a warning)
    with pytest.raises(ConfigError):
        Config.from_dict({"time_limits": {"watchdog_seconds": -1}})


# -- account changes off the main loop --------------------------------------------------------------------------------

class SlowBlocker(FakeBlocker):
    def __init__(self, delay=0.0):
        super().__init__()
        self.delay, self.calls, self.fail = delay, [], False

    def block(self, user):
        self.calls.append(("block", user))
        time.sleep(self.delay)
        if self.fail:
            raise OSError("the account database is busy")
        return super().block(user)

    def unblock(self, user):
        self.calls.append(("unblock", user))
        time.sleep(self.delay)
        return super().unblock(user)


def test_a_job_changes_the_account_and_says_how_it_went():
    blocker = SlowBlocker()
    assert run_block_job(blocker, {"user": "kevin", "blocked": True}) == {"user": "kevin", "blocked": True, "ran": True, "ok": True}
    blocker.fail = True
    assert run_block_job(blocker, {"user": "anna", "blocked": True})["ok"] is False


def test_a_check_leaves_an_account_alone_that_is_as_wanted():
    blocker = SlowBlocker()
    blocker.state["kevin"] = True
    job = run_block_job(blocker, {"user": "kevin", "blocked": True, "check": True, "applied": True})
    assert (job["ran"], job["ok"]) == (False, True) and blocker.calls == []
    assert run_block_job(blocker, {"user": "kevin", "blocked": False, "check": True, "applied": True})["ran"] is True
    assert blocker.state["kevin"] is False
    # an account that cannot be read: what was last applied is all there is to go by
    blocker.is_blocked = lambda user: None
    assert run_block_job(blocker, {"user": "kevin", "blocked": False, "check": True, "applied": False})["ran"] is False
    assert run_block_job(blocker, {"user": "kevin", "blocked": False, "check": True, "applied": None})["ran"] is True


def test_the_worker_runs_jobs_in_order_and_only_the_latest_wish_of_a_user():
    blocker, results = SlowBlocker(0.15), []
    worker = BlockWorker(blocker, results.append)
    worker.start()
    worker.submit({"user": "kevin", "blocked": True})
    time.sleep(0.05)                                    # kevin's job is running
    worker.submit({"user": "anna", "blocked": True})
    worker.submit({"user": "anna", "blocked": False})   # replaces anna's waiting job
    worker.submit({"user": "anna", "blocked": False, "check": True})   # adds nothing to it
    assert worker.busy_with("kevin") and worker.busy_with("anna") and not worker.idle
    deadline = time.monotonic() + 5
    while len(results) < 2 and time.monotonic() < deadline:
        time.sleep(0.02)
    assert worker.stop() is True and worker.idle
    assert blocker.calls == [("block", "kevin"), ("unblock", "anna")]
    assert [(r["user"], r["blocked"], r["ok"]) for r in results] == [("kevin", True, True), ("anna", False, True)]
    worker.submit({"user": "kevin", "blocked": False})  # stopped: nothing more is taken
    assert worker.idle


def test_the_running_loop_does_not_wait_for_an_account_change():
    cfg = Config.from_dict(yaml.safe_load("""
device: {name: TestPC}
telemetry: {interval_seconds: 0}
api: {enabled: true, push_interval_seconds: 0}
time_limits: {tick_seconds: 0.2, watchdog_seconds: 0, users: [{name: kevin, daily_limit_minutes: 60}]}
"""))
    release, api = threading.Event(), FakeApi()

    class HeldBlocker(SlowBlocker):
        def block(self, user):                     # net.exe, taking its time
            self.calls.append(("block", user))
            release.wait(20)
            self.state[user] = True
            return True

    blocker = HeldBlocker()
    orch = Orchestrator(cfg, store=Store(":memory:"), blocker=blocker, api=api, clock=lambda: datetime(2026, 12, 14, 15, 0))
    orch.timekeeper.set_manually_blocked("kevin", True)
    loop = threading.Thread(target=orch.run, daemon=True)
    loop.start()

    def wait_for(condition, seconds=10):
        deadline = time.monotonic() + seconds
        while not condition() and time.monotonic() < deadline:
            time.sleep(0.01)
        return condition()

    try:
        assert wait_for(lambda: blocker.calls == [("block", "kevin")])
        started, ticks = time.monotonic(), orch._stats["ticks"]
        assert orch.api_command({"action": "refresh"}) == {"ok": True}       # the lock is free while the change runs
        assert time.monotonic() - started < 2.0
        assert wait_for(lambda: orch._stats["ticks"] >= ticks + 3)           # ... and the loop goes on ticking
        assert ("user/kevin", "login_blocked") not in api.events             # not announced before it is done
        assert orch._block_applied == {}
        release.set()
        assert wait_for(lambda: ("user/kevin", "login_blocked") in api.events)
        assert blocker.state["kevin"] is True and orch._block_applied == {"kevin": True}
        assert [e["kind"] for e in orch.store.recent_events(5, kind="login_block")] == ["login_block"]
    finally:
        release.set()
        orch.stop()
        loop.join(10)
    assert not loop.is_alive() and orch._block_worker is None


def test_a_change_that_fails_is_not_announced_and_is_tried_again():
    sim = Sim("""
device: {name: TestPC}
telemetry: {interval_seconds: 0}
time_limits: {reassert_block_seconds: 30, users: [{name: kevin, daily_limit_minutes: 60}]}
""")
    sim.orch.blocker = blocker = SlowBlocker()
    blocker.fail = True
    sim.orch.timekeeper.set_manually_blocked("kevin", True)
    sim.run(10)
    assert "login_blocked" not in sim.events() and sim.orch._block_applied.get("kevin") is not True
    blocker.fail = False
    sim.run(40)                                         # the next time the blocks are made sure of
    assert blocker.state["kevin"] is True and sim.orch._block_applied["kevin"] is True


# -- agent.required ----------------------------------------------------------------------------------------------------

REQUIRED = """
device: {name: TestPC}
telemetry: {interval_seconds: 0}
agent: {required: lock}
time_limits:
  users:
    - name: kevin
      daily_limit_minutes: 600
      rules: [{name: Games, apps: [game.exe], blocked: true}]
    - name: anna
      daily_limit_minutes: 600
    - {name: dad, unlimited: true}
"""


def required_sim(text=REQUIRED):
    sim = Sim(text)

    def disconnect(sid):                                # what Windows does: the lock screen
        sim.sessions.disconnected.append(sid)
        for session in sim.sessions.sessions:
            if session.session_id == sid:
                session.locked = True

    def fresh_sessions():                               # as Windows hands them out: new each time, without a report
        for session in sim.sessions.sessions:
            session.report = None
        return list(sim.sessions.sessions)

    sim.sessions.disconnect = disconnect
    sim.sessions.list_sessions = fresh_sessions
    sim.login("kevin", 2)
    sim.show(2, name="notepad.exe")
    sim.run(60)
    return sim


def test_the_setting_and_its_bounds():
    agent = Config.from_dict({}).agent
    assert (agent.required, agent.required_after_seconds) == ("off", 120)
    assert Config.from_dict({"agent": {"required": "LogOff"}}).agent.required == "logoff"
    assert Config.from_dict({"agent": {"required": False}}).agent.required == "off"
    with pytest.raises(ConfigError):
        Config.from_dict({"agent": {"required": "kill"}})
    # never sooner than the watchdog needs to put a new agent in a silent one's place
    assert Config.from_dict({"agent": {"required": "lock", "required_after_seconds": 30}}).agent.required_after_seconds == 120


def test_a_seat_whose_agent_stays_away_is_locked():
    sim = required_sim()
    assert sim.sessions.disconnected == [] and sim.events() == ["login_unblocked"]
    del sim.reports[2]                                  # the agent was ended, or kept from connecting
    sim.agents.connected.discard(2)
    sim.run(45 + 110)                                   # the last report goes stale, then the wait begins
    assert sim.sessions.disconnected == []
    sim.run(20)
    assert sim.sessions.disconnected == [2]             # no agent to ask: the session is disconnected (the lock screen)
    assert sim.events() == ["agent_required", "presence_away"]      # (the seat shows the lock screen now)
    assert sim.sessions.messages[-1][0] == 2 and "helper program" in sim.sessions.messages[-1][2]
    assert sim.orch.store.recent_events(1, kind="agent_required")[0]["detail"].startswith("session=2 action=lock")
    sim.run(120)
    assert sim.events() == []                           # told once, for as long as it lasts


def test_an_agent_that_comes_back_in_time_changes_nothing():
    sim = required_sim()
    report = sim.reports.pop(2)
    sim.run(45 + 100)
    sim.reports[2] = report                             # the watchdog's new agent
    sim.run(600)
    assert sim.sessions.disconnected == [] and "agent_required" not in sim.events()


def test_a_locked_seat_starts_afresh_when_it_is_unlocked():
    sim = required_sim()
    del sim.reports[2]
    sim.agents.connected.discard(2)
    sim.run(45 + 130)
    assert sim.sessions.disconnected == [2] and sim.sessions.sessions[0].locked is True
    sim.run(600)
    assert sim.sessions.disconnected == [2]
    sim.sessions.sessions[0].locked = False             # unlocked, still without an agent
    sim.run(100)
    assert sim.sessions.disconnected == [2]
    sim.run(40)
    assert sim.sessions.disconnected == [2, 2] and sim.events().count("agent_required") == 2


def test_only_those_with_something_for_an_agent_to_enforce():
    sim = required_sim()
    sim.login("anna", 3)                                # limited, but no rules: time limits need no agent
    sim.login("dad", 4)
    sim.run(600)
    assert sim.sessions.disconnected == [] and sim.sessions.logged_off == []
    # ... until focus mode is on for her
    assert sim.command(action="focus", user="anna", minutes=60)["ok"]
    sim.run(200)
    assert sim.sessions.disconnected == [3]


def test_logoff_instead_of_lock():
    sim = required_sim(REQUIRED.replace("required: lock", "required: logoff"))
    del sim.reports[2]
    sim.agents.connected.discard(2)
    sim.run(45 + 130)
    assert sim.sessions.logged_off == [2] and sim.sessions.disconnected == []


def test_off_is_off_and_limits_switched_off_need_no_agent():
    sim = required_sim(REQUIRED.replace("required: lock", "required: 'off'"))
    del sim.reports[2]
    sim.run(900)
    assert sim.sessions.disconnected == []
    sim = required_sim()
    assert sim.command(action="limit_enabled", user="kevin", enabled=False)["ok"]
    del sim.reports[2]
    sim.run(900)
    assert sim.sessions.disconnected == []


def test_a_pc_that_slept_is_not_a_missing_agent():
    sim = required_sim()
    del sim.reports[2]
    sim.agents.connected.discard(2)
    sim.run(45 + 60)
    sim.jump_to(sim.now + timedelta(hours=8))           # the lid was closed with the wait half over
    sim.run(60)
    assert sim.sessions.disconnected == []
    sim.run(80)
    assert sim.sessions.disconnected == [2]


# -- states that carry only what changed --------------------------------------------------------------------------------

def test_the_parts_of_a_state_and_what_a_client_is_sent():
    import json

    from pcmole.api import FULL_STATE_SECONDS, StateParts, _WsClient

    def state(cpu=1, kevin=10, anna=5):
        users = {"kevin": {"used_minutes": kevin}}
        if anna is not None:
            users["anna"] = {"used_minutes": anna}
        return {"type": "state", "pc": {"cpu_percent": cpu}, "users": users}

    client = _WsClient.__new__(_WsClient)              # (no socket: only what it would be sent is looked at)
    client._sent_pc, client._sent_users, client._full_at = None, {}, float("-inf")
    send = lambda message, now: json.loads(client.state_text(StateParts(message), now))      # noqa: E731

    first = send(state(), 100.0)
    assert first == state()                             # the first is the whole state, as it always was
    assert send(state(), 105.0) == {"type": "state", "partial": True, "users": {}, "users_all": ["kevin", "anna"]}
    assert send(state(kevin=11), 110.0) == {"type": "state", "partial": True, "users": {"kevin": {"used_minutes": 11}},
                                            "users_all": ["kevin", "anna"]}
    assert send(state(cpu=2, kevin=11), 115.0) == {"type": "state", "partial": True, "pc": {"cpu_percent": 2}, "users": {},
                                                   "users_all": ["kevin", "anna"]}
    gone = send(state(cpu=2, kevin=11, anna=None), 120.0)
    assert gone == {"type": "state", "partial": True, "users": {}, "users_all": ["kevin"]}
    back = send(state(cpu=2, kevin=11), 125.0)          # somebody who is back is sent again, changed or not
    assert back["users"] == {"anna": {"used_minutes": 5}}
    whole = send(state(cpu=2, kevin=11), 100.0 + FULL_STATE_SECONDS)
    assert whole == state(cpu=2, kevin=11) and "partial" not in whole       # once a minute: everything
    assert "partial" in send(state(cpu=2, kevin=11), 101.0 + FULL_STATE_SECONDS)


def test_only_clients_that_asked_get_partial_states():
    import json

    from pcmole.api import ApiServer, _WsClient

    class Listener:
        """What a connection is sent, without a socket."""

        def __init__(self, delta):
            self.delta, self.alive, self.texts = delta, True, []
            self._sent_pc, self._sent_users, self._full_at = None, {}, float("-inf")

        state_text = _WsClient.state_text

        def send_text(self, text):
            self.texts.append(json.loads(text))
            return True

    server = ApiServer(ApiConfig(enabled=True, host="127.0.0.1", port=0), None)
    old, new = Listener(False), Listener(True)
    server._clients = [old, new]
    message = {"type": "state", "pc": {"cpu_percent": 1}, "users": {"kevin": {"used_minutes": 10}}}
    for _ in range(3):
        assert server.push(message) == 2
    assert old.texts == [message, message, message]                  # an integration from before: untouched
    assert new.texts[0] == message and new.texts[1] == new.texts[2] == \
        {"type": "state", "partial": True, "users": {}, "users_all": ["kevin"]}
    event = {"type": "event", "event": "time_up", "user": "kevin"}
    server.push(event)
    assert old.texts[-1] == new.texts[-1] == event                   # events go to everybody as they are
    sizes = [len(json.dumps(t)) for t in new.texts[:3]]
    assert sizes[1] < sizes[0]


def test_a_real_connection_with_and_without_delta():
    """Over a real socket: /api/ws?delta=1 gets partial states, /api/ws the whole state every time."""
    import base64
    import json
    import socket
    import struct

    from pcmole.api import ApiServer

    sim = Sim("""
device: {name: TestPC}
telemetry: {interval_seconds: 3600}
time_limits: {users: [{name: kevin, daily_limit_minutes: 60}]}
""")
    sim.login()
    sim.tick()
    server = ApiServer(ApiConfig(enabled=True, host="127.0.0.1", port=0, token="everyday-token-1"), sim.orch)
    server.start()
    sim.orch.api = server

    def connect(path):
        sock = socket.create_connection(("127.0.0.1", server.port), timeout=5)
        key = base64.b64encode(b"0123456789abcdef").decode()
        sock.sendall((f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{server.port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                      f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\nAuthorization: Bearer everyday-token-1\r\n\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            head += sock.recv(1)
        assert b" 101 " in head.split(b"\r\n")[0]
        return sock

    def read(sock):
        def exactly(n):
            data = b""
            while len(data) < n:
                chunk = sock.recv(n - len(data))
                assert chunk
                data += chunk
            return data

        first, second = exactly(2)
        length = second & 0x7F
        if length == 126:
            length = struct.unpack("!H", exactly(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", exactly(8))[0]
        return json.loads(exactly(length).decode("utf-8"))

    def next_state(sock):
        while True:
            message = read(sock)
            if message.get("type") == "state":
                return message

    whole, partial = connect("/api/ws"), connect("/api/ws?delta=1")
    try:
        assert read(whole)["type"] == read(partial)["type"] == "hello"
        deadline = time.monotonic() + 5
        while server.client_count < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        sim.run(5)
        first_whole, first_partial = next_state(whole), next_state(partial)
        assert first_whole == first_partial and "partial" not in first_partial and set(first_partial["users"]) == {"kevin"}
        sim.run(5)
        again_whole, again_partial = next_state(whole), next_state(partial)
        assert set(again_whole) == {"type", "pc", "users"} and again_whole["users"]["kevin"]["user"] == "kevin"
        assert again_partial["partial"] is True and again_partial["users_all"] == ["kevin"] and "pc" not in again_partial
        assert len(json.dumps(again_partial)) < len(json.dumps(again_whole))      # (kevin's minutes moved on: his part is in it)
    finally:
        whole.close()
        partial.close()
        server.stop()


# -- an update must not keep the service from starting ----------------------------------------------------------------

BEFORE_THIS_VERSION = """
device: {name: TestPC}
api: {enabled: true, host: 0.0.0.0, token: abcd}
power: {wol_port: 99999}
telemetry: {devices_interval_seconds: -1}
hardware_sensors: {exclude: ['*fan']}
commands: {broken: {command: null}, fine: {command: "echo hi"}}
time_limits:
  users:
    - {name: kevin, daily_limit_minutes: 60, display_name: [K, evin]}
"""


def test_a_file_an_older_version_ran_with_is_refused_when_it_is_edited_or_checked(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(BEFORE_THIS_VERSION, encoding="utf-8")
    with pytest.raises(ConfigError) as error:
        Config.load(str(path))
    assert "is not a valid regular expression" in str(error.value) or "too short" in str(error.value) \
        or "wol_port" in str(error.value) or "command" in str(error.value) or "display_name" in str(error.value)
    with pytest.raises(ConfigError):
        Config.from_dict(yaml.safe_load(BEFORE_THIS_VERSION))
    assert Config.load(str(path), tolerant=True).tolerated        # ... and the next strict load refuses again:
    with pytest.raises(ConfigError):
        Config.load(str(path))


def test_the_service_starts_with_it_all_the_same_and_says_what_is_wrong(tmp_path):
    from pcmole.hardening import LAST_GOOD_CONFIG, load_config_or_last_good

    path = tmp_path / "config.yaml"
    path.write_text(BEFORE_THIS_VERSION, encoding="utf-8")
    (tmp_path / LAST_GOOD_CONFIG).write_text(BEFORE_THIS_VERSION, encoding="utf-8")     # after an update: the same file
    cfg, problem = load_config_or_last_good(str(path), str(tmp_path))
    assert cfg.source_path == str(path)
    assert "has settings this version no longer accepts" in problem and "check-config" in problem
    for part in ("api.token is too short", "power.wol_port", "telemetry.devices_interval_seconds", "hardware_sensors.exclude",
                 "command 'broken'", "display_name"):
        assert part in problem, part
    assert "abcd" not in problem                                  # the token itself is not repeated
    # the limits are what the file says, and what was refused is as it was or safe
    assert cfg.user_policy("kevin").daily_limits[0] == 60 and cfg.user_policy("kevin").label == "kevin"
    assert cfg.api.token == "abcd" and cfg.api.host == "0.0.0.0"   # Home Assistant stays connected - and shows the problem
    assert cfg.power.wol_port == 9 and cfg.telemetry.devices_interval_seconds == 300
    assert [c.name for c in cfg.commands] == ["fine"]
    assert len(cfg.tolerated) == 6 and all(any(t in w for w in cfg.warnings) for t in cfg.tolerated)
    # without a copy at all (a first start after an update that also lost it): the same
    (tmp_path / LAST_GOOD_CONFIG).unlink()
    again, problem_again = load_config_or_last_good(str(path), str(tmp_path))
    assert again.tolerated == cfg.tolerated and problem_again == problem


def test_the_orchestrator_reports_it_until_the_file_is_corrected(tmp_path):
    from pcmole.hardening import load_config_or_last_good

    path = tmp_path / "config.yaml"
    path.write_text(BEFORE_THIS_VERSION.replace("host: 0.0.0.0", "host: 0.0.0.0, push_interval_seconds: 0"), encoding="utf-8")
    cfg, problem = load_config_or_last_good(str(path), str(tmp_path))
    api = FakeApi()
    orch = Orchestrator(cfg, store=Store(":memory:"), api=api, clock=lambda: datetime(2026, 12, 14, 15, 0))
    orch.config_problem = problem                                  # (what the service does at its start)
    for _ in range(4):
        orch.tick()
    assert api.pc["degraded"] is True and "no longer accepts" in api.pc["config_problem"]
    assert ("pc", "config_invalid") in api.events
    path.write_text("device: {name: TestPC}\napi: {enabled: true, host: 0.0.0.0, token: a-long-enough-token, push_interval_seconds: 0}\n"
                    "time_limits: {users: [{name: kevin, daily_limit_minutes: 60}]}\n", encoding="utf-8")
    assert orch.reload_config()["ok"] is True
    orch.tick()
    orch.tick()
    assert orch.config_problem is None and api.pc["degraded"] is False and orch.cfg.tolerated == []


def test_what_was_never_accepted_still_keeps_the_last_good_copy_or_the_error(tmp_path):
    from pcmole.hardening import LAST_GOOD_CONFIG, load_config_or_last_good

    good = "device: {name: TestPC}\ntime_limits: {users: [{name: kevin, daily_limit_minutes: 60}]}\n"
    path = tmp_path / "config.yaml"
    path.write_text("mode: neither\n", encoding="utf-8")         # a typing error, not a matter of versions
    with pytest.raises(ConfigError):
        load_config_or_last_good(str(path), str(tmp_path))         # nothing to fall back on: as before
    (tmp_path / LAST_GOOD_CONFIG).write_text(good, encoding="utf-8")
    cfg, problem = load_config_or_last_good(str(path), str(tmp_path))
    assert cfg.user_policy("kevin") is not None and "running with the last configuration that worked" in problem
    assert cfg.tolerated == []
    # a short token in an *edit* with a good copy at hand: the copy is used, as for any other mistake
    path.write_text(good + "api: {enabled: true, host: 0.0.0.0, token: abcd}\n", encoding="utf-8")
    cfg, problem = load_config_or_last_good(str(path), str(tmp_path))
    assert cfg.api.enabled is False and "too short" in problem and "last configuration that worked" in problem
    path.write_text(good, encoding="utf-8")
    assert load_config_or_last_good(str(path), str(tmp_path))[1] is None


def test_the_tolerant_way_leaves_nothing_behind_for_the_next_load():
    import threading as _threading

    from pcmole import config as config_module

    assert getattr(config_module._tolerant, "found", None) is None
    seen = []
    worker = _threading.Thread(target=lambda: seen.append(getattr(config_module._tolerant, "found", None)))
    worker.start()
    worker.join()
    assert seen == [None]
