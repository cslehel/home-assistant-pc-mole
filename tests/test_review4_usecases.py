"""Whole use cases, from the first tick to the last, and the things that have to agree with each
other: the entity catalog, the state the service publishes for it, the commands it takes back,
and what the Home Assistant integration and the documentation send.  (Fourth review.)

Everything that could reach the real PC is a stand-in here, and a guard fails the test if
anything gets past them: power commands, Windows Update, shell commands.
"""
import json
import math
import os
import random
import re
import subprocess
import sys
from datetime import datetime, timedelta

import pytest
import yaml

from pcmole.config import Config
from pcmole.core import Orchestrator, notify_level
from pcmole.models import AgentReport, ForegroundInfo, SessionInfo
from pcmole.power import PowerControl
from pcmole.store import Store
from pcmole.telemetry import Telemetry
from pcmole.updater import SelfUpdate
from pcmole.winupdate import WindowsUpdate

from tests.test_orchestrator import FakeAgentServer, FakeApi, FakeBlocker, FakeSessions

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
START = datetime(2026, 9, 28, 15, 0, 0)      # a Monday


# -- nothing here touches the PC --------------------------------------------------------------------------

class FakePower:
    delay = 10

    def __init__(self):
        self.calls = []

    def shutdown(self, message="", delay=None):
        self.calls.append(("shutdown", delay))

    def reboot(self, message="", delay=None):
        self.calls.append(("reboot", delay))

    def cancel(self):
        self.calls.append(("cancel", None))

    def sleep(self):
        self.calls.append(("sleep", None))
        return True

    def hibernate(self):
        self.calls.append(("hibernate", None))
        return True


class FakeWindowsUpdate:
    """The state of the real class (read-only), its two triggers recorded instead of run."""

    def __init__(self, cfg):
        self.cfg = cfg
        self._real = WindowsUpdate(cfg)
        self.calls = []

    def snapshot(self):
        return self._real.snapshot()

    def check_now(self):
        self.calls.append("check")

    def install(self):
        self.calls.append("install")
        return True

    def stop(self):
        pass


@pytest.fixture(autouse=True)
def shell(monkeypatch):
    """Fails the test when a power command or a program would really be run; shell commands
    the service starts itself are recorded here instead."""
    started = []

    def refuse(*_args, **_kwargs):
        raise AssertionError("a test reached the real PC")

    monkeypatch.setattr(PowerControl, "_shutdown_exe", refuse)
    monkeypatch.setattr(PowerControl, "_suspend", refuse)
    monkeypatch.setattr(WindowsUpdate, "_uso", refuse, raising=True)
    monkeypatch.setattr(subprocess, "Popen", lambda command, **kwargs: started.append(command))
    monkeypatch.setattr(subprocess, "run", refuse)
    return started


@pytest.fixture(autouse=True)
def no_hidden_step_failures(monkeypatch):
    """A step of the tick that raises is isolated in production; in these tests it is a bug."""
    finish = Orchestrator._finish_tick

    def strict(self, now_ts):
        assert not self._failing_steps, self._failing_steps
        finish(self, now_ts)

    monkeypatch.setattr(Orchestrator, "_finish_tick", strict)


class Sim:
    """An orchestrator on a clock of its own: the wall clock, the monotonic clock and the time
    of day all move together, the agents report as they do (also between changes), and a
    session that is logged off is gone."""

    def __init__(self, text: str, start: datetime = START, tmp_path=None, **parts):
        cfg = Config.from_dict(yaml.safe_load(text))
        cfg.api.enabled, cfg.api.push_interval_seconds = True, 0
        self.start, self.t = start, 0.0
        self.sessions, self.blocker, self.api = FakeSessions(), FakeBlocker(), FakeApi()
        self.agents = FakeAgentServer()
        self.power = FakePower()
        self.orch = Orchestrator(cfg, store=Store(":memory:"), sessions=self.sessions, blocker=self.blocker,
                                 api=self.api, clock=lambda: self.now, agent_server=self.agents, power=self.power,
                                 **parts)
        self.orch._wall = lambda: self.start.timestamp() + self.t
        self.orch._mono = lambda: 1000.0 + self.t
        self.reports: dict[int, AgentReport] = {}
        self._seen = 0

    @property
    def now(self) -> datetime:
        return self.start + timedelta(seconds=self.t)

    def login(self, user="kevin", sid=2, **kw) -> None:
        self.sessions.sessions = [s for s in self.sessions.sessions if s.session_id != sid]
        self.sessions.sessions.append(SessionInfo(session_id=sid, user=user, state=kw.get("state", "active"),
                                                  locked=kw.get("locked", False), idle_seconds=kw.get("idle", 0.0)))
        self.agents.connected.add(sid)

    def show(self, sid=2, name="chrome.exe", domain=None, idle=0.0, locked=False, title="", **kw) -> None:
        """What the agent of the seat reports from now on."""
        fg = ForegroundInfo(pid=100 + sid, name=name, title=title) if name else None
        self.reports[sid] = AgentReport(session_id=sid, ts=0.0, idle_seconds=idle, locked=locked, foreground=fg,
                                        domain=domain, **kw)

    def tick(self) -> None:
        for sid, rep in self.reports.items():
            if any(s.session_id == sid for s in self.sessions.sessions):
                self.orch.on_agent_report(sid, rep)
        self.orch.tick()

    def run(self, seconds: float, step: float = 5.0) -> None:
        end = self.t + seconds
        while self.t < end - 1e-9:
            self.t = min(end, self.t + step)
            self.tick()

    def jump_to(self, when: datetime) -> None:
        """The PC slept until ``when`` (no ticks in between)."""
        self.t = (when - self.start).total_seconds()
        self.tick()

    def events(self, user="kevin") -> list[str]:
        """The events announced for ``user`` since the last look (None: those of the PC)."""
        new, self._seen = self.api.messages[self._seen:], len(self.api.messages)
        return [m["event"] for m in new if m.get("user") == user]

    def state(self, user="kevin") -> dict:
        return self.api.users[user]

    def command(self, **data) -> dict:
        return self.orch.api_command(data)


# -- a school day ---------------------------------------------------------------------------------------------

SCHOOL_DAY = """
device: {name: TestPC}
telemetry: {interval_seconds: 0}
time_limits:
  users:
    - name: kevin
      daily_limit_minutes: 60
      warn_at_minutes: [15, 5, 1]
      grace_seconds: 60
      action: logoff
    - {name: dad, unlimited: true}
"""


def test_a_school_day_from_login_to_the_next_morning():
    sim = Sim(SCHOOL_DAY)
    sim.login()
    sim.show(domain="khanacademy.org", title="Khan Academy")
    sim.tick()
    assert sim.events() == ["login_unblocked"]            # whatever state the account was left in: open now
    assert sim.blocker.state == {"kevin": False}

    sim.run(44 * 60)
    assert sim.events() == [] and sim.state()["used_minutes"] == 44.0 and sim.state()["remaining_minutes"] == 16.0
    sim.run(60)
    assert sim.events() == ["warning"]                    # 15 minutes left
    sim.run(10 * 60)
    assert sim.events() == ["warning"]                    # 5
    sim.run(4 * 60)
    assert sim.events() == ["warning"]                    # 1
    warnings = [m for _sid, m in sim.agents.messages("notify")]
    assert [m["title"] for m in warnings] == ["15 minutes left", "5 minutes left", "1 minute left"]
    assert all(m["level"] == "warning" for m in warnings)

    sim.run(55)
    assert sim.events() == [] and sim.blocker.state["kevin"] is False       # 59:55: still his
    sim.run(10)
    assert sim.events() == ["login_blocked", "grace_started"]               # the hour is up
    assert sim.blocker.state["kevin"] is True and sim.state()["grace_active"] is True
    assert sim.state()["out_of_time"] is True and sim.state()["limiting_factor"] == "daily"
    assert sim.sessions.logged_off == []                                    # a minute to save his work
    sim.run(60)
    assert sim.events() == ["time_up", "logged_off"]
    assert sim.sessions.logged_off == [2] and sim.state()["used_minutes"] == 61.0     # the hour and the grace period
    assert sim.state()["status"] == "logged_off" and sim.state()["login_blocked"] is True

    # he gets in again (logoff_only, or a block that did not take): out at once, without another minute
    sim.run(30)
    sim.login()
    sim.run(5)
    assert sim.sessions.logged_off == [2, 2]
    sim.run(35)
    assert sim.events() == ["time_up", "logged_in", "logged_off"]
    assert sim.state()["used_minutes"] <= 61.2

    # a parent gives 15 minutes: the login opens, the time counts on from where it was
    assert sim.command(action="add_minutes", user="kevin", minutes=15) == {"ok": True}
    sim.run(5)
    assert sim.events() == ["login_unblocked"] and sim.blocker.state["kevin"] is False
    assert sim.state()["bonus_minutes"] == 15 and sim.state()["out_of_time"] is False
    sim.login()
    sim.run(14 * 60)
    assert sim.events() == ["logged_in", "warning", "warning", "login_blocked", "grace_started"]
    sim.run(3 * 60)
    assert sim.events() == ["time_up", "logged_off"] and sim.sessions.logged_off == [2, 2, 2]
    assert 76.0 <= sim.state()["used_minutes"] <= 76.3                      # 60 + 15 + the grace period

    # the next morning: a new day, a new hour
    sim.jump_to(datetime(2026, 9, 29, 0, 0, 5))
    sim.run(10)
    assert sim.events() == ["login_unblocked"] and sim.blocker.state["kevin"] is False
    state = sim.state()
    assert (state["date"], state["used_minutes"], state["remaining_minutes"], state["bonus_minutes"]) == ("2026-09-29", 0.0, 60.0, 0)
    assert state["history"][-2] == {"date": "2026-09-28", "active_minutes": pytest.approx(76.1, abs=0.2),
                                    "gaming_minutes": 0.0, "browsing_minutes": pytest.approx(76.1, abs=0.3)}
    assert state["tamper"] is False and sim.api.pc["degraded"] is False
    # the parent's account was never limited, counted or blocked
    assert "dad" not in sim.blocker.state and sim.power.calls == []


def test_time_counts_only_while_somebody_is_at_the_seat():
    sim = Sim(SCHOOL_DAY.replace("action: logoff", "action: logoff\n      count_idle: false"))
    sim.login()
    sim.show(name="winword.exe")
    sim.tick()
    sim.run(10 * 60)                                      # ten minutes of typing
    sim.show(name="winword.exe", idle=1200.0)             # then lunch: no input for twenty minutes and more
    sim.sessions.sessions[0].idle_seconds = 1200.0
    sim.run(30 * 60)
    assert sim.state()["used_minutes"] == pytest.approx(10.0, abs=0.2) and sim.state()["presence"] == "away"
    sim.show(name="winword.exe", locked=True)             # the screen locked (Windows and the agent both say so)
    sim.sessions.sessions[0].locked = True
    sim.run(10 * 60)
    assert sim.state()["used_minutes"] == pytest.approx(10.0, abs=0.2) and sim.state()["status"] == "locked"
    sim.sessions.sessions[0].locked = False
    sim.show(name="vlc.exe", idle=900.0, media=None, audio_active=True)     # a film: no input, but sound
    sim.run(10 * 60)
    assert sim.state()["presence"] == "passive" and sim.state()["used_minutes"] == pytest.approx(20.0, abs=0.3)
    sim.sessions.sessions[0].state = "disconnected"       # "switch user": the seat is not in use
    sim.run(10 * 60)
    assert sim.state()["used_minutes"] == pytest.approx(20.0, abs=0.3) and sim.state()["status"] == "disconnected"
    events = sim.events()
    assert "presence_away" in events and "presence_back" in events and "time_up" not in events


def test_two_seats_of_one_user_cost_the_time_once_and_both_are_logged_off():
    sim = Sim(SCHOOL_DAY)
    sim.login(sid=2)
    sim.login(sid=3)
    sim.show(sid=2, name="winword.exe")
    sim.show(sid=3, name="chrome.exe", domain="khanacademy.org")
    sim.tick()
    sim.run(30 * 60)
    assert sim.state()["used_minutes"] == pytest.approx(30.0, abs=0.2)      # not 60
    sim.run(31 * 60 + 10)
    assert sorted(sim.sessions.logged_off) == [2, 3]
    assert sim.events().count("time_up") == 1                               # one spell, announced once


def test_sleep_is_not_screen_time():
    sim = Sim(SCHOOL_DAY)
    sim.login()
    sim.show(name="winword.exe")
    sim.tick()
    sim.run(10 * 60)
    sim.jump_to(sim.now + timedelta(hours=3))             # the lid was closed for three hours
    sim.run(60)
    assert sim.state()["used_minutes"] == pytest.approx(11.1, abs=0.2)
    assert sim.state()["tamper"] is False                 # a long hole is sleep, not somebody setting the clock


@pytest.mark.parametrize("seed", range(6))
def test_whatever_a_child_does_the_time_counted_is_the_time_spent(seed):
    """A random afternoon - at the PC, idle, locked, away, switching programs, logging off and
    on - against a plain count of the seconds a seat was in use.  And however it goes: never
    more than the limit, the grace period and a tick."""
    rng = random.Random(seed)
    limit, grace, step = 30, 60, 5.0
    sim = Sim(f"""
        device: {{name: TestPC}}
        telemetry: {{interval_seconds: 0}}
        time_limits:
          users:
            - name: kevin
              daily_limit_minutes: {limit}
              grace_seconds: {grace}
              count_idle: false
              idle_threshold_minutes: 5
              action: logoff
    """)
    expected = 0.0
    logged_in = False
    mode = "active"
    for _ in range(600):                                  # fifty minutes in steps of five seconds
        if rng.random() < 0.03:
            mode = rng.choice(["active", "active", "active", "idle", "locked", "out", "disconnected"])
        out_of_time = bool(sim.api.users) and sim.state().get("out_of_time")
        if mode == "out" or out_of_time and not logged_in:
            sim.sessions.sessions = []
            logged_in = False
        else:
            if not logged_in and not out_of_time:
                sim.login()
                logged_in = True
            if logged_in and sim.sessions.sessions:
                session = sim.sessions.sessions[0]
                session.state = "disconnected" if mode == "disconnected" else "active"
                idle = 900.0 if mode == "idle" else 0.0
                session.idle_seconds = idle
                sim.show(name=rng.choice(["chrome.exe", "winword.exe", "game.exe"]), idle=idle, locked=mode == "locked")
        counted_before = sim.orch.store.usage("kevin", sim.now.date()).active
        had_session = bool(sim.sessions.sessions)
        in_use = had_session and mode == "active" and sim.sessions.sessions[0].state == "active"
        sim.run(step, step)
        counted = sim.orch.store.usage("kevin", sim.now.date()).active - counted_before
        if in_use and had_session:
            expected += step
        assert counted in (0.0, step), counted            # a tick counts once, or not at all
        if not sim.sessions.sessions:
            logged_in = False
        json.dumps(sim.api.users)                         # what is pushed is always JSON
        json.dumps(sim.api.pc, default=str)
    used = sim.orch.store.usage("kevin", sim.now.date()).active
    assert used <= limit * 60 + grace + 2 * step, used
    # (the first tick after a login or a wake only sets the reference: at most one step per change is not counted)
    assert expected - 60 * step <= used <= expected + step, (used, expected)
    assert sim.state()["tamper"] is False and sim.api.pc["degraded"] is False


# -- the catalog, the state and the commands agree --------------------------------------------------------------

EVERYTHING = """
device: {name: TestPC, suggested_area: Den}
telemetry: {interval_seconds: 0, top_processes: 3, usb_devices: false, printers: false}
screenshots: {enabled: true, require_pin: false}
windows_update: {enabled: true, allow_install: true}
updates: {enabled: true}
apps:
  notepad: {launch: notepad.exe}
  game: {process: game.exe}
commands:
  backup: {command: "echo backup"}
time_limits:
  parent_pin: "2468"
  pin_required_for: [grant, unblock, disable, focus, focus_off, bedtime, screenshot, parent_present]
  profiles:
    holiday: {daily_limit_minutes: 180}
  users:
    - name: kevin
      display_name: Kevin
      daily_limit_minutes: {weekdays: 60, weekend: 120}
      weekly_limit_minutes: 600
      rollover_max_minutes: 30
      allowed_hours: "07:00-21:00"
      bedtime: "21:00"
      wake_time: "07:00"
      bedtime_parent_extension_minutes: 30
      breaks: {every_minutes: 20}
      rewards:
        - {name: Dishes, minutes: 15, daily_max: 2}
      rules:
        - {name: YouTube, sites: [youtube.com], daily_limit_minutes: 30, weekly_limit_minutes: 120}
        - {name: Roblox, apps: [RobloxPlayerBeta.exe], allowed_hours: "16:00-19:00"}
        - {name: TikTok, sites: [tiktok.com], blocked: true}
      focus:
        allow_apps: [winword.exe]
        allow_sites: [khanacademy.org]
        schedule: {weekdays: "16:00-17:00"}
    - {name: dad, unlimited: true}
"""

WORKPLACE = """
mode: workplace
device: {name: Office-3}
telemetry: {interval_seconds: 0}
workplace:
  work_apps: [excel.exe, code.exe]
  work_sites: [github.com]
  work_hours: {mon-fri: "08:00-17:00"}
  exclude_users: [admin]
"""


def full_sim(text: str, tmp_path, start=START) -> Sim:
    cfg = Config.from_dict(yaml.safe_load(text))

    def no_network(url):
        raise AssertionError("a test asked GitHub for a release")

    sim = Sim(text, start=start, telemetry=Telemetry(cfg.telemetry),
              winupdate=FakeWindowsUpdate(cfg.windows_update) if cfg.windows_update.enabled else None,
              updater=SelfUpdate(cfg.updates, str(tmp_path / "update"), can_install=False, fetch=no_network))
    sim.login("kevin", 2)
    sim.login("dad", 3)
    sim.show(sid=2, name="chrome.exe", domain="youtube.com", title="Video")
    sim.show(sid=3, name="excel.exe")
    sim.tick()
    sim.run(10)                                           # (rates need a second reading)
    return sim


# Figures psutil may not have on every system the tests run on (a container without disk
# counters, a CPU without a frequency): they have to be there on Windows, where PC Mole runs.
HARDWARE_KEYS = {"cpu_percent", "cpu_freq_mhz", "memory_percent", "memory_used_gb", "swap_percent", "disk_read_mbps",
                 "disk_write_mbps", "net_rx_mbps", "net_tx_mbps", "last_boot", "uptime_hours", "process_count"}


def resolve(payload, path: str):
    """The value at ``path`` and whether every step of the path exists."""
    cur = payload
    for part in str(path).split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None, False
        cur = cur[part]
    return cur, True


@pytest.mark.parametrize("text", [EVERYTHING, WORKPLACE], ids=["parental", "workplace"])
def test_every_entity_reads_something_the_state_really_has(text, tmp_path):
    """An entity whose ``value`` names a key the service never publishes is an entity that is
    "unknown" for ever in Home Assistant - a renamed key on one side only shows here."""
    sim = full_sim(text, tmp_path, start=datetime(2026, 9, 28, 10, 0, 0))
    orch = sim.orch
    catalog = orch.api_entities()
    pc, users = orch.api_status(), orch.api_users()
    assert catalog["hash"] == pc["catalog_hash"]
    missing = []
    for entry in catalog["entities"]:
        payload = users[entry["user"]] if entry.get("source") == "user" else pc
        fields = ["value", "attributes"]
        if entry["platform"] == "update":
            fields += ["latest", "in_progress", "release_url", "summary", "release_notes", "percentage"]
        for field in fields:
            path = entry.get(field)
            if path:
                _value, found = resolve(payload, path)
                if not found and not (sys.platform != "win32" and path in HARDWARE_KEYS):
                    missing.append((entry["key"], field, path))
    assert missing == []
    # ... and what a sensor says it can be is what it is
    for entry in catalog["entities"]:
        if entry.get("options") and entry["platform"] == "sensor":
            payload = users[entry["user"]] if entry.get("source") == "user" else pc
            value, _found = resolve(payload, entry["value"])
            assert value is None or value in entry["options"], (entry["key"], value)
        if entry["platform"] == "number":
            payload = users[entry["user"]] if entry.get("source") == "user" else pc
            value, _found = resolve(payload, entry["value"])
            assert value is None or (isinstance(value, (int, float)) and math.isfinite(value)), (entry["key"], value)
    keys = [entry["key"] for entry in catalog["entities"]]
    unique = [entry["unique_id"] for entry in catalog["entities"]]
    assert len(set(keys)) == len(keys) and len(set(unique)) == len(unique)
    assert all(re.fullmatch(r"[a-z0-9_]+", key) for key in keys), [k for k in keys if not re.fullmatch(r"[a-z0-9_]+", k)]
    json.dumps(catalog)
    json.dumps(pc)
    json.dumps(users)


VALUES = {"switch": ["ON", "OFF"], "button": ["PRESS"], "text": ["hello"]}


def command_values(entry: dict) -> list:
    key = entry["key"]
    if key == "parent_pin":
        return ["2468"]
    if key.endswith("_block_item") or key.endswith("_unblock_item"):
        return ["example.com"]
    if key == "workplace_hours":
        return ["mon-fri 08:00-17:00"]
    if key in ("workplace_add_work", "workplace_remove_work"):
        return ["notepad.exe"]
    if entry["platform"] == "number":
        return [entry.get("min", 0), entry.get("max", 100)]
    if entry["platform"] == "select":
        return list(entry["options"])
    if entry["platform"] == "time":   # (the start and the end of the sign-in hours: never the same time)
        return ["07:00:00", "08:30:00"] if key.endswith("_sign_in_from") else ["20:00:00", "21:15:00"]
    return VALUES[entry["platform"]]


@pytest.mark.parametrize("text", [EVERYTHING, WORKPLACE], ids=["parental", "workplace"])
def test_every_command_an_entity_sends_is_one_the_service_knows(text, tmp_path, shell):
    """Each switch, number, button, text and select of the catalog is operated the way the
    integration does it (``set``).  The service may refuse - a PIN, a mode, nobody logged in -
    but it must know what was asked: "unknown command" is an entity that can never work."""
    sim = full_sim(text, tmp_path)
    orch = sim.orch
    entries = [e for e in orch.api_entities()["entities"] if e.get("command")]
    assert len(entries) > (20 if "workplace" in text else 50)
    refused = {}
    for entry in entries:
        for value in command_values(entry):
            result = orch.api_command({"action": "set", "entity": entry["command"], "value": value, "pin": "2468"})
            assert isinstance(result, dict) and isinstance(result.get("ok"), bool), (entry["key"], result)
            error = str(result.get("error") or "")
            assert "unknown" not in error.lower(), (entry["key"], value, error)
            assert "invalid value" not in error, (entry["key"], value, error)
            assert "Error" not in error, (entry["key"], value, error)          # an exception's name: a bug
            if not result["ok"]:
                refused[entry["key"]] = error
        sim.run(5)                                        # and the service goes on ticking with whatever was set
    json.dumps(orch.api_users())
    # what must not reach the PC reached the stand-ins
    done = {name for name, _delay in sim.power.calls}
    assert done == {"shutdown", "reboot", "sleep", "hibernate", "cancel"}
    if "workplace" not in text:
        assert sim.orch.winupdate.calls == ["check", "install"]
        assert shell == ["echo backup"]                   # the configured command, run by the service
        assert [m["command"] for _sid, m in sim.agents.messages("run")] == ["notepad.exe", "notepad.exe"]   # both seats
        # refusals that are right: nothing to answer, nothing to capture from, no file to change
        assert set(refused) <= {"user_kevin_approve_time_request", "user_kevin_deny_time_request", "pcmole_mode",
                                "pcmole_update_install", "user_kevin_screenshot", "user_kevin_unblock_item",
                                "user_kevin_display", "user_dad_display", "user_kevin_profile"}, refused
    else:
        assert set(refused) <= {"pcmole_mode", "pcmole_update_install", "workplace_remove_work", "user_dad_display",
                                "user_kevin_display"}, refused


def test_what_the_parental_entities_set_is_what_the_state_then_says(tmp_path):
    sim = full_sim(EVERYTHING, tmp_path)
    orch = sim.orch

    def set_(key, value):
        result = orch.api_command({"action": "set", "entity": key, "value": value, "pin": "2468"})
        assert result["ok"], (key, result)
        sim.run(5)
        return sim.state()

    assert set_("user_kevin_limit_today", 90)["limit_today"] == 90
    assert set_("user_kevin_weekday_limit", 45)["weekday_limit"] == 45
    assert set_("user_kevin_weekend_limit", 150)["weekend_limit"] == 150
    assert set_("user_kevin_weekly_limit", 480)["weekly_limit"] == 480
    assert set_("user_kevin_weekly_limit", 0)["weekly_limit_minutes"] is None          # 0: no weekly limit
    assert set_("user_kevin_bonus_today", 20)["bonus_local_minutes"] == 20.0
    assert set_("user_kevin_add_minutes", 10)["bonus_minutes"] == 30
    assert set_("user_kevin_add_15", "PRESS")["bonus_minutes"] == 45
    assert set_("user_kevin_reward_dishes", "PRESS")["earned_minutes"] == 15
    assert set_("user_kevin_blocked", "ON")["blocked"] is True
    assert set_("user_kevin_blocked", "OFF")["blocked"] is False
    assert set_("user_kevin_limit_enabled", "OFF")["limit_enabled"] is False
    assert set_("user_kevin_limit_enabled", "ON")["limit_enabled"] is True
    assert set_("user_kevin_bedtime_extension", 45)["bedtime_extension_minutes"] == 45
    assert set_("user_kevin_extend_bedtime_30", "PRESS")["bedtime_extension_minutes"] == 75
    assert set_("user_kevin_bedtime_extension", 0)["bedtime"] == "21:00"
    assert set_("user_kevin_focus_minutes", 25)["focus_minutes"] == 25
    focus = set_("user_kevin_focus_mode", "ON")
    assert focus["focus_active"] is True and focus["focus_details"]["source"] == "manual" and focus["focus_remaining_minutes"] == 25
    assert set_("user_kevin_focus_mode", "OFF")["focus_active"] is False
    assert set_("user_kevin_breaks_enabled", "OFF")["breaks_enabled"] is False
    assert set_("user_kevin_rule_youtube_enabled", "OFF")["rules"]["youtube"]["enabled"] is False
    assert set_("user_kevin_rule_youtube_enabled", "ON")["rules"]["youtube"]["state"] == "ok"
    assert set_("user_kevin_rule_youtube_limit_today", 5)["rules"]["youtube"]["limit_minutes"] == 5
    assert set_("user_kevin_rule_youtube_weekly_limit", 60)["rules"]["youtube"]["weekly_limit"] == 60
    assert set_("user_kevin_block_item", "https://www.Reddit.com/r/all")["blocked_details"]["sites"] == ["reddit.com"]
    assert set_("user_kevin_block_item", "Fortnite")["blocked_details"]["apps"] == ["fortnite.exe"]
    assert set_("user_kevin_unblock_item", "reddit.com")["blocked_count"] == 1
    assert set_("user_kevin_profile", "holiday")["profile"] == "holiday"
    assert sim.state()["limit_details"]["schedule"]["sat"] == 180
    assert set_("user_kevin_profile", "normal")["profiles"] == ["normal", "holiday"]
    assert set_("parent_present", "ON")["bedtime_details"]["auto_extension_minutes"] == 30
    orch.api_command({"action": "set", "entity": "time_limits_enabled", "value": "OFF", "pin": "2468"})
    sim.run(5)
    assert sim.api.pc["time_limits_enabled"] is False and sim.state()["time_limits_enabled"] is False
    # the event log has the story, for the parent who asks what happened
    kinds = {e["kind"] for e in orch.api_events(200)}
    assert {"limit_today", "weekly_limit", "bonus_set", "bonus", "earned", "manual_block", "limit_enabled",
            "bedtime_extension", "focus_start", "focus_stop", "breaks_enabled", "rule_enabled", "rule_limit_today",
            "rule_weekly_limit", "block_item", "unblock_item", "profile", "parent_present", "global_enabled"} <= kinds


def test_a_pin_guards_what_gives_more_and_nothing_that_takes_away(tmp_path):
    sim = full_sim(EVERYTHING, tmp_path)
    orch = sim.orch

    def try_(key, value):
        return orch.api_command({"action": "set", "entity": key, "value": value})

    for key, value in [("user_kevin_add_15", "PRESS"), ("user_kevin_limit_today", 600), ("user_kevin_weekly_limit", 0),
                       ("user_kevin_bonus_today", 30), ("user_kevin_reward_dishes", "PRESS"),
                       ("user_kevin_limit_enabled", "OFF"), ("user_kevin_bedtime_extension", 30),
                       ("user_kevin_extend_bedtime_30", "PRESS"), ("user_kevin_focus_mode", "ON"),
                       ("user_kevin_rule_tiktok_enabled", "OFF"), ("user_kevin_rule_youtube_limit_today", 600),
                       ("user_kevin_rule_youtube_weekly_limit", 0), ("time_limits_enabled", "OFF"),
                       ("parent_present", "ON"), ("user_kevin_profile", "holiday"), ("user_kevin_screenshot", "PRESS")]:
        result = try_(key, value)
        if key == "user_kevin_screenshot":                # (require_pin is off for screenshots in this configuration)
            continue
        assert result == {"ok": False, "error": "parent pin required"}, (key, result)
    sim.run(5)
    refused = sim.state()["limit_details"]["last_refusal"]
    assert refused["reason"] == "parent pin required" and refused["user"] == "kevin"
    # tightening is free
    for key, value in [("user_kevin_limit_today", 10), ("user_kevin_blocked", "ON"), ("user_kevin_bonus_today", -10),
                       ("user_kevin_rule_youtube_limit_today", 1), ("user_kevin_block_item", "example.com"),
                       ("user_kevin_breaks_enabled", "ON"), ("user_kevin_lock", "PRESS"), ("lock_all", "PRESS")]:
        assert try_(key, value)["ok"] is True, key
    # ... and its undoing is not
    assert try_("user_kevin_blocked", "OFF") == {"ok": False, "error": "parent pin required"}
    assert try_("user_kevin_unblock_item", "example.com") == {"ok": False, "error": "parent pin required"}
    # the PIN entity opens a window for everything; a wrong one is counted
    assert try_("parent_pin", "0000") == {"ok": False, "error": "wrong pin"}
    assert try_("parent_pin", "2468") == {"ok": True}
    assert try_("user_kevin_blocked", "OFF")["ok"] is True and try_("user_kevin_add_15", "PRESS")["ok"] is True
    sim.run(5)
    assert sim.api.pc["parent_unlocked"] is True
    assert [m["event"] for m in sim.api.messages if not m.get("user")].count("pin_wrong") == 1


# -- workplace mode: a working day ---------------------------------------------------------------------------------

def test_a_working_day_is_split_into_work_and_the_rest(tmp_path):
    start = datetime(2026, 9, 28, 7, 50, 0)               # ten minutes before the work hours begin
    sim = Sim(WORKPLACE, start=start)
    sim.login("anna", 2)
    sim.login("admin", 3)
    sim.show(sid=2, name="excel.exe", title="Salaries 2026.xlsx")
    sim.show(sid=3, name="chrome.exe", domain="news.example.com", title="Secret")
    sim.tick()
    sim.run(10 * 60 - 5)                                  # until 07:59:55: nothing is recorded
    assert "admin" not in sim.api.users                   # excluded: not even listed
    anna = sim.state("anna")
    assert anna["work_minutes"] == 0.0 and anna["work_details"]["recording"] is False
    sim.run(30 * 60)                                      # half an hour of Excel
    sim.show(sid=2, name="chrome.exe", domain="github.com", url="https://github.com/acme/repo/pull/7", title="PR 7")
    sim.run(15 * 60)                                      # a quarter of GitHub: work, by the website
    sim.show(sid=2, name="chrome.exe", domain="youtube.com", url="https://youtube.com/watch?v=x", title="Cats")
    sim.run(10 * 60)                                      # ten minutes that are not
    sim.show(sid=2, name="excel.exe", idle=1300.0)
    sim.sessions.sessions[0].idle_seconds = 1300.0
    sim.run(20 * 60)                                      # coffee
    sim.show(sid=2, name="excel.exe", locked=True)
    sim.sessions.sessions[0].idle_seconds = 0.0
    sim.sessions.sessions[0].locked = True
    sim.run(5 * 60)                                       # the screen locked
    sim.sessions.sessions[0].locked = False
    anna = sim.state("anna")
    assert anna["work_minutes"] == pytest.approx(45.0, abs=0.3) and anna["other_minutes"] == pytest.approx(10.0, abs=0.3)
    details = anna["work_details"]
    assert details["away_minutes"] == pytest.approx(20.0, abs=0.3) and details["locked_minutes"] == pytest.approx(5.0, abs=0.3)
    assert details["recording"] is True and details["in_work_hours"] is True
    assert anna["other_details"]["sites"] == {"youtube.com": pytest.approx(10.0, abs=0.3)}
    # nothing of what was on the screen left the seat: no title, no address, anywhere in the state
    dumped = json.dumps(sim.api.users) + json.dumps(sim.api.pc, default=str)
    for secret in ("Salaries", "PR 7", "Cats", "pull/7", "watch?v", "Secret", "news.example.com"):
        assert secret not in dumped, secret
    assert "title" not in anna["activity_details"] and "url" not in anna["activity_details"]
    # nobody is limited, and the commands that would are refused
    assert sim.command(action="add_minutes", user="anna", minutes=15)["ok"] is False
    assert sim.command(action="block", user="anna") == {"ok": False, "error": "block is parental control; this PC is in workplace mode"}
    assert sim.command(action="screenshot", user="anna")["ok"] is False
    assert sim.blocker.state == {} and sim.sessions.logged_off == []
    # her own page shows exactly these figures
    me = sim.orch.my_data("anna", sim.now)
    assert me["today"]["work_minutes"] == anna["work_minutes"] and me["today"]["other_minutes"] == anna["other_minutes"]
    assert [a["verdict"] for a in me["apps"]] == ["work", "browser"]
    assert {s["name"]: s["verdict"] for s in me["sites"]} == {"github.com": "work", "youtube.com": "other"}
    # after five the recording stops by itself
    sim.jump_to(datetime(2026, 9, 28, 17, 0, 5))
    sim.show(sid=2, name="excel.exe")
    before = sim.state("anna")["work_minutes"]
    sim.run(20 * 60)
    assert sim.state("anna")["work_minutes"] == before and sim.state("anna")["work_details"]["recording"] is False


# -- R4-13: the urgency of a notification from Home Assistant -------------------------------------------------------

@pytest.mark.parametrize("given, taken", [("info", "info"), ("warning", "warning"), ("critical", "critical"),
                                          ("error", "critical"), ("ERROR", "critical"), (" Warning ", "warning"),
                                          ("urgent", "info"), ("", "info"), (None, "info"), (5, "info"), (["error"], "info")])
def test_r4_13_notify_levels(given, taken):
    assert notify_level(given) == taken


def test_r4_13_an_error_from_home_assistant_is_as_urgent_as_it_says():
    """``pcmole.notify`` offers info / warning / error.  "error" was no level the PC knew: it was
    shown with the info icon, got no message box while a full-screen game kept toasts off the
    screen, and was dropped when the agent did not answer - the most urgent one, the least reliable."""
    sim = Sim(SCHOOL_DAY)
    sim.login()
    sim.tick()
    assert sim.command(action="notify", user="kevin", title="Dinner", message="Now!", level="error") == {"ok": True}
    sent = sim.agents.messages("notify")[-1][1]
    assert (sent["title"], sent["message"], sent["level"]) == ("Dinner", "Now!", "critical")
    # the agent of that seat hangs: the service shows it itself, as it does with its own warnings
    sim.run(10)
    assert (2, "Dinner", "Now!") in sim.sessions.messages
    # an "info" nobody acknowledged is not worth a message box
    sim.command(action="notify", user="kevin", title="FYI", message="x", level="info")
    sim.run(10)
    assert (2, "FYI", "x") not in sim.sessions.messages
    # what the agent does with the level it now gets (pure helpers)
    from pcmole.agent.main import message_box_style, notify_plan

    assert notify_plan("critical", True, True) == (True, True)       # toasts suppressed: a message box as well
    assert notify_plan("error", True, True) == (True, False)         # ... which "error" never got
    assert message_box_style("critical") != message_box_style("error")


# -- what the integration and the documentation send ------------------------------------------------------------------

def integration_actions() -> set[str]:
    """The JSON actions ``custom_components/pcmole/services.py`` builds (read from its text:
    Home Assistant itself is not installed here)."""
    with open(os.path.join(ROOT, "custom_components", "pcmole", "services.py"), encoding="utf-8") as fh:
        text = fh.read()
    actions = set(re.findall(r'_cmd\("([a-z_]+)"', text)) | set(re.findall(r'"action":\s*"([a-z_]+)"', text))
    power = re.search(r'vol\.Required\("action"\): vol\.In\(\[([^\]]+)\]\)', text)
    actions |= set(re.findall(r'"([a-z_]+)"', power.group(1)))
    return actions


def documented_actions() -> set[str]:
    found = set()
    for name in ("API.md", "HOMEASSISTANT.md"):
        with open(os.path.join(ROOT, "docs", name), encoding="utf-8") as fh:
            found |= set(re.findall(r'"action":\s*"([a-z_]+)"', fh.read()))
    return found


def test_every_action_the_integration_or_the_documentation_names_is_known_to_the_service(tmp_path, shell):
    actions = integration_actions() | documented_actions()
    assert {"add_minutes", "set_limit", "rule_set", "wol", "pin", "reload", "set_workplace", "shutdown", "volume",
            "time_request_answer", "peer_usage", "usage_report"} <= actions and len(actions) >= 40
    sim = full_sim(EVERYTHING, tmp_path)
    for action in sorted(actions):
        result = sim.orch.api_command({"action": action, "user": "kevin", "pin": "2468", "minutes": 5, "name": "notepad",
                                       "rule": "YouTube", "item": "example.com", "mac": "00:11:22:33:44:55",
                                       "port": 9, "broadcast": "127.0.0.1", "level": 30, "profile": "holiday",
                                       "scope": "today", "enabled": True, "present": True, "approve": False,
                                       "peers": {}, "message": "hi", "mode": "parental", "on": False,
                                       "entity": "user_kevin_lock", "value": "PRESS", "hours": 2})
        error = str(result.get("error") or "")
        assert "unknown action" not in error, (action, error)
        assert not error.startswith(("KeyError", "AttributeError", "TypeError")), (action, error)
        sim.run(5)
    assert sim.orch.api_command({"action": "no_such_action"}) == {"ok": False, "error": "unknown action 'no_such_action'"}


def test_every_action_that_runs_code_as_system_needs_the_admin_level():
    """Whoever holds the everyday token (Home Assistant, the setup page) must not be able to make
    the service run a program: the API asks for the admin level for exactly these."""
    from pcmole.api import is_admin_command

    admin = [{"action": "run", "name": "backup"}, {"action": "reload"}, {"action": "pcmole_update_install"},
             {"action": "set_workplace", "add": "x.exe"}, {"action": "set_mode", "mode": "workplace"},
             {"action": "launch", "command": "cmd /c calc"}, {"action": "usersim_relay"},
             {"action": "usersim_relay", "on": True}, {"action": "set", "entity": "cmd_backup", "value": "PRESS"},
             {"action": "set", "entity": "reload_config"}, {"action": "set", "entity": "pcmole_update_install"},
             {"action": "set", "entity": "pcmole_mode", "value": "workplace"},
             {"action": "set", "entity": "usersim_relay", "value": "ON"},
             {"action": "set", "entity": "workplace_hours", "value": "always"},
             {"action": "SET", "entity": "cmd_backup"}, {"action": "Run"}]
    for command in admin:
        assert is_admin_command(command), command
    everyday = [{"action": "add_minutes", "user": "kevin"}, {"action": "launch", "name": "notepad"},
                {"action": "launch", "name": "notepad", "command": ""}, {"action": "launch", "command": None},
                {"action": "usersim_relay", "on": False}, {"action": "set", "entity": "usersim_relay", "value": "OFF"},
                {"action": "set", "entity": "user_kevin_blocked", "value": "ON"}, {"action": "set", "entity": "launch_notepad"},
                {"action": "shutdown"}, {"action": "close_app", "process": "game.exe"}, {}]
    for command in everyday:
        assert not is_admin_command(command), command
    # and the service agrees about what each of them is: nothing "everyday" starts a program of its own choosing
    sim = Sim(EVERYTHING.replace("windows_update: {enabled: true, allow_install: true}", ""))
    sim.login()
    sim.tick()
    for command in everyday:
        sim.orch.api_command(dict(command))
    ran = [m["command"] for _sid, m in sim.agents.messages("run")]
    assert set(ran) <= {"notepad.exe"}, ran               # only the configured launcher, never a free command line
