"""The issues the fourth review recorded without changing them (D-01 ... D-17 in
docs/REVIEW-2026-12-ISSUES.md), one group of tests per issue.  D-06 is closed by
``agent.required`` (tests/test_review5_agent_required.py)."""
import logging
import math
import os
import sys
import threading
import time
import types
from datetime import date, datetime, timedelta

import pytest
import yaml

from pcmole import hardening
from pcmole.activity import ActivityClassifier
from pcmole.config import ActivityConfig, Config, ConfigError
from pcmole.core import CLOSE_ESCALATE_SECONDS, MIN_TICK_PAUSE, Orchestrator
from pcmole.entities import PC_TRIGGERS, USER_TRIGGERS
from pcmole.logsetup import setup_logging
from pcmole.models import AgentReport, ForegroundInfo, SessionInfo
from pcmole.store import Store

from tests.test_orchestrator import FakeApi
from tests.test_review4_usecases import Sim, no_hidden_step_failures, shell  # noqa: F401 - the fixtures apply here too

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

FOCUS = """
device: {name: TestPC}
telemetry: {interval_seconds: 0}
activity:
  site_categories: {youtube.com: video}
time_limits:
  users:
    - name: kevin
      daily_limit_minutes: 600
      focus: {allow_sites: [khanacademy.org]}
      rules:
        - {name: Video, categories: [video], blocked: true}
        - {name: Surfing, categories: [browsing], allowed_hours: "06:00-07:00"}
"""
FOCUS_ONLY = FOCUS.replace('        - {name: Surfing, categories: [browsing], allowed_hours: "06:00-07:00"}\n', "")
KHAN = dict(domain="khanacademy.org", url="https://www.khanacademy.org/math", host="www.khanacademy.org",
            title="Khan Academy")


def closes(sim):
    return [m for _sid, m in sim.agents.messages("close")]


def focus_sim(text=FOCUS):
    sim = Sim(text)
    sim.login()
    sim.show(**KHAN)
    sim.tick()
    assert sim.command(action="focus", user="kevin", minutes=60)["ok"]
    sim.run(10)
    return sim


# -- D-01: a new tab in focus mode costs the tab, not the browser ---------------------------------------------

def test_d01_an_allowed_page_is_left_alone_in_focus_mode():
    sim = focus_sim(FOCUS_ONLY)
    assert sim.state()["focus_active"] is True
    assert closes(sim) == []


def test_d01_a_new_tab_in_focus_mode_is_closed_as_a_tab():
    sim = focus_sim(FOCUS_ONLY)
    sim.show(name="chrome.exe", title="New Tab")       # no website: a new tab, the browser's settings
    sim.run(5)
    asked = closes(sim)
    assert asked and all(m["tab"] is True for m in asked), asked
    assert asked[0]["name"] == "chrome.exe"


def test_d01_the_escalation_to_the_program_is_still_there():
    sim = focus_sim(FOCUS_ONLY)
    sim.show(name="chrome.exe", title="New Tab")
    sim.run(CLOSE_ESCALATE_SECONDS + 15)
    asked = closes(sim)
    assert asked[0]["tab"] is True and asked[-1]["tab"] is False     # a tab that will not go: the browser


def test_d01_a_rule_on_a_site_category_closes_the_tab_of_a_window_without_a_site():
    sim = Sim(FOCUS)
    sim.login()
    sim.show(name="chrome.exe", title="New Tab")       # "browsing", outside the hours of the Surfing rule
    sim.run(10)
    asked = closes(sim)
    assert asked and all(m["tab"] is True for m in asked), asked


def test_d01_a_program_that_is_no_browser_is_still_closed_as_a_program():
    sim = focus_sim(FOCUS)
    sim.show(name="game.exe", title="A game")
    sim.run(5)
    assert closes(sim)[-1]["tab"] is False


def _last_closed(sim):
    return sim.state()["activity_details"]["closed"][-1]


def test_focus_mode_tells_of_a_page_not_of_an_app_when_it_closes_a_tab():
    """Seen on the laptop with 0.9.1: a page closed before its address was read was recorded as
    "chrome.exe: Focus mode is on - this app is not allowed right now." - a page is no app."""
    sim = focus_sim(FOCUS_ONLY)
    sim.show(name="chrome.exe", title="New Tab")       # the address not read (yet): no domain
    sim.run(5)
    closed = _last_closed(sim)
    assert closed["tab"] is True and closed["source"] == "focus"
    assert closed["what"] == "chrome.exe"              # no title: nothing a page calls itself is recorded
    assert closed["reason"] == "Focus mode is on - this page is not allowed right now. It is being closed."
    told = [m["message"] for _s, m in sim.agents.messages("notify")]
    assert "Focus mode is on - this page is not allowed right now. It is being closed." in told


def test_focus_mode_names_the_site_of_a_page_it_closes():
    sim = focus_sim(FOCUS_ONLY)
    sim.show(name="chrome.exe", domain="example.org", url="https://example.org/", host="example.org", title="Example")
    sim.run(5)
    closed = _last_closed(sim)
    assert closed["what"] == "example.org" and closed["tab"] is True
    assert closed["reason"].startswith("Focus mode is on - this page is not allowed right now.")


def test_focus_mode_still_tells_of_an_app_when_it_closes_a_program():
    sim = focus_sim(FOCUS_ONLY)
    sim.show(name="game.exe", title="A game")
    sim.run(5)
    closed = _last_closed(sim)
    assert closed["what"] == "game.exe" and closed["tab"] is False
    assert closed["reason"] == "Focus mode is on - this app is not allowed right now. It is being closed."


def test_a_focus_message_of_ones_own_is_said_of_a_page_too():
    sim = focus_sim(FOCUS_ONLY.replace("focus: {allow_sites: [khanacademy.org]}",
                                       'focus: {allow_sites: [khanacademy.org], message: "Homework first!"}'))
    sim.show(name="chrome.exe", title="New Tab")
    sim.run(5)
    assert _last_closed(sim)["reason"] == "Homework first! It is being closed."


def test_the_page_wording_in_the_language_in_force():
    sim = focus_sim("language: de\n" + FOCUS_ONLY)
    sim.show(name="chrome.exe", title="Neuer Tab")
    sim.run(5)
    assert _last_closed(sim)["reason"].startswith("Der Fokusmodus ist an - diese Seite ist gerade nicht erlaubt.")


def test_d01_the_classifier_marks_browser_windows():
    classifier = ActivityClassifier(ActivityConfig())
    new_tab = AgentReport(session_id=1, ts=0, foreground=ForegroundInfo(pid=1, name="chrome.exe", title="New Tab"))
    editor = AgentReport(session_id=1, ts=0, foreground=ForegroundInfo(pid=2, name="notepad.exe"))
    assert classifier.classify(new_tab).browser is True and classifier.classify(new_tab).domain is None
    assert classifier.classify(editor).browser is False


# -- D-02: a config.yaml that stops loading is reported ----------------------------------------------------------

GOOD = """
device: {name: TestPC}
telemetry: {interval_seconds: 0}
api: {enabled: true, push_interval_seconds: 0}
time_limits:
  users: [{name: kevin, daily_limit_minutes: 60}]
"""
NOW = datetime(2026, 12, 14, 15, 0)


def file_orchestrator(tmp_path, text=GOOD):
    path = tmp_path / "config.yaml"
    path.write_text(text, encoding="utf-8")
    cfg = Config.load(str(path))
    api = FakeApi()
    orch = Orchestrator(cfg, store=Store(":memory:"), api=api, clock=lambda: NOW)
    orch.tick()
    return orch, api, path


def test_d02_a_reload_that_fails_is_shown_in_home_assistant(tmp_path):
    orch, api, path = file_orchestrator(tmp_path)
    assert api.pc["degraded"] is False and api.pc["config_problem"] is None
    path.write_text("time_limits:\n  users: [{name: kevin, daily_limit_minuts: [oops\n", encoding="utf-8")
    result = orch.reload_config()
    assert result["ok"] is False
    assert orch.config_problem and "could not be loaded" in orch.config_problem
    assert "stays in force" in orch.config_problem
    orch.tick()
    assert ("pc", "config_invalid") in api.events
    assert api.pc["degraded"] is True and "config.yaml" in api.pc["config_problem"]
    assert orch.cfg.user_policy("kevin").daily_limits[0] == 60       # the settings from before are in force


def test_d02_the_same_problem_is_announced_once_and_a_good_file_clears_it(tmp_path):
    orch, api, path = file_orchestrator(tmp_path)
    path.write_text("time_limits: [", encoding="utf-8")
    orch.reload_config()
    orch.tick()
    orch.reload_config()
    orch.tick()
    orch.tick()
    assert api.events.count(("pc", "config_invalid")) == 1
    path.write_text(GOOD.replace("60", "90"), encoding="utf-8")
    assert orch.reload_config()["ok"] is True
    orch.tick()
    orch.tick()
    assert orch.config_problem is None
    assert api.pc["degraded"] is False and api.pc["config_problem"] is None
    assert orch.cfg.user_policy("kevin").daily_limits[0] == 90


def test_d02_another_mistake_is_announced_again(tmp_path):
    orch, api, path = file_orchestrator(tmp_path)
    path.write_text("time_limits: [", encoding="utf-8")
    orch.reload_config()
    orch.tick()
    path.write_text("mode: neither", encoding="utf-8")
    orch.reload_config()
    orch.tick()
    assert api.events.count(("pc", "config_invalid")) == 2
    assert "neither" in api.pc["config_problem"]


def test_d02_the_file_changing_on_disk_goes_the_same_way(tmp_path):
    orch, api, path = file_orchestrator(tmp_path)
    path.write_text("time_limits: [", encoding="utf-8")
    old = time.time() - 60
    os.utime(path, (old, old))
    orch._config_checked = float("-inf")
    orch.tick()
    assert orch.config_problem
    orch.tick()
    assert ("pc", "config_invalid") in api.events


def test_d02_a_configuration_refused_through_the_api_is_no_problem_of_the_file(tmp_path):
    orch, api, path = file_orchestrator(tmp_path)
    assert orch.api_config_write("mode: neither")["ok"] is False
    assert orch.config_problem is None and path.read_text(encoding="utf-8") == GOOD


# -- D-03: PUT /api/config never changes the file and answers with an error --------------------------------------------

def test_d03_a_configuration_that_cannot_be_applied_leaves_the_file_alone(tmp_path, monkeypatch):
    orch, api, path = file_orchestrator(tmp_path)

    def cannot(_cfg):
        raise RuntimeError("no such zone")

    monkeypatch.setattr(orch, "_prepare_config", cannot)
    result = orch.api_config_write(GOOD.replace("60", "90"))
    assert result == {"ok": False, "error": "RuntimeError: no such zone"}
    assert path.read_text(encoding="utf-8") == GOOD
    assert orch.cfg.user_policy("kevin").daily_limits[0] == 60
    assert [p for p in os.listdir(tmp_path) if p.endswith(".tmp")] == []


def test_d03_a_good_configuration_is_written_and_in_force(tmp_path):
    orch, api, path = file_orchestrator(tmp_path)
    result = orch.api_config_write(GOOD.replace("60", "90"))
    assert result["ok"] is True and result["restart_needed"] == []
    assert "90" in path.read_text(encoding="utf-8")
    assert orch.cfg.user_policy("kevin").daily_limits[0] == 90


# -- D-04: numbers from the API are bounded ----------------------------------------------------------------------------

LIMITED = """
device: {name: TestPC}
telemetry: {interval_seconds: 0}
time_limits:
  users:
    - name: kevin
      daily_limit_minutes: 60
      weekly_limit_minutes: 300
      bedtime: "21:00"
      wake_time: "07:00"
      rules: [{name: Games, apps: [game.exe], daily_limit_minutes: 30, weekly_limit_minutes: 120}]
"""


def limited_sim():
    sim = Sim(LIMITED)
    sim.login()
    sim.show(name="notepad.exe")
    sim.tick()
    return sim


@pytest.mark.parametrize("minutes, stored", [(-1e9, -1440), (1e300, 1440), (10 ** 40, 1440), (30, 30), (-30.5, -30.5)])
def test_d04_bonus_is_at_most_a_day_either_way(minutes, stored):
    sim = limited_sim()
    assert sim.command(action="set_bonus", user="kevin", minutes=minutes)["ok"] is True
    sim.tick()
    assert sim.state()["bonus_local_minutes"] == stored
    assert sim.orch.store.get_setting("kevin", f"bonus:{sim.now.date().isoformat()}") == int(round(stored * 60))


def test_d04_added_minutes_do_not_add_up_past_a_day():
    sim = limited_sim()
    for _ in range(3):
        assert sim.command(action="add_minutes", user="kevin", minutes=1e12)["ok"] is True
    sim.tick()
    assert sim.state()["bonus_local_minutes"] == 1440
    assert sim.command(action="earn", user="kevin", minutes=1e12)["ok"] is True
    assert sim.orch.timekeeper.earned_seconds("kevin", sim.now.date()) == 86400


@pytest.mark.parametrize("scope, key, top", [("today", "limit_today", 1440), ("weekday", "weekday_limit", 1440),
                                             ("weekend", "weekend_limit", 1440), ("weekly", "weekly_limit", 10080)])
def test_d04_limits_are_at_most_a_day_or_a_week(scope, key, top):
    sim = limited_sim()
    assert sim.command(action="set_limit", user="kevin", scope=scope, minutes=1e300)["ok"] is True
    sim.tick()
    assert sim.state()[key] == top
    stored = [v for (u, k), v in sim.orch.store._settings.items() if u == "kevin" and isinstance(v, int)]
    assert stored and all(abs(v) <= 10080 * 60 for v in stored), stored


def test_d04_the_entities_commands_are_bounded_too():
    sim = limited_sim()
    for entity, value in (("user_kevin_bonus_today", "1e300"), ("user_kevin_limit_today", "1e300"),
                          ("user_kevin_weekly_limit", "1e300"), ("user_kevin_bedtime_extension", "1e300"),
                          ("user_kevin_rule_games_limit_today", "1e300"), ("user_kevin_rule_games_weekly_limit", "1e300")):
        assert sim.command(action="set", entity=entity, value=value)["ok"] is True, entity
    sim.tick()
    state = sim.state()
    assert state["bonus_local_minutes"] == 1440 and state["limit_today"] == 1440 and state["weekly_limit"] == 10080
    assert state["bedtime_extension_local_minutes"] == 1440
    for (user, key), value in sim.orch.store._settings.items():
        if user == "kevin" and isinstance(value, (int, float)) and not key.startswith(("focus", "time_request")):
            assert abs(value) <= 10080 * 60, (key, value)


def test_d04_a_bedtime_extension_is_at_most_a_day():
    sim = limited_sim()
    assert sim.command(action="bedtime_extension", user="kevin", minutes=10 ** 12)["ok"] is True
    sim.tick()
    assert sim.state()["bedtime_extension_local_minutes"] == 1440


@pytest.mark.parametrize("value", [float("nan"), float("inf"), "x"])
def test_d04_what_is_no_number_is_still_refused(value):
    sim = limited_sim()
    result = sim.command(action="set_bonus", user="kevin", minutes=value)
    assert result["ok"] is False and "invalid value" in result["error"]


def test_d04_a_rule_limit_is_bounded_where_it_is_stored():
    sim = limited_sim()
    assert sim.command(action="rule_limit", user="kevin", rule="Games", minutes=10 ** 30)["ok"] is True
    assert sim.command(action="rule_limit", user="kevin", rule="Games", scope="weekly", minutes=10 ** 30)["ok"] is True
    sim.tick()
    rule = sim.state()["rules"]["games"]
    assert rule["limit_minutes"] == 1440 and rule["weekly_limit"] == 10080


# -- D-05: a website known only from a window title is not an allowed site -------------------------------------------------

def test_d05_a_title_that_names_an_allowed_site_does_not_make_the_page_allowed():
    sim = focus_sim(FOCUS_ONLY)
    sim.show(name="chrome.exe", domain="khanacademy.org", title="khanacademy.org - definitely homework")
    sim.run(3)
    assert closes(sim) == []                      # for a moment: the address may not have been read yet
    sim.run(10)
    asked = closes(sim)
    assert asked and asked[0]["tab"] is True      # it stayed a guess: closed, as a tab


def test_d05_the_address_arriving_in_time_ends_the_wait():
    sim = focus_sim(FOCUS_ONLY)
    sim.show(name="chrome.exe", domain="khanacademy.org", title="khanacademy.org")
    sim.run(3)
    sim.show(**KHAN)
    sim.run(30)
    assert closes(sim) == []


def test_d05_allow_unknown_sites_keeps_such_pages():
    sim = focus_sim(FOCUS_ONLY.replace("focus: {allow_sites: [khanacademy.org]}",
                                  "focus: {allow_sites: [khanacademy.org], allow_unknown_sites: true}"))
    sim.show(name="chrome.exe", domain="khanacademy.org", title="khanacademy.org")
    sim.run(30)
    assert closes(sim) == []


def test_d05_with_url_method_title_the_title_is_all_there_is():
    text = FOCUS_ONLY.replace("activity:\n", "activity:\n  url_method: title\n")
    sim = focus_sim(text)
    sim.show(name="chrome.exe", domain="khanacademy.org", title="khanacademy.org")
    sim.run(30)
    assert closes(sim) == []                      # the documented limit of that method


def test_d05_what_is_a_guess():
    uia, title = ActivityClassifier(ActivityConfig()), ActivityClassifier(ActivityConfig(url_method="title"))
    fg = ForegroundInfo(pid=1, name="chrome.exe", title="example.org - x")

    def report(**kw):
        return AgentReport(session_id=1, ts=0, foreground=fg, **kw)

    assert uia.classify(report(domain="example.org")).site_guessed is True
    assert uia.classify(report(domain="example.org", url="https://example.org/")).site_guessed is False
    assert uia.classify(report(domain="example.org", host="example.org")).site_guessed is False     # (workplace mode)
    assert uia.classify(report(domain="example.org", site_unknown=True)).site_guessed is False      # already "unknown"
    assert uia.classify(report()).site_guessed is False
    assert title.classify(report(domain="example.org")).site_guessed is False


def test_d05_a_block_rule_still_takes_the_guess():
    """Good enough for a block list, never for an allow list."""
    sim = Sim(FOCUS)
    sim.login()
    sim.show(name="chrome.exe", domain="youtube.com", title="youtube.com")
    sim.run(10)
    assert closes(sim) and closes(sim)[0]["tab"] is True


# -- D-07: a grant that is not enough gives no new grace period ----------------------------------------------------------

def test_d07_a_bonus_that_is_not_enough_does_not_restart_the_minute_of_grace():
    sim = Sim(LIMITED.replace("daily_limit_minutes: 60\n      weekly_limit_minutes: 300", "daily_limit_minutes: 60"),
              start=datetime(2026, 9, 28, 10, 0))
    sim.login()
    sim.show(name="notepad.exe")
    sim.run(60 * 60 + 5)
    assert sim.state()["grace_active"] is True
    sim.orch.store.add_usage("kevin", sim.now.date(), active=1800)     # half an hour over (a lowered limit, say)
    sim.run(30)
    assert sim.command(action="add_minutes", user="kevin", minutes=5)["ok"] is True   # 5 of the 30 missing
    sim.run(35)
    assert sim.sessions.logged_off == [2]          # the minute ran out as it had begun
    assert sim.state()["bonus_minutes"] == 5       # (the grant itself is kept)


def test_d07_a_bonus_that_is_enough_does():
    sim = Sim(LIMITED.replace("daily_limit_minutes: 60\n      weekly_limit_minutes: 300", "daily_limit_minutes: 60"),
              start=datetime(2026, 9, 28, 10, 0))
    sim.login()
    sim.show(name="notepad.exe")
    sim.run(60 * 60 + 30)
    assert sim.command(action="add_minutes", user="kevin", minutes=15)["ok"] is True
    sim.run(120)
    assert sim.sessions.logged_off == [] and sim.state()["out_of_time"] is False


# -- D-08: the store's "today" is the service's ---------------------------------------------------------------------------

def test_d08_the_store_keeps_the_days_near_its_own_today():
    store = Store(":memory:")
    store.today = lambda: date(2031, 5, 20)
    assert store._cached_day("2031-05-10") is True and store._cached_day("2031-05-01") is False
    store.add_usage("kevin", date(2031, 5, 20), active=60)
    assert store.history("kevin", 2)[-1] == {"date": "2031-05-20", "active_minutes": 1.0, "gaming_minutes": 0.0,
                                             "browsing_minutes": 0.0}


def test_d08_the_orchestrator_hands_the_store_its_clock():
    far = datetime(2031, 5, 20, 0, 30)
    cfg = Config.from_dict(yaml.safe_load(GOOD))
    orch = Orchestrator(cfg, store=Store(":memory:"), clock=lambda: far)
    assert orch.store.today() == far.date()
    orch.store.add_usage("kevin", far.date() - timedelta(days=3), active=60)
    orch.store.flush()                              # evicts by the service's date, not the PC's
    assert ("kevin", (far.date() - timedelta(days=3)).isoformat()) in orch.store._usage


def test_d08_a_purge_without_a_date_goes_by_it_too():
    store = Store(":memory:")
    store.today = lambda: date(2031, 5, 20)
    store.add_usage("kevin", date(2031, 5, 19), active=60)
    store.add_usage("kevin", date(2031, 1, 1), active=60)
    store.flush()
    store.purge(30)
    assert store.usage("kevin", date(2031, 5, 19)).active == 60 and store.usage("kevin", date(2031, 1, 1)).active == 0


# -- D-09: no icacls for what is already secured ----------------------------------------------------------------------------

class FakeSecurity(types.ModuleType):
    OWNER_SECURITY_INFORMATION, DACL_SECURITY_INFORMATION, SE_DACL_PROTECTED = 1, 4, 0x1000

    def __init__(self, owner="S-1-5-32-544", protected=False, aces=((0x10, "S-1-5-18"), (0x10, "S-1-5-32-544"))):
        super().__init__("win32security")
        self.owner, self.protected, self.aces = owner, protected, list(aces) if aces is not None else None

    def GetFileSecurity(self, _item, _info):
        return self

    def GetSecurityDescriptorOwner(self):
        return self.owner

    def ConvertSidToStringSid(self, sid):
        return sid

    def GetSecurityDescriptorControl(self):
        return (self.SE_DACL_PROTECTED if self.protected else 0), 1

    def GetSecurityDescriptorDacl(self):
        return None if self.aces is None else self

    def GetAceCount(self):
        return len(self.aces)

    def GetAce(self, i):
        flags, sid = self.aces[i]
        return ((0, flags), 0x1F01FF, sid)


@pytest.mark.parametrize("kwargs, secured", [
    ({}, True),
    ({"owner": "S-1-5-21-1-2-3-1001"}, False),                                   # somebody else's
    ({"protected": True}, False),                                                # permissions of its own
    ({"aces": ((0x10, "S-1-5-18"), (0, "S-1-5-32-544"))}, False),                  # an entry that is not inherited
    ({"aces": ((0x10, "S-1-5-18"), (0x10, "S-1-5-32-545"))}, False),               # inherited elsewhere: Users can read it
    ({"aces": ()}, False),
    ({"aces": None}, False),                                                     # no ACL at all: everybody
])
def test_d09_which_entries_need_nothing(monkeypatch, kwargs, secured):
    monkeypatch.setitem(sys.modules, "win32security", FakeSecurity(**kwargs))
    assert hardening.already_secured("x") is secured


def test_d09_what_cannot_be_read_is_secured_again(monkeypatch):
    broken = FakeSecurity()
    broken.GetFileSecurity = lambda *_a: (_ for _ in ()).throw(OSError("denied"))
    monkeypatch.setitem(sys.modules, "win32security", broken)
    assert hardening.already_secured("x") is False


def test_d09_secure_data_dir_runs_icacls_for_the_folder_only(monkeypatch, tmp_path):
    for name in ("pcmole.db", "config.yaml", "a.log", "b.log"):
        (tmp_path / name).write_text("x")
    calls = []

    class Done:
        returncode, stdout, stderr = 0, "", ""

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(hardening, "_icacls", lambda *args: calls.append(args) or Done())
    monkeypatch.setattr(hardening, "_is_reparse_point", lambda _p: False)
    monkeypatch.setattr(hardening, "_explicit_strangers", lambda _p: [])   # (the real one reads tmp_path's own ACL)
    monkeypatch.setattr(hardening, "is_restricted", lambda _p: True)
    monkeypatch.setattr(hardening, "foreign_owned", lambda _p: [])
    monkeypatch.setattr(hardening, "_trusted_owners", lambda: set())
    monkeypatch.setattr(hardening, "already_secured", lambda _item: True)
    assert hardening.secure_data_dir(str(tmp_path)) is True
    assert len(calls) == 2 and all(args[0] == str(tmp_path) for args in calls)       # the folder itself, nothing else
    # one entry that is not as it was left gets its two calls, the others still none
    odd = str(tmp_path / "a.log")
    calls.clear()
    monkeypatch.setattr(hardening, "already_secured", lambda item: item != odd)
    assert hardening.secure_data_dir(str(tmp_path)) is True
    assert [args[0] for args in calls] == [str(tmp_path), str(tmp_path), odd, odd]


def test_an_account_named_in_the_folders_own_permissions_loses_its_access(monkeypatch, tmp_path):
    """Explorer's "Continue" gives an administrator under UAC access to the data folder by name; /grant:r
    left that entry, and everything inside inherited it (found on a test PC: config.yaml readable)."""
    calls = []

    class Done:
        returncode, stdout, stderr = 0, "", ""

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(hardening, "_icacls", lambda *args: calls.append(args) or Done())
    monkeypatch.setattr(hardening, "_is_reparse_point", lambda _p: False)
    monkeypatch.setattr(hardening, "is_restricted", lambda _p: False)
    monkeypatch.setattr(hardening, "_strangers", lambda _p, _t: [])
    monkeypatch.setattr(hardening, "_trusted_owners", lambda: set())
    monkeypatch.setattr(hardening, "_explicit_strangers", lambda _p: ["S-1-5-21-1-2-3-1001"])
    assert hardening.secure_data_dir(str(tmp_path)) is True
    assert (str(tmp_path), "/remove", "*S-1-5-21-1-2-3-1001", "/L", "/Q") in calls
    assert calls.index((str(tmp_path), "/remove", "*S-1-5-21-1-2-3-1001", "/L", "/Q")) == 2   # after the grant

    class Refused:
        returncode, stdout, stderr = 5, "", "Access is denied."

    monkeypatch.setattr(hardening, "_icacls", lambda *args: Refused() if "/remove" in args else Done())
    assert hardening.secure_data_dir(str(tmp_path)) is False        # still readable by that account: not safe


@pytest.mark.parametrize("aces, strangers", [
    (((0x10, "S-1-5-18"), (0x10, "S-1-5-32-544")), []),
    (((0, "S-1-5-18"), (0, "S-1-5-32-544")), []),                                   # our own grants
    (((0, "S-1-5-18"), (0, "S-1-5-21-1-2-3-1001"), (0, "S-1-5-21-1-2-3-1001")), ["S-1-5-21-1-2-3-1001"]),
    (((0x10, "S-1-5-32-545"),), []),                  # inherited: /inheritance:r has taken it away already
    (None, []),
])
def test_which_accounts_the_folders_own_permissions_name(monkeypatch, aces, strangers):
    monkeypatch.setitem(sys.modules, "win32security", FakeSecurity(aces=aces))
    assert hardening._explicit_strangers("x") == strangers


def test_d09_the_first_time_everything_is_secured(monkeypatch, tmp_path):
    (tmp_path / "pcmole.db").write_text("x")
    calls = []

    class Done:
        returncode, stdout, stderr = 0, "", ""

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(hardening, "_icacls", lambda *args: calls.append(args) or Done())
    monkeypatch.setattr(hardening, "_is_reparse_point", lambda _p: False)
    monkeypatch.setattr(hardening, "is_restricted", lambda _p: False)
    monkeypatch.setattr(hardening, "_explicit_strangers", lambda _p: [])   # (the real one reads tmp_path's own ACL)
    monkeypatch.setattr(hardening, "_owner_sid", lambda _p: "S-1-5-32-544")
    monkeypatch.setattr(hardening, "_trusted_owners", lambda: {"S-1-5-32-544"})
    monkeypatch.setattr(hardening, "already_secured", lambda _item: True)          # not asked the first time
    assert hardening.secure_data_dir(str(tmp_path)) is True
    assert [args[0] for args in calls][2:] == [str(tmp_path / "pcmole.db")] * 2


@pytest.mark.skipif(sys.platform != "win32", reason="real ACLs")
def test_d09_a_file_of_ours_in_a_temp_folder_is_not_taken_for_secured(tmp_path):
    pytest.importorskip("win32security")
    item = tmp_path / "x.txt"
    item.write_text("x")
    assert hardening.already_secured(str(item)) is False       # owned by whoever runs the tests, not Administrators


# -- D-10: the site categories are sorted once --------------------------------------------------------------------------------

def test_d10_the_longest_suffix_still_wins_and_nothing_is_sorted_per_window(monkeypatch):
    cfg = ActivityConfig(site_categories={"example.com": "general", "docs.example.com": "work", "com": "everything"})
    classifier = ActivityClassifier(cfg)
    assert [k for k, _v in classifier._site_suffixes] == ["docs.example.com", "example.com", "com"]
    import builtins

    def no_sorting(*_a, **_k):
        raise AssertionError("sorted per call")

    monkeypatch.setattr(builtins, "sorted", no_sorting)
    assert classifier.site_category("a.docs.example.com") == "work"
    assert classifier.site_category("www.example.com") == "general"
    assert classifier.site_category("other.com") == "everything"
    assert classifier.site_category("example.org") == "browsing"
    assert classifier.site_category("example.com", "https://docs.example.com/x") == "work"


# -- D-11: a pause between two ticks whatever woke the loop -------------------------------------------------------------------

def test_d11_a_wake_during_the_tick_does_not_start_the_next_one_at_once():
    orch = Orchestrator(Config.from_dict(yaml.safe_load(GOOD)), store=Store(":memory:"))
    orch.wake()
    started = time.monotonic()
    orch._pause(0.0, started)
    assert time.monotonic() - started >= MIN_TICK_PAUSE - 0.02
    assert not orch._wake.is_set()


def test_d11_a_stream_of_wakes_cannot_make_the_loop_spin():
    orch = Orchestrator(Config.from_dict(yaml.safe_load(GOOD)), store=Store(":memory:"))
    ticks = []
    orch._tick = lambda: ticks.append(time.monotonic())
    orch._start_components = orch._shutdown_components = lambda: None
    loop = threading.Thread(target=orch.run, daemon=True)
    loop.start()
    end = time.monotonic() + 1.0
    while time.monotonic() < end:
        orch.wake()
        time.sleep(0.001)
    orch.stop()
    loop.join(5)
    assert not loop.is_alive()
    assert 2 <= len(ticks) <= 1.0 / MIN_TICK_PAUSE + 2, len(ticks)     # it was hundreds


def test_d11_stopping_does_not_wait_for_the_pause():
    orch = Orchestrator(Config.from_dict(yaml.safe_load(GOOD)), store=Store(":memory:"))
    orch.stop()
    started = time.monotonic()
    orch._pause(0.0, started)
    assert time.monotonic() - started < 0.1


# -- D-12: the smaller gaps in the validation --------------------------------------------------------------------------------

def load(text):
    return Config.from_dict(yaml.safe_load(text))


def test_d12_a_fraction_in_a_whole_number_setting_is_said(caplog):
    with caplog.at_level(logging.WARNING, logger="pcmole.config"):
        cfg = load("api: {port: 47392.9}")
    assert cfg.api.port == 47392
    assert any("api" in r.getMessage().lower() and "whole number" in r.getMessage() for r in caplog.records)
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="pcmole.config"):
        load("api: {port: 47392.0}\ntelemetry: {interval_seconds: 2.5}")
    assert not [r for r in caplog.records if "whole number" in r.getMessage()]


@pytest.mark.parametrize("text, names", [
    ("power: {wol_port: 99999}", "power.wol_port"),
    ("power: {wol_port: 0}", "power.wol_port"),
    ("telemetry: {devices_interval_seconds: -1}", "telemetry.devices_interval_seconds"),
    ("telemetry: {printers_interval_seconds: -5}", "telemetry.printers_interval_seconds"),
    ("agent: {audio_poll_seconds: -1}", "agent.audio_poll_seconds"),
    ("commands: {x: {command: null}}", "command"),
    ("commands: {x: {command: ''}}", "command"),
    ("commands: {x: {command: [a, b]}}", "command"),
    ("time_limits: {users: [{name: kevin, display_name: [a, b]}]}", "display_name"),
    ("time_limits: {users: [{name: kevin, display_name: {a: b}}]}", "display_name"),
    ("time_limits: {users: [{name: kevin, warn_at_minutes: 'five'}]}", "warn_at_minutes"),
    ("time_limits: {users: [{name: kevin, warn_at_minutes: {a: 1}}]}", "warn_at_minutes"),
    ("time_limits: {users: [{name: kevin, warn_at_minutes: [[5]]}]}", "warn_at_minutes"),
    ("time_limits: {users: [{name: kevin, warn_at_minutes: yes}]}", "warn_at_minutes"),
])
def test_d12_what_is_refused_now(text, names):
    with pytest.raises(ConfigError) as error:
        load(text)
    assert names in str(error.value)


def test_d12_what_is_read_as_it_was_meant():
    cfg = load("""
power: {wol_port: 7}
commands: {x: {command: "echo hi"}}
time_limits:
  users:
    - {name: kevin, display_name: 7, warn_at_minutes: "5,1"}
    - {name: anna, warn_at_minutes: "15; 5 1", rules: [{name: G, apps: [g.exe], blocked: true, warn_at_minutes: "3, 2"}]}
    - {name: tom, warn_at_minutes: no}
    - {name: eve, warn_at_minutes: 10}
""")
    kevin, anna, tom, eve = cfg.time_limits.users
    assert kevin.display_name == "7" and kevin.label == "7" and kevin.warn_at_minutes == [5, 1]
    assert anna.warn_at_minutes == [15, 5, 1] and anna.rules[0].warn_at_minutes == [3, 2]
    assert tom.warn_at_minutes == [] and eve.warn_at_minutes == [10]
    assert cfg.power.wol_port == 7 and cfg.commands[0].command == "echo hi"


def test_d12_a_negative_number_of_sensors_means_no_limit():
    from pcmole.hwsensors import SensorFilter

    readings = list(range(10))
    assert readings[: SensorFilter(load("hardware_sensors: {max_sensors: -1}").hardware_sensors).max_sensors] == readings
    assert readings[: SensorFilter(load("hardware_sensors: {max_sensors: 3}").hardware_sensors).max_sensors] == [0, 1, 2]
    assert readings[: SensorFilter(load("hardware_sensors: {max_sensors: 0}").hardware_sensors).max_sensors] == []


# -- D-13, D-14, D-16: the installer's hint, the triggers, the documentation ----------------------------------------------------

def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as fh:
        return fh.read()


def test_d13_the_installer_says_when_the_network_is_public():
    script = read("packaging", "install.ps1")
    rule = script.index("-Profile Private")
    hint = script.index("Get-NetConnectionProfile")
    assert rule < hint and "Set-NetConnectionProfile" in script[hint:] and "-NetworkCategory Private" in script[hint:]
    assert script.isascii()        # Windows PowerShell reads a script without a byte order mark as ANSI


def test_d14_the_three_events_have_a_trigger():
    assert "pcmole_update_available" in PC_TRIGGERS
    assert {"blocklist_changed", "rules_changed"} <= set(USER_TRIGGERS)
    const = read("custom_components", "pcmole", "const.py")
    strings = read("custom_components", "pcmole", "strings.json")
    for kind in ("pcmole_update_available", "blocklist_changed", "rules_changed"):
        assert f'"{kind}"' in const and f'"{kind}"' in strings


def test_d14_every_event_the_service_announces_has_a_trigger():
    import re

    source = read("pcmole", "core.py") + read("pcmole", "updater.py") + read("pcmole", "devices.py") \
        + read("pcmole", "pin.py") + read("pcmole", "winupdate.py")
    user = set(re.findall(r'_emit_user_event\(\s*[\w.\[\]"]+,\s*"([a-z_]+)"', source))
    pc = set(re.findall(r'_emit_pc_event\(\s*"([a-z_]+)"', source))
    assert user and pc
    assert user <= set(USER_TRIGGERS), user - set(USER_TRIGGERS)
    assert pc <= set(PC_TRIGGERS), pc - set(PC_TRIGGERS)


def test_d16_the_documentation_names_the_python_the_workflow_uses():
    workflow = yaml.safe_load(read(".github", "workflows", "test.yml"))
    newest = next(item for item in workflow["jobs"]["integration"]["strategy"]["matrix"]["include"]
                  if item["name"].startswith("newest"))
    assert f"| newest release | {newest['python-version']} |" in read("docs", "DEVELOPMENT.md")


# -- D-15: handlers that are replaced are closed ----------------------------------------------------------------------------------

def test_d15_setup_logging_closes_the_handlers_it_removes(tmp_path):
    root = logging.getLogger()
    before, level = list(root.handlers), root.level
    try:
        setup_logging(str(tmp_path), filename="one.log")
        first = [h for h in root.handlers if isinstance(h, logging.FileHandler)]
        assert len(first) == 1 and first[0].stream is not None
        logging.getLogger("pcmole.test").warning("a line")
        setup_logging(str(tmp_path), filename="two.log")
        assert first[0].stream is None                       # closed: the file is free
        os.replace(tmp_path / "one.log", tmp_path / "one.log.1")      # (Windows refuses this for an open file)
        assert "a line" in (tmp_path / "one.log.1").read_text(encoding="utf-8")
    finally:
        for handler in list(root.handlers):
            root.removeHandler(handler)
            handler.close()
        for handler in before:
            root.addHandler(handler)
        root.setLevel(level)


# -- D-17: a seat only its agent calls locked is "locked" ------------------------------------------------------------------------

def test_d17_status_and_presence_agree_on_a_seat_the_agent_calls_locked():
    orch = Orchestrator(Config.from_dict(yaml.safe_load(GOOD)), store=Store(":memory:"))

    def seat(flag, agent_says):
        report = None if agent_says is None else AgentReport(session_id=2, ts=0, locked=agent_says)
        return SessionInfo(session_id=2, user="kevin", state="active", locked=flag, report=report, presence="away")

    assert orch.user_status([seat(False, True)]) == "locked"       # it was "away"
    assert orch.user_status([seat(None, True)]) == "locked"
    assert orch.user_status([seat(True, False)]) == "locked"
    assert orch.user_status([seat(False, False)]) == "away"
    assert orch.user_status([seat(False, None)]) == "away"
    two = [seat(False, True), SessionInfo(session_id=3, user="kevin", state="active", locked=False, presence="active")]
    assert orch.user_status(two) == "active"                       # another seat of the same user is in use


def test_d17_what_counts_as_time_still_goes_by_windows():
    """A report can be forged by the user; "locked" from the agent alone must not stop the clock."""
    sim = Sim(LIMITED)
    sim.login()
    sim.show(name="notepad.exe", locked=True)
    sim.run(600)
    assert sim.state()["status"] == "locked"
    assert sim.state()["used_minutes"] == pytest.approx(10.0, abs=0.2)
    assert math.isclose(sim.orch.store.usage("kevin", sim.now.date()).active, 600.0, abs_tol=6)
