"""Sign-in hours (``sign_in_hours``): outside them a user cannot sign in, and at their end the user
is warned and signed out - whatever the user's ``action`` (the allowed hours apply that action,
which may only lock).  What a scheduled task that signs everybody out at 20:00 does, but per
limited user, with warnings first, a login block until the next start, and the start and the end
changeable from Home Assistant (two time entities, ``set_sign_in_hours``).

Monday 28 September 2026 is the day of most tests (``NOW`` of ``test_fix_core``)."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

import pytest
import yaml

from pcmole.__main__ import cmd_check_config
from pcmole.config import Config, ConfigError, window_span
from pcmole.models import SessionInfo
from pcmole.schedule import day_schedule
from pcmole.store import Store
from pcmole.timekeeper import SETTING_SIGN_IN_HOURS, TimeKeeper
from pcmole.util import intersect_windows

from .test_fix_core import NOW, FakeBlocker, build, session, tick, user_state

MON = datetime(2026, 9, 28)     # a Monday
EVERY_DAY = {i: [(420, 1200)] for i in range(7)}


def users_config(block: str, extra: str = "") -> str:
    return f"time_limits:\n{extra}  users:\n{block}"


def policy(block: str, user: str = "kevin"):
    return Config.from_dict(yaml.safe_load(users_config(block))).user_policy(user)


def make_tk(block: str, extra: str = ""):
    cfg = Config.from_dict(yaml.safe_load(users_config(block, extra)))
    store = Store(":memory:")
    return TimeKeeper(cfg.time_limits, store, cfg.build_default_policy), store


def at(hour: int, minute: int = 0, second: int = 0, days: int = 0) -> datetime:
    return MON.replace(hour=hour, minute=minute, second=second) + timedelta(days=days)


def seat(user: str = "kevin", sid: int = 2, **kw) -> SessionInfo:
    return SessionInfo(session_id=sid, user=user, state="active", locked=kw.get("locked", False),
                       idle_seconds=kw.get("idle", 0.0))


def kinds(actions, user: str = "kevin") -> list[str]:
    return [a.kind for a in actions if a.user == user]


KEVIN = """    - name: kevin
      sign_in_hours: 07:00-20:00
      action: lock
      grace_seconds: 60
      warn_at_minutes: [15, 5, 1]
      count_idle: false
    - name: dad
      unlimited: true
"""


# -- config.yaml ----------------------------------------------------------------------------------

def test_the_same_hours_every_day():
    p = policy(KEVIN)
    assert p.sign_in_windows == EVERY_DAY
    assert p.sign_in_spans == {i: (420, 1200) for i in range(7)}
    assert p.has_sign_in_hours and p.has_restrictions   # sign-in hours alone are a restriction
    assert p.allowed_windows == {i: [] for i in range(7)} and p.action == "lock"


def test_hours_per_day_and_past_midnight():
    p = policy("""    - name: kevin
      sign_in_hours: {weekdays: "07:00-20:00", fri: "07:00-23:30", sat: "09:00-01:00"}
""")
    assert p.sign_in_windows[0] == [(420, 1200)] and p.sign_in_windows[4] == [(420, 1410)]
    assert p.sign_in_windows[5] == [(540, 1440)]
    # Saturday's hours go on into Sunday night - but a day without sign-in hours has no restriction
    assert p.sign_in_windows[6] == [] and p.sign_in_spans[6] is None
    assert p.sign_in_spans[5] == (540, 60) and p.sign_in_spans[4] == (420, 1410)

    p = policy("""    - name: kevin
      sign_in_hours: {weekdays: "07:00-20:00", weekend: "09:00-01:00"}
""")
    assert p.sign_in_windows[6] == [(0, 60), (540, 1440)]     # Saturday's last hour, then Sunday's own
    assert p.sign_in_windows[0] == [(0, 60), (420, 1200)]     # Sunday's last hour reaches into Monday


@pytest.mark.parametrize(("spec", "span"), [
    ("07:00-20:00", (420, 1200)),
    ("07:00-24:00", (420, 0)),            # 0: midnight
    ("07:00-00:00", (420, 0)),
    ("22:00-02:00", (1320, 120)),         # the end after midnight
    ("07:00-09:00, 16:00-20:00", (420, 1200)),   # several windows: the first start, the last end
    ("00:00-24:00", None),                # the whole day: no restriction
    ("00:00-00:00", None),
    ("all", None),
    (None, None),
    ("never", (0, 0)),
])
def test_a_day_as_a_start_and_an_end(spec, span):
    assert window_span(spec) == span


@pytest.mark.parametrize("bad", ["07:00-07:00", "25:00-08:00", "7-8-9x", "{mon: x}", "24:00-07:00", 42, True])
def test_sign_in_hours_that_cannot_be_read_are_a_config_error(bad):
    block = f"    - name: kevin\n      sign_in_hours: {bad if not isinstance(bad, str) else repr(bad)}\n"
    if bad == "{mon: x}":
        block = "    - name: kevin\n      sign_in_hours: {mon: x}\n"
    with pytest.raises(ConfigError, match="sign_in_hours"):
        policy(block)


def test_sign_in_hours_is_a_known_setting_and_a_profile_can_change_it(caplog):
    caplog.set_level(logging.WARNING)
    p = policy("""    - name: kevin
      sign_in_hours: 07:00-20:00
      profiles:
        holiday: {sign_in_hours: "09:00-22:00"}
""")
    assert "is not a setting" not in caplog.text
    assert p.profiles["holiday"].sign_in_windows == {i: [(540, 1320)] for i in range(7)}
    assert p.sign_in_windows == EVERY_DAY


def test_an_unlimited_user_is_never_signed_out_and_says_so(caplog):
    caplog.set_level(logging.WARNING)
    tk, _store = make_tk(KEVIN.replace("      unlimited: true", "      unlimited: true\n      sign_in_hours: 07:00-20:00"))
    assert "'dad' is unlimited: its sign_in_hours are not applied" in caplog.text
    assert not tk.status("dad", at(21)).managed
    assert kinds(tk.tick(at(21), {"dad": [seat("dad", 3)]}), "dad") == []
    assert tk.sign_in_windows("dad") == {i: [] for i in range(7)} and tk.allowed_windows("dad", 0) == []


@pytest.mark.parametrize(("first", "second", "both"), [
    ([], [], []),
    ([(420, 1200)], [], [(420, 1200)]),
    ([], [(420, 1200)], [(420, 1200)]),
    ([(420, 1260)], [(480, 1200)], [(480, 1200)]),
    ([(0, 60), (960, 1440)], [(420, 1200)], [(960, 1200)]),
    ([(420, 600)], [(700, 900)], [(0, 0)]),          # nothing in common: never
    ([(0, 0)], [(420, 1200)], [(0, 0)]),
])
def test_windows_in_common(first, second, both):
    assert intersect_windows(first, second) == both


# -- the time keeper ---------------------------------------------------------------------------------

def test_within_the_hours_the_end_counts_down():
    tk, _store = make_tk(KEVIN)
    st = tk.status("kevin", at(19))
    assert st.managed and not st.out_of_time and st.in_window and not st.sign_out_due
    assert st.has_sign_in_hours and st.in_sign_in_hours
    assert st.sign_in_remaining_seconds == 3600 and st.window_remaining_seconds == 3600
    assert st.effective_remaining_seconds == 3600 and not st.block_desired


def test_warned_then_signed_out_although_the_action_is_lock():
    tk, store = make_tk(KEVIN)
    on = {"kevin": [seat()]}
    tk.tick(at(19, 40), on)
    warnings = {}
    for minute in (45, 55, 59):
        acts = tk.tick(at(19, minute), on)
        warn = [a for a in acts if a.kind == "warn"]
        assert len(warn) == 1 and warn[0].reason == "hours" and warn[0].level == "warning", acts
        warnings[minute] = warn[0]
    assert warnings[45].minutes_left == 15 and "allowed hours end" in warnings[45].message
    # the end: the countdown (saying "logged off", not "locked") and the login block
    acts = tk.tick(at(20), on)
    grace = [a for a in acts if a.kind == "warn"]
    assert len(grace) == 1 and grace[0].level == "critical" and "logged off" in grace[0].message
    assert "block" in kinds(acts)
    st = tk.status("kevin", at(20))
    assert st.out_of_time and st.limiting_factor == "hours" and st.sign_out_due and not st.in_window
    acts = tk.tick(at(20, 1, 1), on)
    assert kinds(acts) == ["logoff"] and acts[0].reason == "hours"
    logged = store.recent_events(5, user="kevin", kind="logoff")
    assert logged and "(sign-in hours)" in logged[0]["detail"]


def test_signing_in_is_blocked_until_the_start():
    tk, _store = make_tk(KEVIN)
    assert "block" in kinds(tk.tick(at(20), {"kevin": []}))
    assert kinds(tk.tick(at(6, 59, days=1), {"kevin": []})) == []           # still blocked in the morning
    assert tk.status("kevin", at(6, 59, days=1)).block_desired
    assert kinds(tk.tick(at(7, days=1), {"kevin": []})) == ["unblock"]


def test_a_sign_in_outside_the_hours_is_ended_too():
    tk, _store = make_tk(KEVIN)
    tk.tick(at(5), {"kevin": []})
    on = {"kevin": [seat()]}
    acts = tk.tick(at(5, 30), on)                         # signed in anyway (a block that failed)
    assert [a.level for a in acts if a.kind == "warn"] == ["critical"]
    assert kinds(tk.tick(at(5, 31, 30), on)) == ["logoff"]


def test_the_allowed_hours_still_apply_the_users_action():
    tk, _store = make_tk(KEVIN.replace("sign_in_hours", "allowed_hours"))
    on = {"kevin": [seat()]}
    tk.tick(at(20), on)
    assert kinds(tk.tick(at(20, 1, 1), on)) == ["lock"]


def test_allowed_hours_lock_first_and_the_end_of_the_sign_in_hours_signs_out():
    tk, _store = make_tk(KEVIN.replace("      sign_in_hours: 07:00-20:00",
                                       "      sign_in_hours: 07:00-20:00\n      allowed_hours: 07:00-19:00"))
    on = {"kevin": [seat()]}
    assert tk.allowed_windows("kevin", 0) == [(420, 1140)]
    tk.tick(at(19), on)
    assert kinds(tk.tick(at(19, 1, 1), on)) == ["lock"]                  # the allowed hours: lock
    assert kinds(tk.tick(at(19, 30), {"kevin": [seat(locked=True)]})) == ["lock"]
    acts = tk.tick(at(20, 0, 30), {"kevin": [seat(locked=True)]})        # the sign-in hours: signed out
    assert kinds(acts) == ["logoff"]


def test_a_user_locked_for_the_days_limit_is_signed_out_at_the_end():
    tk, store = make_tk(KEVIN.replace("      action: lock", "      action: lock\n      daily_limit_minutes: 60"))
    store.add_usage("kevin", MON.date(), active=3600)
    on = {"kevin": [seat()]}
    tk.tick(at(18), on)
    assert kinds(tk.tick(at(18, 1, 1), on)) == ["lock"]
    locked = {"kevin": [seat(locked=True)]}
    assert kinds(tk.tick(at(19, 59, 50), locked)) == ["lock"]
    assert kinds(tk.tick(at(20, 0, 30), locked)) == ["logoff"]


def test_a_paused_user_outside_the_hours_is_signed_out():
    tk, _store = make_tk(KEVIN)
    tk.set_manually_blocked("kevin", True)
    on = {"kevin": [seat()]}
    tk.tick(at(21), on)
    st = tk.status("kevin", at(21))
    assert st.limiting_factor == "manual" and st.sign_out_due
    assert kinds(tk.tick(at(21, 1, 1), on)) == ["logoff"]


def test_nothing_happens_while_the_limits_are_switched_off():
    tk, _store = make_tk(KEVIN)
    tk.set_limit_enabled("kevin", False)
    on = {"kevin": [seat()]}
    assert kinds(tk.tick(at(20), on)) == ["unblock"]        # (the first tick opens signing in, as always)
    assert kinds(tk.tick(at(20, 5), on)) == []
    assert not tk.status("kevin", at(20, 5)).block_desired


def test_hours_past_midnight():
    tk, _store = make_tk(KEVIN.replace("07:00-20:00", "16:00-01:00"))
    st = tk.status("kevin", at(0, 30, days=1))
    assert not st.out_of_time and st.sign_in_remaining_seconds == 1800
    assert tk.status("kevin", at(23)).sign_in_remaining_seconds == 7200      # runs on into the night
    assert tk.status("kevin", at(1, days=1)).sign_out_due
    assert tk.status("kevin", at(15, 59)).sign_out_due
    assert not tk.status("kevin", at(16)).out_of_time


def test_a_status_that_cannot_be_worked_out_still_signs_out_at_the_end(monkeypatch):
    tk, _store = make_tk(KEVIN)
    on = {"kevin": [seat()]}
    tk.tick(at(19, 59), on)                                    # the last good status: 60 s left
    monkeypatch.setattr(tk, "status", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("store down")))
    grace = [a for a in tk.tick(at(20, 0, 30), on) if a.kind == "warn"]
    assert grace and grace[0].level == "critical" and "logged off" in grace[0].message
    assert kinds(tk.tick(at(20, 2), on)) == ["logoff"]


# -- set from Home Assistant (stored) -------------------------------------------------------------

def test_hours_from_home_assistant_replace_the_configured_ones():
    tk, store = make_tk(KEVIN)
    tk.set_sign_in_hours("kevin", "08:00-19:00")
    assert store.get_setting("kevin", SETTING_SIGN_IN_HOURS) == "08:00-19:00"
    assert tk.sign_in_override("kevin") == "08:00-19:00"
    assert tk.sign_in_windows("kevin") == {i: [(480, 1140)] for i in range(7)}
    assert tk.sign_in_span("kevin", 3) == (480, 1140)
    assert tk.status("kevin", at(19)).sign_out_due
    tk.set_sign_in_hours("kevin", {"weekdays": "08:00-19:00", "weekend": "all"})
    assert tk.sign_in_windows("kevin")[5] == [] and tk.sign_in_span("kevin", 5) is None
    tk.set_sign_in_hours("kevin", "all")
    assert not tk.status("kevin", at(23)).out_of_time
    tk.set_sign_in_hours("kevin", None)                       # config.yaml's again
    assert tk.sign_in_override("kevin") is None and tk.sign_in_windows("kevin") == EVERY_DAY
    assert [e["detail"] for e in store.recent_events(4, user="kevin", kind="sign_in_hours")][0] == "config.yaml's"


@pytest.mark.parametrize("bad", ["8-", "07:00-07:00", 42, ["07:00-08:00", 5], {"funday": "07:00-08:00"},
                                 "07:00-08:00," * 60])
def test_hours_that_cannot_be_read_are_refused_and_nothing_is_stored(bad):
    tk, store = make_tk(KEVIN)
    with pytest.raises(ValueError):
        tk.set_sign_in_hours("kevin", bad)
    assert store.get_setting("kevin", SETTING_SIGN_IN_HOURS) is None


def test_a_stored_value_that_cannot_be_read_is_ignored_and_said_once(caplog):
    tk, store = make_tk(KEVIN)
    store.set_setting("kevin", SETTING_SIGN_IN_HOURS, "half past never")
    assert tk.sign_in_override("kevin") is None and tk.sign_in_windows("kevin") == EVERY_DAY
    for minute in range(5):
        tk.tick(at(12, minute), {"kevin": [seat()]})
    assert caplog.text.count("cannot be read") == 1
    assert tk.status("kevin", at(20)).sign_out_due                        # config.yaml's apply


def test_odd_values_through_the_api_are_refused_not_raised():
    tk, _store = make_tk(KEVIN)
    for odd in ({1: "07:00-08:00", "mon": "07:00-08:00"}, {"mon": object()}, float("nan")):
        with pytest.raises(ValueError):
            tk.check_sign_in_hours(odd)


@pytest.mark.parametrize(("hours", "looser"), [
    ("08:00-19:00", False), ("07:00-20:00", False), ("07:00-21:00", True), ("06:30-20:00", True),
    ("all", True), ("19:00-08:00", True), ({"weekdays": "07:00-20:00", "weekend": "07:00-19:00"}, False),
    ({"weekdays": "07:00-20:00", "sun": "07:00-20:30"}, True), ("never", False), ("garbage", True),
])
def test_which_hours_are_looser(hours, looser):
    tk, _store = make_tk(KEVIN)
    assert tk.is_loosening_sign_in("kevin", hours) is looser


def test_dropping_narrower_hours_from_home_assistant_is_looser():
    tk, _store = make_tk(KEVIN)
    tk.set_sign_in_hours("kevin", "08:00-19:00")
    assert tk.is_loosening_sign_in("kevin", None)
    tk.set_sign_in_hours("kevin", "06:00-22:00")
    assert not tk.is_loosening_sign_in("kevin", None)


def test_wider_hours_let_a_signed_out_user_back_on():
    tk, _store = make_tk(KEVIN)
    on = {"kevin": [seat()]}
    tk.tick(at(20), on)
    assert kinds(tk.tick(at(20, 1, 1), on)) == ["logoff"]
    tk.set_sign_in_hours("kevin", "07:00-22:00")
    assert kinds(tk.tick(at(20, 2), on)) == ["unblock"]
    assert kinds(tk.tick(at(20, 3), on)) == []


def test_a_profile_with_wider_sign_in_hours_needs_the_pin_unless_home_assistant_set_them():
    tk, _store = make_tk(KEVIN.replace("      count_idle: false", """      count_idle: false
      profiles:
        holiday: {sign_in_hours: "07:00-22:00"}
        exams: {sign_in_hours: "07:00-19:00"}"""))
    assert tk.is_loosening_profile("kevin", "holiday", at(12))
    assert not tk.is_loosening_profile("kevin", "exams", at(12))
    tk.set_profile("kevin", "holiday")
    assert tk.sign_in_windows("kevin") == {i: [(420, 1320)] for i in range(7)}
    tk.set_profile("kevin", None)
    tk.set_sign_in_hours("kevin", "08:00-18:00")              # set from Home Assistant: the profile cannot widen them
    assert not tk.is_loosening_profile("kevin", "holiday", at(12))
    tk.set_profile("kevin", "holiday")
    assert tk.sign_in_windows("kevin") == {i: [(480, 1080)] for i in range(7)}


def test_the_day_schedule_shows_the_sign_in_hours():
    tk, _store = make_tk(KEVIN.replace("      sign_in_hours: 07:00-20:00",
                                       "      sign_in_hours: 07:00-20:00\n      allowed_hours: 06:00-19:00"))
    day = day_schedule(tk, "kevin", at(12))
    assert [(s["from"], s["to"], s["kind"]) for s in day["spans"]] == [
        ("00:00", "07:00", "hours"), ("07:00", "19:00", "open"), ("19:00", "24:00", "hours")]
    late = day_schedule(tk, "kevin", at(6, 30))
    assert late["limiting_factor"] == "hours" and late["next_open_at"].endswith("07:00")


# -- the service: entities, commands, the state ------------------------------------------------------

SERVICE = """
device: {name: TestPC}
telemetry: {interval_seconds: 0}
storage: {flush_seconds: 0}
time_limits:
  parent_pin: '4321'
  block_method: logon_hours
  users:
    - name: kevin
      daily_limit_minutes: 600
      sign_in_hours: 07:00-12:05
      action: lock
      grace_seconds: 0
    - name: lisa
      daily_limit_minutes: 600
    - name: dad
      unlimited: true
"""


def service(text=SERVICE):
    blocker = FakeBlocker()
    orch, sessions, api, agents = build(text, blocker=blocker)
    sessions.sessions = [session()]
    agents.connected.add(2)
    tick(orch)
    return orch, sessions, api, blocker


def test_the_service_signs_out_at_the_end_and_blocks_until_the_start():
    orch, sessions, api, blocker = service()
    for _ in range(6):
        tick(orch, 60)
    assert sessions.logged_off == [2]                       # signed out, although kevin's action is lock
    assert ("block", "kevin") in blocker.calls and blocker.state["kevin"] is True
    state = user_state(api)
    assert state["in_allowed_hours"] is False and state["login_blocked"] is True
    assert state["limiting_factor"] == "hours"
    up = [m for m in api.messages if m.get("event") == "time_up"]
    assert up and up[-1]["action"] == "logoff" and up[-1]["reason"] == "hours"
    # the next morning signing in is open again
    tick(orch, (24 * 60 - 5 * 60 - 7) * 60)                   # Tuesday 06:59
    assert blocker.state["kevin"] is True
    tick(orch, 3 * 60)
    assert blocker.state["kevin"] is False


def test_the_entities_and_the_state():
    orch, _sessions, api, _blocker = service()
    entries = {e["key"]: e for e in orch.api_entities()["entities"]}
    start, end = entries["user_kevin_sign_in_from"], entries["user_kevin_sign_out_at"]
    assert (start["platform"], start["command"], start["value"], start["category"]) == (
        "time", "user_kevin_sign_in_from", "sign_in_from", "config")
    assert (end["platform"], end["value"], end["attributes"]) == ("time", "sign_out_at", "sign_in_details")
    assert end["unrecorded_attributes"] == ["remaining_minutes", "within"]
    assert "user_lisa_sign_in_from" in entries                 # every limited user: to set them from HA
    assert "user_dad_sign_in_from" not in entries               # never an unlimited one
    state = user_state(api)
    assert (state["sign_in_from"], state["sign_out_at"]) == ("07:00", "12:05")
    details = state["sign_in_details"]
    assert details["today"] == "07:00-12:05" and details["source"] == "config" and details["within"] is True
    assert details["remaining_minutes"] == 5 and details["schedule"]["sun"] == "07:00-12:05"
    assert state["limit_details"]["sign_in_hours"]["mon"] == "07:00-12:05"
    lisa = user_state(api, "lisa")
    assert lisa["sign_in_from"] is None and lisa["sign_out_at"] is None
    assert lisa["sign_in_details"]["schedule"]["mon"] == "any"
    # a day with nothing open says "never" ("00:00-00:00" would read back as the whole day)
    assert orch.api_command({"action": "set_sign_in_hours", "user": "lisa",
                             "hours": {"mon": "never", "tue": "16:00-01:00"}})["ok"]
    tick(orch)
    schedule = user_state(api, "lisa")["sign_in_details"]["schedule"]
    # (Tuesday night does not reach into a Wednesday that has no sign-in hours: as allowed_hours)
    assert schedule["mon"] == "never" and schedule["tue"] == "16:00-24:00" and schedule["wed"] == "any"
    assert orch.timekeeper.is_loosening_sign_in("lisa", schedule) is False     # what it shows is what is in force


def test_setting_the_ends_from_home_assistant():
    orch, _sessions, api, _blocker = service()
    # earlier is tighter: no PIN
    assert orch.dispatch("user_kevin_sign_out_at", "11:30:00") == {"ok": True}
    assert orch.timekeeper.sign_in_override("kevin") == "07:00-11:30"
    # later is looser: the parent PIN
    assert orch.dispatch("user_kevin_sign_out_at", "21:00:00")["error"] == "parent pin required"
    assert orch.dispatch("user_kevin_sign_out_at", "21:00:00", pin="4321") == {"ok": True}
    assert orch.dispatch("user_kevin_sign_in_from", "06:00:00")["error"] == "parent pin required"
    assert orch.dispatch("user_kevin_sign_in_from", "08:15", pin="4321") == {"ok": True}
    assert orch.timekeeper.sign_in_override("kevin") == "08:15-21:00"
    assert "the same time" in orch.dispatch("user_kevin_sign_in_from", "21:00:00", pin="4321")["error"]
    assert "not a time of day" in orch.dispatch("user_kevin_sign_in_from", "soon", pin="4321")["error"]
    tick(orch)
    state = user_state(api)
    assert (state["sign_in_from"], state["sign_out_at"]) == ("08:15", "21:00")
    assert state["sign_in_details"]["source"] == "Home Assistant"
    # clear_overrides: config.yaml's again (wider: the PIN)
    assert orch.api_command({"action": "clear_overrides", "user": "kevin", "pin": "4321"})["ok"]
    assert orch.timekeeper.sign_in_override("kevin") is None
    tick(orch)
    assert user_state(api)["sign_out_at"] == "12:05"


def test_setting_one_end_for_a_user_without_sign_in_hours():
    orch, _sessions, _api, _blocker = service()
    assert orch.dispatch("user_lisa_sign_out_at", "20:00:00") == {"ok": True}      # from midnight to 20:00
    assert orch.timekeeper.sign_in_override("lisa") == "00:00-20:00"
    assert orch.dispatch("user_lisa_sign_in_from", "07:00:00") == {"ok": True}
    assert orch.timekeeper.sign_in_override("lisa") == "07:00-20:00"
    assert orch.dispatch("user_lisa_sign_out_at", "00:00:00", pin="4321") == {"ok": True}   # to midnight
    assert orch.timekeeper.sign_in_windows("lisa")[0] == [(420, 1440)]
    # from 00:00 to 00:00 is the whole day: no sign-in hours
    assert orch.dispatch("user_lisa_sign_in_from", "00:00:00", pin="4321") == {"ok": True}
    assert orch.timekeeper.sign_in_override("lisa") == "all"
    assert orch.timekeeper.sign_in_windows("lisa") == {i: [] for i in range(7)}


def test_the_json_command():
    orch, _sessions, _api, _blocker = service()
    tk = orch.timekeeper
    assert orch.api_command({"action": "set_sign_in_hours", "user": "kevin", "hours": "08:00-12:00"}) == {"ok": True}
    assert tk.sign_in_override("kevin") == "08:00-12:00"
    per_day = {"weekdays": "08:00-12:00", "weekend": "09:00-11:00"}
    assert orch.api_command({"action": "set_sign_in_hours", "user": "kevin", "hours": per_day})["ok"]
    assert tk.sign_in_windows("kevin")[6] == [(540, 660)]
    assert orch.api_command({"action": "set_sign_in_hours", "user": "kevin"})["error"] == "parent pin required"
    assert orch.api_command({"action": "set_sign_in_hours", "user": "kevin", "hours": "", "pin": "4321"})["ok"]
    assert tk.sign_in_override("kevin") is None
    bad = orch.api_command({"action": "set_sign_in_hours", "user": "kevin", "hours": "noon-ish"})
    assert bad["ok"] is False and bad["error"].startswith("sign-in hours:")
    assert "no limits" in orch.api_command({"action": "set_sign_in_hours", "user": "dad", "hours": "08:00-12:00"})["error"]
    assert "unknown user" in orch.api_command({"action": "set_sign_in_hours", "user": "nobody", "hours": "08:00-12:00"})["error"]
    assert orch.api_command({"action": "set_sign_in_hours", "hours": "08:00-12:00"})["error"] == "user required"
    assert "no limits" in orch.dispatch("user_dad_sign_out_at", "20:00:00")["error"]


def test_workplace_mode_refuses_it():
    orch, _sessions, _api, _blocker = service(SERVICE + "mode: workplace\n")
    result = orch.api_command({"action": "set_sign_in_hours", "user": "kevin", "hours": "08:00-12:00"})
    assert result["ok"] is False and "workplace mode" in result["error"]


def test_check_config_lists_them(tmp_path, capsys):
    path = tmp_path / "config.yaml"
    path.write_text(SERVICE, encoding="utf-8")
    assert cmd_check_config(["--config", str(path)]) == 0
    out = capsys.readouterr().out
    assert "mon: signed in only 07:00-12:05 (signed out at the end)" in out


def test_the_service_clock_starts_on_monday_noon():
    """(The service tests above count on it: kevin's sign-in hours end five minutes later.)"""
    assert NOW == at(12) and NOW.weekday() == 0
