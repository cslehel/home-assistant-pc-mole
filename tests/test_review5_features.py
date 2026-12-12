"""New features that followed the fourth review (docs/REVIEW-2026-12-SUGGESTIONS.md): a pause that
ends by itself, profiles by date, the tray saying why, what was closed and why, the "My time"
page, codes for more time without Home Assistant, the day as a schedule, and the export."""
import base64
import csv
import io
import json
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta

import pytest
import yaml

from pcmole import totp
from pcmole.agent.main import status_state
from pcmole.agent.tray import TRAY_LABELS, closed_menu_items, menu_entries, tray_labels
from pcmole.config import Config, ConfigError, ProfileSpan, parse_profile_schedule
from pcmole.core import my_data_server
from pcmole.mytime import export_csv
from pcmole.schedule import day_schedule, day_spans
from pcmole.webui import MY_PAGE, MY_TIME_PAGE

from tests.test_review4_usecases import Sim, no_hidden_step_failures, shell  # noqa: F401 - the fixtures apply here too

BASE = """
device: {name: TestPC}
telemetry: {interval_seconds: 0}
time_limits:
  users:
    - name: kevin
      daily_limit_minutes: 60
    - {name: dad, unlimited: true}
"""
MONDAY_3PM = datetime(2026, 9, 28, 15, 0, 0)


def sim_for(text=BASE, start=MONDAY_3PM, show="notepad.exe"):
    sim = Sim(text, start=start)
    sim.login()
    sim.show(name=show)
    sim.tick()
    return sim


def tray(sim, sid=2):
    return [m for s, m in sim.agents.messages("status") if s == sid][-1]


# -- a pause that ends by itself ------------------------------------------------------------------------------------

def test_a_pause_with_minutes_comes_back_by_itself():
    sim = sim_for()
    result = sim.command(action="block", user="kevin", minutes=30)
    assert result == {"ok": True, "until": "2026-09-28T15:30:00"}
    sim.run(10)
    state = sim.state()
    assert state["blocked"] is True and state["limiting_factor"] == "manual"
    assert state["pause_details"] == {"until": "2026-09-28T15:30:00", "remaining_minutes": 30}
    assert tray(sim)["text"] == "Computer access paused until 15:30" and tray(sim)["state"] == "blocked"
    sim.run(29 * 60)
    assert sim.state()["blocked"] is True
    sim.run(60)
    state = sim.state()
    assert state["blocked"] is False and state["out_of_time"] is False
    assert state["pause_details"] == {"until": None, "remaining_minutes": None}
    assert sim.orch.store.get_setting("kevin", "blocked_until") is None
    assert sim.orch.store.recent_events(1, kind="manual_block")[0]["detail"] == "False (the pause was over)"
    assert sim.blocker.state["kevin"] is False                      # the login is open again


def test_the_time_of_the_pause_does_not_count_and_no_grace_starts_anew():
    sim = sim_for()
    sim.run(600)
    assert sim.command(action="block", user="kevin", minutes=10)["ok"]
    sim.run(70)
    assert sim.sessions.logged_off == [2]                           # paused: out after the minute of grace
    sim.run(9 * 60)
    sim.login()
    sim.run(60)
    assert sim.sessions.logged_off == [2] and sim.state()["out_of_time"] is False
    assert 10.0 <= sim.state()["used_minutes"] <= 12.5


@pytest.mark.parametrize("until, expected", [
    ("18:30", "2026-09-28T18:30:00"), ("18:30:00", "2026-09-28T18:30:00"), ("09:00", "2026-09-29T09:00:00"),
    ("2026-09-29T07:15", "2026-09-29T07:15:00"), ("2026-09-28 16:00:00", "2026-09-28T16:00:00"),
])
def test_a_pause_until_a_time(until, expected):
    sim = sim_for()
    assert sim.command(action="block", user="kevin", until=until) == {"ok": True, "until": expected}
    sim.tick()
    assert sim.state()["pause_details"]["until"] == expected


def test_a_pause_until_a_timestamp():
    sim = sim_for()
    end = MONDAY_3PM.timestamp() + 900
    assert sim.command(action="block", user="kevin", until=end)["until"] == "2026-09-28T15:15:00"


@pytest.mark.parametrize("fields", [
    {"minutes": 0}, {"minutes": -5}, {"minutes": 10 ** 9}, {"minutes": "soon"}, {"minutes": float("nan")},
    {"minutes": True}, {"until": "25:00"}, {"until": "tomorrow"}, {"until": "2020-01-01T10:00"},
    {"until": "2027-09-28T10:00"}, {"until": True}, {"minutes": 5, "until": "18:00"}, {"until": float("inf")},
])
def test_a_pause_that_makes_no_sense_is_refused(fields):
    sim = sim_for()
    result = sim.command(action="block", user="kevin", **fields)
    assert result["ok"] is False and "invalid value" in result["error"]
    assert sim.orch.timekeeper.manually_blocked("kevin") is False


def test_a_pause_without_an_end_is_what_it_was():
    sim = sim_for()
    assert sim.command(action="block", user="kevin") == {"ok": True}
    sim.run(3 * 3600)
    assert sim.state()["blocked"] is True and tray(sim)["text"] == "Computer access paused"
    assert sim.command(action="set", entity="user_kevin_blocked", value="OFF") == {"ok": True}
    sim.run(5)
    assert sim.state()["blocked"] is False


def test_shortening_a_pause_needs_the_pin_like_ending_it():
    sim = sim_for(BASE.replace("  users:", "  parent_pin: '4711'\n  users:"))
    assert sim.command(action="block", user="kevin")["ok"]                       # pausing is free
    refused = sim.command(action="block", user="kevin", minutes=5)               # ... making it end is not
    assert refused["ok"] is False and "pin" in refused["error"].lower()
    assert sim.orch.timekeeper.blocked_until("kevin") is None
    assert sim.command(action="block", user="kevin", minutes=60, pin="4711")["ok"]
    assert sim.command(action="pin_lock")["ok"]                                  # the PIN's validity is over
    assert sim.command(action="block", user="kevin", minutes=120)["ok"]          # longer: free
    assert sim.command(action="block", user="kevin", minutes=30)["ok"] is False  # shorter: not
    assert sim.command(action="block", user="kevin")["ok"]                       # without an end again: free
    assert sim.orch.timekeeper.blocked_until("kevin") is None


def test_the_pause_survives_a_restart_and_ends_on_time():
    sim = sim_for()
    sim.command(action="block", user="kevin", minutes=30)
    from pcmole.timekeeper import TimeKeeper

    again = TimeKeeper(sim.orch.cfg.time_limits, sim.orch.store)
    assert again.status("kevin", MONDAY_3PM + timedelta(minutes=29)).manually_blocked is True
    assert again.status("kevin", MONDAY_3PM + timedelta(minutes=31)).manually_blocked is False


# -- profiles by date ----------------------------------------------------------------------------------------------------

PROFILES = """
device: {name: TestPC}
telemetry: {interval_seconds: 0}
time_limits:
  profiles:
    holiday: {daily_limit_minutes: 180}
    weekend: {daily_limit_minutes: 120}
  profile_schedule:
    holiday: ["2026-12-21..2027-01-04", "07-01..08-31"]
    weekend: [sat, sun]
  users:
    - name: kevin
      daily_limit_minutes: 60
    - name: anna
      daily_limit_minutes: 30
      profile_schedule: {holiday: 2026-10-23}
    - {name: dad, unlimited: true}
"""


def test_the_schedule_is_read_as_dates_and_days():
    spans = parse_profile_schedule({"holiday": ["2026-12-21..2027-01-04", "07-01..08-31", date(2026, 10, 23)],
                                    "weekend": "sat-sun", "late": ["12-24 to 01-02"]}, "x")
    assert spans[0] == ProfileSpan("holiday", (2026, 12, 21), (2027, 1, 4))
    assert spans[1] == ProfileSpan("holiday", (7, 1), (8, 31), yearly=True)
    assert spans[2] == ProfileSpan("holiday", (2026, 10, 23), (2026, 10, 23))
    assert spans[3] == ProfileSpan("weekend", weekdays=frozenset({5, 6}))
    assert spans[2].covers(date(2026, 10, 23)) and not spans[2].covers(date(2026, 10, 24))
    assert spans[0].covers(date(2026, 12, 21)) and spans[0].covers(date(2027, 1, 4)) and not spans[0].covers(date(2027, 1, 5))
    assert spans[1].covers(date(2031, 7, 15)) and not spans[1].covers(date(2031, 9, 1))
    assert spans[3].covers(date(2026, 12, 19)) and not spans[3].covers(date(2026, 12, 18))
    late = spans[4]                                    # every year, across the new year
    assert late.covers(date(2026, 12, 31)) and late.covers(date(2030, 1, 2)) and not late.covers(date(2030, 1, 3))


@pytest.mark.parametrize("raw", [
    "holiday", ["holiday"], {"holiday": ["someday"]}, {"holiday": ["2026-13-01"]}, {"holiday": ["2026-12-24..12-26"]},
    {"holiday": ["2026-12-24..2026-12-01"]}, {"normal": ["sat"]}, {"holiday": [{"a": 1}]}, {"holiday": {"from": "sat"}},
    {"Holi Day!": ["sat"]}, {"holiday": [True]}, {"holiday": ["02-30"]},
])
def test_a_schedule_that_makes_no_sense_is_refused(raw):
    with pytest.raises(ConfigError):
        parse_profile_schedule(raw, "time_limits.profile_schedule")


def test_who_gets_which_schedule():
    cfg = Config.from_dict(yaml.safe_load(PROFILES))
    kevin, anna, dad = cfg.time_limits.users
    assert {s.profile for s in kevin.profile_schedule} == {"holiday", "weekend"}
    assert [s.profile for s in anna.profile_schedule] == ["holiday"] and anna.profile_schedule[0].dated   # her own
    assert dad.profile_schedule == []


def test_the_profile_follows_the_calendar():
    sim = Sim(PROFILES, start=datetime(2026, 12, 18, 23, 50))          # a Friday
    sim.login()
    sim.show(name="notepad.exe")
    sim.tick()
    state = sim.state()
    assert state["profile"] == "normal" and state["limit_minutes"] == 60
    sim.jump_to(datetime(2026, 12, 19, 0, 0, 10))                       # Saturday
    assert sim.state()["profile"] == "weekend" and sim.state()["limit_minutes"] == 120
    assert "profile_changed" in sim.events()
    event = [m for m in sim.api.messages if m["event"] == "profile_changed"][-1]
    assert (event["profile"], event["source"]) == ("weekend", "schedule")
    sim.jump_to(datetime(2026, 12, 21, 0, 0, 10))                       # Monday: the holidays (dates win over days)
    assert sim.state()["profile"] == "holiday" and sim.state()["limit_minutes"] == 180
    sim.jump_to(datetime(2026, 12, 26, 12, 0))                          # a Saturday in the holidays
    assert sim.state()["profile"] == "holiday"
    sim.jump_to(datetime(2027, 1, 5, 12, 0))                            # school again
    assert sim.state()["profile"] == "normal" and sim.state()["limit_minutes"] == 60
    assert [e["detail"] for e in sim.orch.store.recent_events(10, user="kevin", kind="profile")] == \
        ["normal", "holiday", "weekend"]


def test_a_profile_chosen_by_hand_stays_until_the_calendar_changes():
    sim = Sim(PROFILES, start=datetime(2026, 12, 22, 10, 0))             # in the holidays
    sim.login()
    sim.tick()
    assert sim.state()["profile"] == "holiday"
    assert sim.command(action="set_profile", user="kevin", profile="normal")["ok"]      # grounded
    sim.run(3600)
    sim.jump_to(datetime(2026, 12, 23, 10, 0))
    assert sim.state()["profile"] == "normal"                           # the next day too: nothing changed in the calendar
    sim.jump_to(datetime(2027, 1, 9, 10, 0))                            # the first Saturday after the holidays
    assert sim.state()["profile"] == "weekend"


def test_a_schedule_for_a_profile_the_user_does_not_have_is_said(caplog):
    import logging

    with caplog.at_level(logging.WARNING, logger="pcmole.config"):
        cfg = Config.from_dict(yaml.safe_load(PROFILES.replace("profile_schedule: {holiday: 2026-10-23}",
                                                               "profile_schedule: {camp: [sat]}")))
    assert "camp" in caplog.text and "does not have" in caplog.text
    sim = Sim(PROFILES.replace("profile_schedule: {holiday: 2026-10-23}", "profile_schedule: {camp: [sat]}"),
              start=datetime(2026, 12, 19, 12, 0))
    sim.login("anna")
    sim.tick()
    assert sim.state("anna")["profile"] == "normal" and cfg.time_limits.users[1].profiles


# -- the tray says why, and what was closed ------------------------------------------------------------------------------

WEEKLY = """
device: {name: TestPC}
telemetry: {interval_seconds: 0}
time_limits:
  users:
    - name: kevin
      daily_limit_minutes: 120
      weekly_limit_minutes: 30
      bedtime: "21:00"
      wake_time: "07:00"
      rules: [{name: YouTube, sites: [youtube.com], daily_limit_minutes: 1}]
"""


def test_the_tray_says_which_budget_is_used_up():
    sim = sim_for(WEEKLY)
    sim.run(60)
    assert tray(sim)["text"] == "29 min left this week" and tray(sim)["state"] == "ok"      # the week is the tighter one
    sim.run(15 * 60)
    assert tray(sim)["state"] == "warn"
    sim.run(14 * 60 + 10)
    assert tray(sim)["text"] == "This week's time is used up" and tray(sim)["state"] == "blocked"   # it was "0 min left today"
    assert sim.command(action="set_limit", user="kevin", scope="weekly", minutes=0)["ok"]           # no weekly limit
    sim.run(5)
    assert tray(sim)["text"].endswith("left today")
    sim.orch.store.add_usage("kevin", sim.now.date(), active=3 * 3600)
    sim.run(5)
    assert tray(sim)["text"] == "Today's time is used up"


def test_the_tray_state_no_longer_depends_on_the_words():
    assert status_state({"state": "blocked", "text": "anything", "remaining_minutes": 50}) == "blocked"
    assert status_state({"state": "focus", "text": "Bedtime"}) == "focus"
    # an older service says nothing: the figures and the (English) words, as before
    assert status_state({"text": "Bedtime", "remaining_minutes": 50}) == "blocked"
    assert status_state({"text": "x", "remaining_minutes": 0}) == "blocked"
    assert status_state({"text": "x", "remaining_minutes": 10}) == "warn"
    assert status_state({"text": "x", "remaining_minutes": 10, "focus": True}) == "focus"
    assert status_state({"text": "x", "remaining_minutes": True}) == "ok"
    assert status_state({"state": "purple", "text": "x"}) == "ok" and status_state(None) == "ok"


def test_what_was_closed_and_why_is_kept():
    sim = sim_for(WEEKLY.replace("weekly_limit_minutes: 30", "weekly_limit_minutes: 600"), show="chrome.exe")
    sim.show(name="chrome.exe", domain="youtube.com", url="https://www.youtube.com/watch", host="www.youtube.com", title="YouTube")
    sim.run(70)
    closed = sim.state()["activity_details"]["closed"]
    assert len(closed) == 1
    assert closed[0] == {"at": "2026-09-28T15:01:00", "what": "youtube.com", "rule": "youtube", "source": "rule", "tab": True,
                         "reason": "Your daily time for YouTube (1 min) is used up. It is being closed."}
    assert tray(sim)["closed"] == closed
    sim.run(600)                                            # the same window, still there: one entry, not one per tick
    assert len(sim.state()["activity_details"]["closed"]) <= 3
    for n in range(8):                                      # only the last few are kept
        sim.show(name=f"game{n}.exe")
        sim.orch._users["kevin"].closed.append({"at": f"2026-09-28T16:0{n}:00", "what": f"game{n}.exe", "reason": "x"})
    assert len(sim.orch._users["kevin"].closed) == 5


def test_the_lines_of_why_was_it_closed():
    lines = closed_menu_items([
        {"at": "2026-09-28T15:01:05", "what": "youtube.com", "reason": "Your daily time for YouTube (1 min) is used up."},
        {"at": "2026-09-28T16:42:00", "what": "game.exe", "reason": "Focus mode is on."},
    ])
    assert lines == ["16:42  game.exe: Focus mode is on.",
                     "15:01  youtube.com: Your daily time for YouTube (1 min) is used up."]       # newest first
    assert closed_menu_items(None) == [] and closed_menu_items("x") == [] and closed_menu_items([1, None, {}]) == []
    assert closed_menu_items([{"what": "a&b\x00.exe", "reason": 5, "at": 7}]) == ["a&&b .exe"]     # no accelerator, no control
    long = closed_menu_items([{"what": "x" * 500, "at": "2026-09-28T16:42:00"}])[0]
    assert len(long) <= 113 and long.endswith("...")
    assert len(closed_menu_items([{"what": str(n)} for n in range(20)])) == 5


def test_the_menu_in_parental_mode():
    assert menu_entries(False, [], False, False) == ["status"]
    assert menu_entries(False, [15], True, True, closed=True) == ["status", "time_request", "my_data", "closed", "quit"]
    assert menu_entries(False, [], True, False) == ["status", "my_data"]
    assert menu_entries(True, [15], True, False, closed=True) == ["my_data", "about"]     # workplace: nothing of limits
    labels = tray_labels({"status": " Hátralévő   idő ", "quit": "", "nonsense": "x", "closed": 5})
    assert labels["status"] == "Hátralévő idő" and labels["quit"] == TRAY_LABELS["quit"] and "nonsense" not in labels
    assert tray_labels(None) == TRAY_LABELS and tray_labels("x") == TRAY_LABELS


# -- one-time codes ------------------------------------------------------------------------------------------------------------

RFC_SECRET = base64.b32encode(b"12345678901234567890").decode()      # the test secret of RFC 6238


def test_the_codes_of_the_rfc():
    secret = totp.decode_secret(RFC_SECRET)
    # RFC 6238, appendix B (SHA-1): the last six digits of the eight given there
    for moment, code in ((59, "287082"), (1111111109, "081804"), (1111111111, "050471"), (1234567890, "005924"),
                         (2000000000, "279037"), (20000000000, "353130")):
        assert totp.code_at(secret, moment // 30) == code


def test_a_secret_as_it_is_typed():
    raw = totp.decode_secret(RFC_SECRET)
    assert totp.decode_secret(RFC_SECRET.lower()) == raw
    spaced = " ".join(RFC_SECRET[i:i + 4] for i in range(0, len(RFC_SECRET), 4))
    assert totp.decode_secret(spaced) == raw and totp.decode_secret(RFC_SECRET.replace("A", "a") + "====") == raw
    for bad in ("", "   ", "not base32!", "ABCDEFGH", "1" * 32):
        with pytest.raises(ValueError):
            totp.decode_secret(bad)
    fresh = totp.new_secret()
    assert len(fresh) == 32 and len(totp.decode_secret(fresh)) == 20 and fresh != totp.new_secret()
    uri = totp.otpauth_uri(fresh, "+30 min")
    assert uri.startswith("otpauth://totp/PC%20Mole:%2B30%20min?secret=" + fresh) and "period=30" in uri


def test_which_codes_are_taken():
    secret = totp.decode_secret(RFC_SECRET)
    now = 1_800_000_000.0
    step = int(now // 30)
    assert totp.matching_step(secret, totp.code_at(secret, step), now) == step
    assert totp.matching_step(secret, totp.code_at(secret, step - 4), now, 120) == step - 4      # two minutes old
    assert totp.matching_step(secret, totp.code_at(secret, step - 5), now, 120) is None          # older
    assert totp.matching_step(secret, totp.code_at(secret, step + 1), now) == step + 1           # the phone is a little ahead
    assert totp.matching_step(secret, totp.code_at(secret, step + 2), now) is None
    assert totp.matching_step(secret, "000000", now) in (None, *range(step - 4, step + 2))
    assert totp.clean_code(" 123 456 ") == "123456" and totp.clean_code("123-456") == "123456" and totp.clean_code(123456) == "123456"
    for bad in ("12345", "1234567", "12345a", "", None, True, 12.5, "１２３４５６"):
        assert totp.clean_code(bad) is None


CODES = BASE.replace("  users:", f"""  offline_codes:
    codes: {{15: "{base64.b32encode(b'fifteen-minutes-secret').decode().rstrip('=')}", 60: "{base64.b32encode(b'sixty-minutes-secret!').decode().rstrip('=')}"}}
  users:""")


def code_for(sim, minutes, back=0):
    secret = totp.decode_secret(sim.orch.cfg.time_limits.offline_codes.codes[minutes])
    return totp.code_at(secret, int(sim.orch._wall() // 30) - back)


def link(sim, user="kevin"):
    return sim.orch.my_data_links.issue(user)


def act(sim, action, token=None, **data):
    return sim.orch.api_my_action(token or link(sim), action, data)


def test_offline_codes_in_the_configuration():
    cfg = Config.from_dict(yaml.safe_load(CODES))
    codes = cfg.time_limits.offline_codes
    assert codes.enabled and list(codes.codes) == [15, 60] and codes.valid_seconds == 120
    assert not Config.from_dict(yaml.safe_load(BASE)).time_limits.offline_codes.enabled
    short = Config.from_dict({"time_limits": {"offline_codes": {30: RFC_SECRET}}}).time_limits.offline_codes
    assert short.codes == {30: RFC_SECRET}                              # the short form: minutes and secrets only


@pytest.mark.parametrize("raw, what", [
    ({"codes": {0: RFC_SECRET}}, "minutes"), ({"codes": {"soon": RFC_SECRET}}, "minutes"), ({"codes": {900: RFC_SECRET}}, "minutes"),
    ({"codes": {15: "short"}}, "secret"), ({"codes": {15: 12345}}, "text"), ({"codes": {15: RFC_SECRET, 30: RFC_SECRET.lower()}}, "share"),
    ({"codes": {15: RFC_SECRET}, "valid_seconds": 5}, "valid_seconds"), ("yes", "mapping"), ({"codes": [RFC_SECRET]}, "mapping"),
])
def test_offline_codes_that_cannot_be_used_are_refused_without_repeating_the_secret(raw, what):
    with pytest.raises(ConfigError) as error:
        Config.from_dict({"time_limits": {"offline_codes": raw}})
    assert what in str(error.value) and RFC_SECRET not in str(error.value) and RFC_SECRET.lower() not in str(error.value)


def test_a_code_gives_the_minutes_of_its_secret_once():
    sim = sim_for(CODES)
    sim.run(50 * 60)
    token = link(sim)
    code = code_for(sim, 15)
    assert act(sim, "code", token, code=code) == {"ok": True, "message": "You got 15 more minutes."}
    sim.run(5)
    assert sim.state()["bonus_minutes"] == 15 and "offline_code_used" in sim.events()
    assert act(sim, "code", token, code=code) == {"ok": False, "message": "That code was used already. Ask for a new one."}
    assert act(sim, "code", link(sim, "kevin"), code=code)["ok"] is False             # whoever types it
    assert act(sim, "code", token, code=f" {code_for(sim, 60)[:3]} {code_for(sim, 60)[3:]} ")["message"] == "You got 60 more minutes."
    sim.run(5)
    assert sim.state()["bonus_minutes"] == 75
    kinds = [(e["kind"], e["detail"], e["origin"]) for e in sim.orch.store.recent_events(10, user="kevin", kind="offline_code")]
    assert kinds == [("offline_code", "60 min", 'kevin on the "My time" page'), ("offline_code", "15 min", 'kevin on the "My time" page')]


def test_a_code_from_two_minutes_ago_is_taken_an_older_one_is_not():
    sim = sim_for(CODES)
    assert act(sim, "code", code=code_for(sim, 15, back=4))["ok"] is True
    assert act(sim, "code", code=code_for(sim, 15, back=6))["ok"] is False


def test_a_code_cannot_be_used_twice_across_midnight():
    sim = sim_for(CODES, start=datetime(2026, 9, 28, 23, 59, 30))
    code = code_for(sim, 15)
    assert act(sim, "code", code=code)["ok"] is True
    sim.run(45)                                                        # the next day, the code still within its two minutes
    assert sim.now.date() == date(2026, 9, 29)
    assert act(sim, "code", code=code) == {"ok": False, "message": "That code was used already. Ask for a new one."}


def test_wrong_codes_lock_the_user_out_for_a_while():
    sim = sim_for(CODES)
    token = link(sim)
    assert act(sim, "code", token, code="12345") == {"ok": False, "message": "A code has six digits."}
    for _ in range(5):
        assert act(sim, "code", token, code="000001")["message"] == "That code is not right (or no longer valid)."
    refused = act(sim, "code", token, code=code_for(sim, 15))                         # also a right one now
    assert refused["ok"] is False and refused["message"].startswith("Too many wrong codes")
    assert "offline_code_refused" in sim.events()
    sim.run(11 * 60)
    assert act(sim, "code", token, code=code_for(sim, 15))["ok"] is True
    assert sim.orch.store.recent_events(1, kind="offline_code_wrong")[0]["detail"] == "5 of 5"


def test_a_code_is_not_used_up_when_minutes_cannot_help():
    sim = sim_for(CODES.replace("daily_limit_minutes: 60", "daily_limit_minutes: 60\n      bedtime: '14:00'\n      wake_time: '07:00'"))
    code = code_for(sim, 15)
    assert act(sim, "code", code=code) == {"ok": False, "message": "More minutes would not help: it is bedtime."}
    assert sim.orch.timekeeper.local_bonus_seconds("kevin", sim.now.date()) == 0
    assert sim.command(action="extend_bedtime", user="kevin", minutes=120)["ok"]
    assert act(sim, "code", code=code)["ok"] is True                                  # the same code still works


def test_no_codes_without_the_setting_and_none_for_others():
    sim = sim_for(BASE)
    assert act(sim, "code", code="123456") == {"ok": False, "message": "Codes are not set up on this PC."}
    assert sim.orch.api_my_action("not a link", "code", {"code": "123456"}) is None
    assert sim.orch.api_my_action(link(sim, "dad"), "code", {"code": "123456"}) == {"ok": False, "message": "Not available."}
    assert act(sim, "delete_everything") == {"ok": False, "message": "Not available."}


# -- "My time" -----------------------------------------------------------------------------------------------------------------------

FULL = """
device: {name: TestPC}
telemetry: {interval_seconds: 0}
time_limits:
  time_requests: {options: [15, 30]}
  users:
    - name: kevin
      display_name: Kevin
      daily_limit_minutes: 60
      weekly_limit_minutes: 300
      bedtime: "21:00"
      wake_time: "07:00"
      allowed_hours: "08:00-20:00"
      rules:
        - {name: YouTube, sites: [youtube.com], daily_limit_minutes: 30, weekly_limit_minutes: 120}
        - {name: Games, apps: [game.exe], allowed_hours: "16:00-18:00"}
        - {name: TikTok, sites: [tiktok.com], blocked: true}
    - {name: dad, unlimited: true}
"""


def test_what_the_page_shows():
    sim = sim_for(FULL)
    sim.run(10 * 60)
    data = sim.orch.api_my_data(link(sim))
    assert data["kind"] == "time" and data["user"] == "kevin" and data["name"] == "Kevin" and data["device"] == "TestPC"
    assert data["status"] == "50 min left today" and data["state"] == "ok"
    assert (data["limit_minutes"], data["used_minutes"], data["remaining_minutes"]) == (60, 10.0, 50.0)
    assert (data["weekly_limit_minutes"], data["weekly_remaining_minutes"]) == (300, 290.0)
    assert data["request_options"] == [15, 30] and data["time_request"] is None and data["offline_codes"] is False
    rules = {r["name"]: r for r in data["rules"]}
    assert rules["YouTube"]["limit_minutes"] == 30 and rules["YouTube"]["weekly_remaining_minutes"] == 120.0
    assert rules["YouTube"]["state"] == "ok" and rules["YouTube"]["sites"] == ["youtube.com"]
    assert rules["Games"]["state"] == "outside_hours" and rules["Games"]["hours_today"] == "16:00-18:00"
    assert rules["TikTok"]["blocked"] is True and rules["TikTok"]["state"] == "blocked"
    schedule = data["schedule"]
    assert [(s["from"], s["to"], s["kind"]) for s in schedule["spans"]] == [
        ("00:00", "07:00", "bedtime"), ("07:00", "08:00", "hours"), ("08:00", "20:00", "open"),
        ("20:00", "21:00", "hours"), ("21:00", "24:00", "bedtime")]
    assert schedule["bedtime"] == "21:00" and schedule["time_ends_at"] == "2026-09-28T16:00"
    assert len(data["history"]) == 7 and data["history"][-1]["active_minutes"] == 10.0
    assert data["link_hours"] == 8 and data["closed"] == []
    json.dumps(data)                                                    # it goes out as JSON


def test_asking_for_more_time_from_the_page_is_the_request_of_the_tray():
    sim = sim_for(FULL)
    token = link(sim)
    assert act(sim, "request", token, minutes=30) == {"ok": True, "message": "You asked for 30 more minutes. Waiting for an answer."}
    sim.run(5)
    assert "time_requested" in sim.events() and sim.state()["time_request_minutes"] == 30
    assert sim.orch.api_my_data(token)["time_request"]["minutes"] == 30
    assert act(sim, "request", token, minutes=15) == {"ok": False, "message": "You have already asked. Please wait for the answer."}
    assert act(sim, "request", token, minutes=45)["ok"] is False        # not one of the amounts on offer
    assert act(sim, "request", token)["ok"] is False
    assert sim.command(action="time_request_answer", user="kevin", approve=True)["ok"]
    sim.run(5)
    assert sim.state()["bonus_minutes"] == 30 and sim.orch.api_my_data(token)["time_request"] is None


def test_the_tray_still_asks_the_same_way():
    sim = sim_for(FULL)
    sim.orch.on_agent_message(2, {"type": "time_request", "minutes": 15})
    sim.run(5)
    notes = [m["message"] for _s, m in sim.agents.messages("notify")]
    assert notes[-1] == "You asked for 15 more minutes. Waiting for an answer." and sim.state()["time_request_minutes"] == 15


def test_whose_page_it_is_is_decided_by_the_link():
    sim = sim_for(FULL)
    sim.login("dad", 3)
    sim.tick()
    assert sim.orch.api_my_data("nonsense") is None and sim.orch.api_my_data(None) is None
    assert sim.orch.api_my_data(link(sim, "dad")) is None               # nobody limits him: no page
    assert sim.orch.api_my_data(link(sim, "kevin"))["user"] == "kevin"
    off = sim_for(FULL.replace("  time_requests:", "  my_time: false\n  time_requests:"))
    assert off.orch.api_my_data(link(off)) is None
    assert off.orch.api_my_action(link(off), "request", {"minutes": 15}) == {"ok": False, "message": "Not available."}


def page_server(sim):
    server = my_data_server(sim.orch.cfg, sim.orch)
    server.cfg.port = 0
    server.start()
    sim.orch.my_data_server = server
    return server


def fetch(server, path, token=None, data=None, method=None):
    request = urllib.request.Request(f"http://127.0.0.1:{server.port}{path}", method=method or ("POST" if data is not None else "GET"),
                                     data=json.dumps(data).encode() if data is not None else None)
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, response.headers, response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, exc.read().decode("utf-8")


def test_the_page_server_end_to_end():
    sim = sim_for(CODES)
    server = page_server(sim)
    try:
        assert server.me_kind == "time" and server.me_only
        status, headers, text = fetch(server, "/me?t=whatever")
        assert status == 200 and "<title>My time</title>" in text and text == MY_TIME_PAGE
        assert "script-src 'sha256-" in headers["Content-Security-Policy"] and headers["X-Frame-Options"] == "DENY"
        # the tray asks, the agent gets the link
        sim.orch.on_agent_message(2, {"type": "my_data"})
        sim.tick()
        url = [m for _s, m in sim.agents.messages("my_data")][-1]["url"]
        assert url.startswith(f"http://127.0.0.1:{server.port}/me?t=")
        token = url.split("?t=")[1]
        assert tray(sim)["my_time"] is True
        status, _h, text = fetch(server, "/api/me", token)
        assert status == 200 and json.loads(text)["status"].endswith("left today")
        assert fetch(server, "/api/me")[0] == 401 and fetch(server, "/api/me", "nope")[0] == 401
        status, _h, text = fetch(server, "/api/me/request", token, {"minutes": 30})
        assert status == 200 and json.loads(text)["ok"] is True
        status, _h, text = fetch(server, "/api/me/code", token, {"code": code_for(sim, 15)})
        assert json.loads(text) == {"ok": True, "message": "You got 15 more minutes."}
        assert fetch(server, "/api/me/code", "nope", {"code": "123456"})[0] == 401
        assert fetch(server, "/api/me/code?token=" + token, None, {"code": "123456"})[0] == 401     # the link only in the header
        for path in ("/api/me/else", "/api/command", "/api/reload"):
            assert fetch(server, path, token, {})[0] == 404, path
        for path in ("/", "/api/status", "/api/users", "/api/config", "/api/users/kevin/export"):
            assert fetch(server, path, token)[0] == 404, path
        assert fetch(server, "/api/me", token, method="PUT")[0] == 404
        status, headers, text = fetch(server, "/api/me/export?format=csv&days=7", token)
        assert status == 200 and headers["Content-Type"].startswith("text/csv") and text.startswith("date,kind,name,minutes")
        assert 'filename="pcmole-kevin-' in headers["Content-Disposition"]
        assert fetch(server, "/api/me/export")[0] == 401
    finally:
        server.stop()


def test_who_gets_a_link_from_the_tray():
    sim = sim_for(FULL)
    sim.login("dad", 3)
    sim.tick()
    sim.orch.on_agent_message(2, {"type": "my_data"})
    sim.orch.on_agent_message(3, {"type": "my_data"})
    sim.tick()
    answers = dict(sim.agents.messages("my_data"))
    assert answers[2] == {"type": "my_data", "error": "The page cannot be opened right now; try again in a minute."}
    assert answers[3] == {"type": "my_data", "error": "There is no time limit for your account on this PC."}
    assert tray(sim)["my_time"] is False                                # the server is not running: not offered


def test_the_page_runs_in_the_right_mode_and_on_its_port():
    sim = sim_for(FULL)
    made = []

    class Page:
        def __init__(self, cfg):
            self.cfg = type("C", (), {"port": cfg.workplace.my_data_port if cfg.workplace_mode else cfg.time_limits.my_time_port})()
            self.me_kind = "activity" if cfg.workplace_mode else "time"
            self.port, self.stopped = self.cfg.port, False
            made.append(self)

        def start(self):
            pass

        def stop(self):
            self.stopped = True

    sim.orch.my_data_factory = Page
    sim.orch._wire_my_data(sim.orch.cfg, first=True)
    assert len(made) == 1 and made[0].me_kind == "time" and made[0].port == 47393
    sim.orch._wire_my_data(sim.orch.cfg)
    assert len(made) == 1                                               # nothing changed: left alone
    moved = Config.from_dict(yaml.safe_load(FULL.replace("  time_requests:", "  my_time_port: 47400\n  time_requests:")))
    sim.orch._wire_my_data(moved)
    assert made[0].stopped and made[1].port == 47400
    workplace = Config.from_dict(yaml.safe_load(FULL + "mode: workplace\n"))
    sim.orch._wire_my_data(workplace)
    assert made[1].stopped and made[2].me_kind == "activity"
    off = Config.from_dict(yaml.safe_load(FULL.replace("  time_requests:", "  my_time: false\n  time_requests:")))
    sim.orch._wire_my_data(off)
    assert made[2].stopped and sim.orch.my_data_server is None and len(made) == 3
    nobody = Config.from_dict(yaml.safe_load("time_limits: {users: [{name: dad, unlimited: true}]}"))
    sim.orch._wire_my_data(nobody)
    assert len(made) == 3                                               # nobody is limited: no page to serve


def test_the_port_of_the_page_must_be_its_own():
    # on the API's port the page is not served - a warning, not an error: a file from before the
    # page existed that uses its port for the API must keep loading
    clash = Config.from_dict({"api": {"port": 47393}})
    assert clash.time_limits.my_time is False and any("my_time_port" in w for w in clash.warnings)
    assert Config.from_dict({"time_limits": {"my_time_port": 47392}}).time_limits.my_time is False      # the API's default
    assert Config.from_dict({"time_limits": {"my_time_port": 47400}}).time_limits.my_time is True
    with pytest.raises(ConfigError):
        Config.from_dict({"time_limits": {"my_time_port": 0}})
    assert Config.from_dict({"time_limits": {"my_time_port": 47392, "my_time": False}}).time_limits.my_time is False


def test_both_pages_keep_what_a_page_of_this_kind_must():
    for page in (MY_PAGE, MY_TIME_PAGE):
        assert page.count("<script>") == 1 and "http://" not in page.split("<script>")[1] and "https://" not in page
        assert 'name="referrer" content="no-referrer"' in page and "history.replaceState" in page
        assert "innerHTML" in page and "esc(" in page and "eval(" not in page and "document.write" not in page


# -- the day as a schedule -----------------------------------------------------------------------------------------------------

def test_the_spans_of_a_day():
    kinds = lambda spans: [(s["from"], s["to"], s["kind"]) for s in spans]      # noqa: E731
    assert kinds(day_spans([], None)) == [("00:00", "24:00", "open")]
    assert kinds(day_spans([(480, 1200)], None)) == [("00:00", "08:00", "hours"), ("08:00", "20:00", "open"), ("20:00", "24:00", "hours")]
    assert kinds(day_spans([], [(420, 1260)])) == [("00:00", "07:00", "bedtime"), ("07:00", "21:00", "open"), ("21:00", "24:00", "bedtime")]
    # two windows, and a bedtime that runs past midnight (its tail is the morning's first span)
    assert kinds(day_spans([(480, 720), (840, 1200)], [(0, 60), (420, 1440)])) == [
        ("00:00", "01:00", "hours"), ("01:00", "07:00", "bedtime"), ("07:00", "08:00", "hours"), ("08:00", "12:00", "open"),
        ("12:00", "14:00", "hours"), ("14:00", "20:00", "open"), ("20:00", "24:00", "hours")]
    assert all(s["allowed"] == (s["kind"] == "open") for s in day_spans([(480, 1200)], [(420, 1260)]))
    assert kinds(day_spans([(0, 0)], None)) == [("00:00", "24:00", "hours")]      # "never"


def test_the_schedule_agrees_with_what_is_enforced_at_every_minute():
    sim = Sim(FULL, start=datetime(2026, 9, 28, 0, 0))
    tk = sim.orch.timekeeper
    schedule = day_schedule(tk, "kevin", sim.now)
    for minute in range(0, 1440, 7):
        now = datetime(2026, 9, 28, minute // 60, minute % 60)
        st = tk.status("kevin", now)
        span = next(s for s in schedule["spans"] if s["from_minute"] <= minute < s["to_minute"])
        closed_by = st.limiting_factor if st.limiting_factor in ("hours", "bedtime") else None
        # (the verdict names the hours first, the schedule bedtime first: closed is closed either way)
        assert span["allowed"] == (closed_by is None), (minute, span, st.limiting_factor)


def test_the_schedule_through_the_api():
    sim = sim_for(FULL, start=datetime(2026, 9, 28, 6, 50))
    data = sim.orch.api_schedule("kevin")
    assert data["managed"] is True and data["name"] == "Kevin" and data["date"] == "2026-09-28"
    assert data["allowed_now"] is False and data["limiting_factor"] in ("bedtime", "hours")
    assert data["next_open_at"] == "2026-09-28T08:00" and data["time_ends_at"] is None       # "why can he not log in at 6:50?"
    assert sim.orch.api_schedule("dad") == {"user": "dad", "managed": False, "spans": []}
    assert sim.orch.api_schedule("nobody") is None
    sim.jump_to(datetime(2026, 9, 28, 15, 0))
    assert sim.command(action="extend_bedtime", user="kevin", minutes=30)["ok"]
    sim.command(action="focus", user="kevin", minutes=45)
    sim.command(action="block", user="kevin", minutes=20)
    data = sim.orch.api_schedule("kevin")
    assert data["bedtime"] == "21:30" and data["bedtime_extension_minutes"] == 30
    assert data["spans"][-1] == {"from_minute": 1290, "to_minute": 1440, "kind": "bedtime", "from": "21:30", "to": "24:00", "allowed": False}
    assert data["focus"] == [{"from": "15:00", "to": "15:45", "from_minute": 900, "to_minute": 945, "source": "manual"}]
    assert data["paused"] is True and data["paused_until"] == "2026-09-28T15:20"
    json.dumps(data)


# -- export ---------------------------------------------------------------------------------------------------------------------------

def test_the_export_is_everything_that_is_recorded():
    sim = sim_for(FULL, show="chrome.exe")
    sim.show(name="chrome.exe", domain="khanacademy.org", url="https://khanacademy.org/", host="khanacademy.org")
    sim.run(10 * 60)
    sim.show(name="notepad.exe")
    sim.run(5 * 60)
    sim.orch.store.add_usage("kevin", date(2026, 9, 20), active=1200, gaming=600)
    sim.orch.store.add_app("kevin", date(2026, 9, 20), "game:roblox", 600)
    export = sim.orch.api_export("kevin", 30)
    assert (export["user"], export["from"], export["to"], export["mode"]) == ("kevin", "2026-08-30", "2026-09-28", "parental")
    days = {d["date"]: d for d in export["days"]}
    assert list(days) == ["2026-09-20", "2026-09-28"]                   # only days with something
    assert days["2026-09-20"] == {"date": "2026-09-20", "total_minutes": 20.0, "gaming_minutes": 10.0, "browsing_minutes": 0.0,
                                  "apps": {}, "games": {"roblox": 10.0}, "sites": {}}
    today = days["2026-09-28"]
    assert today["total_minutes"] == 15.0 and today["apps"] == {"chrome": 10.0, "notepad": 5.0}
    assert today["sites"] == {"khanacademy.org": 10.0} and today["browsing_minutes"] == 10.0
    assert sim.orch.api_export("nobody") is None
    assert sim.orch.api_export("kevin", "nonsense")["from"] == "2026-07-01"            # 90 days
    assert sim.orch.api_export("kevin", 10 ** 9)["from"] == "2026-07-01"               # ... and never more than is kept
    assert sim.orch.api_export("kevin", 0)["from"] == "2026-09-28"


def test_the_export_as_csv_is_safe_to_open_in_a_spreadsheet():
    export = {"user": "kevin", "from": "2026-09-28", "to": "2026-09-28", "days": [
        {"date": "2026-09-28", "total_minutes": 15.0, "gaming_minutes": 0.0, "browsing_minutes": 10.0,
         "apps": {"=cmd|' /c calc'!A0": 1.0, "notepad": 5.0, 'a "quoted", name': 2.0}, "games": {"+game": 1.0},
         "sites": {"-site.example": 1.0, "@x": 1.0}, "work": {"work": 7.0}}]}
    rows = list(csv.reader(io.StringIO(export_csv(export))))
    assert rows[0] == ["date", "kind", "name", "minutes"]
    assert rows[1:4] == [["2026-09-28", "total", "", "15.0"], ["2026-09-28", "gaming", "", "0.0"], ["2026-09-28", "browsing", "", "10.0"]]
    names = [row[2] for row in rows[4:]]
    assert names == ["'=cmd|' /c calc'!A0", "notepad", 'a "quoted", name', "'+game", "'-site.example", "'@x", "work"]
    assert not any(name[:1] in "=+-@" for name in names)
    assert export_csv({"days": []}) == "date,kind,name,minutes\r\n"


def test_the_export_through_the_main_api():
    from pcmole.api import ApiServer
    from pcmole.config import ApiConfig

    sim = sim_for(FULL)
    sim.run(600)
    server = ApiServer(ApiConfig(enabled=True, host="127.0.0.1", port=0, token="everyday-token-1"), sim.orch)
    server.start()
    try:
        status, _h, text = fetch(server, "/api/users/kevin/export?days=7", "everyday-token-1")
        assert status == 200 and json.loads(text)["days"][0]["total_minutes"] == 10.0
        status, headers, text = fetch(server, "/api/users/kevin/export?days=7&format=csv", "everyday-token-1")
        assert status == 200 and text.splitlines()[1] == "2026-09-28,total,,10.0"
        assert headers["Content-Disposition"] == 'attachment; filename="pcmole-kevin-2026-09-22-2026-09-28.csv"'
        assert fetch(server, "/api/users/nobody/export", "everyday-token-1")[0] == 404
        status, _h, text = fetch(server, "/api/users/kevin/schedule", "everyday-token-1")
        assert status == 200 and json.loads(text)["spans"][0]["kind"] == "bedtime"
        assert fetch(server, "/api/users/nobody/schedule", "everyday-token-1")[0] == 404
        assert fetch(server, "/api/me", "everyday-token-1")[0] == 404                   # the page is not on this server
    finally:
        server.stop()


def test_my_activity_can_be_downloaded_by_its_owner_only():
    sim = Sim(FULL + "mode: workplace\nworkplace: {work_apps: [notepad.exe], exclude_users: [dad]}\n")
    sim.login("kevin")
    sim.login("dad", 3)
    sim.show(name="notepad.exe")
    sim.run(600)
    export = sim.orch.api_my_export(link(sim, "kevin"), 7)
    assert export["mode"] == "workplace" and export["days"][0]["work"]["work"] == pytest.approx(10.0, abs=0.2)
    assert sim.orch.api_my_export(link(sim, "dad"), 7) is None          # not recorded: nothing to hand out
    assert sim.orch.api_my_export("nonsense", 7) is None
    assert sim.orch.api_my_data(link(sim, "kevin"))["kind"] == "activity"
