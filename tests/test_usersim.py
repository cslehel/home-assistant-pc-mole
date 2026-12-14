"""The PC Mole user simulator (tools/usersim): its pure helpers and its HTTP server, on any OS.

The Windows side (windows, input, screenshots, stand-in programs) is exercised by running it
(``usersim.py selftest --window``, and the ``smoke`` scenario against a real PC Mole)."""
from __future__ import annotations

import importlib.util
import json
import os
import struct
import sys
import threading
import time
import urllib.error
import urllib.request
import zlib
from datetime import datetime, timezone

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location("usersim", os.path.join(ROOT, "tools", "usersim", "usersim.py"))
usersim = importlib.util.module_from_spec(_spec)
sys.modules["usersim"] = usersim   # dataclasses look their module up
_spec.loader.exec_module(usersim)


# -- values and names ---------------------------------------------------------------------
def test_parse_value_and_kv():
    assert usersim.parse_value("5") == 5
    assert usersim.parse_value("true") is True
    assert usersim.parse_value('{"a": [1]}') == {"a": [1]}
    assert usersim.parse_value("notepad.exe") == "notepad.exe"
    assert usersim.parse_value("0123") == "0123"
    assert usersim.parse_kv(["name=Roblox.exe", "fullscreen=true", "title=a=b"]) == {
        "name": "Roblox.exe", "fullscreen": True, "title": "a=b"}
    with pytest.raises(usersim.UsageError):
        usersim.parse_kv(["smoke"])
    with pytest.raises(usersim.UsageError):
        usersim.parse_kv(["=x"])


@pytest.mark.parametrize("name, expected", [
    ("RobloxPlayerBeta.exe", "RobloxPlayerBeta.exe"), ("minecraft", "minecraft.exe"), ("vlc.EXE", "vlc.EXE"),
    ("Amazon Video.exe", "Amazon Video.exe"),
])
def test_valid_exe_name(name, expected):
    assert usersim.valid_exe_name(name) == expected


@pytest.mark.parametrize("name", ["", ".exe", "..\\evil.exe", "a/b.exe", "c:x.exe", "con.exe", "NUL", "a*.exe",
                                  "x" * 130, "tab\there.exe", ".hidden.exe"])
def test_invalid_exe_name(name):
    with pytest.raises(usersim.UsageError):
        usersim.valid_exe_name(name)


def test_safe_subdir():
    assert usersim.safe_subdir("") == ""
    assert usersim.safe_subdir("steamapps\\common\\Game") == os.path.join("steamapps", "common", "Game")
    assert usersim.safe_subdir("./a//b/") == os.path.join("a", "b")
    for bad in ("..", "a/../../b", "C:\\Windows", "a/b?", "a/b."):
        with pytest.raises(usersim.UsageError):
            usersim.safe_subdir(bad)


def test_check_url():
    assert usersim.check_url("youtube.com") == "https://youtube.com"
    assert usersim.check_url("http://x.org/p?q=1") == "http://x.org/p?q=1"
    for bad in ("", "javascript:alert(1)", "file:///C:/x", "ms-settings:"):
        with pytest.raises(usersim.UsageError):
            usersim.check_url(bad)
    assert usersim.check_url("localhost:8080/x") == "https://localhost:8080/x"
    assert usersim.url_host("https://Docs.Google.com/x") == "docs.google.com"


def test_exit_meaning():
    assert "PC Mole" in usersim.exit_meaning(15)
    assert "normally" in usersim.exit_meaning(0)
    assert usersim.exit_meaning(None) == "still running"
    assert "0xC000013A" in usersim.exit_meaning(0xC000013A)
    assert "log off" in usersim.exit_meaning(0x40010004)


def test_keys():
    assert usersim.parse_combo("ctrl+w") == [0x11, 0x57]
    assert usersim.parse_combo("Ctrl + Shift + T") == [0x11, 0x10, 0x54]
    assert usersim.parse_combo("f5") == [0x74]
    assert usersim.parse_combo("f24") == [0x87]
    assert usersim.parse_combo("win+d") == [0x5B, 0x44]
    assert usersim.key_code("0x7e") == 0x7E
    for bad in ("", "ctrl+nosuchkey", "f25", "0xzz"):
        with pytest.raises(usersim.UsageError):
            usersim.parse_combo(bad)


def test_browser_command():
    assert usersim.browser_command("edge", "e.exe", "https://a") == ["e.exe", "--new-window", "https://a"]
    assert usersim.browser_command("edge", "e.exe", "https://a", private=True) == ["e.exe", "--inprivate", "https://a"]
    assert usersim.browser_command("firefox", "f.exe", "https://a", private=True) == ["f.exe", "-private-window", "https://a"]
    assert usersim.browser_command("other", "x.exe", "https://a") == ["x.exe", "--new-window", "https://a"]
    assert usersim.browser_for_progid("MSEdgeHTM") == "edge"
    assert usersim.browser_for_progid("FirefoxURL-308046B0AF4A39CB") == "firefox"
    assert usersim.browser_for_progid("ChromeHTML") == "chrome"
    assert usersim.browser_for_progid("SomethingElse") is None


def test_page_core():
    zw = "\u200b"
    assert usersim.page_core(f"Example Domain and 1 more page - Profile 1 - Microsoft{zw} Edge") == "example domain"
    assert usersim.page_core("Example Domain and 3 more pages - Microsoft Edge") == "example domain"
    assert usersim.page_core("YouTube - Google Chrome") == "youtube"
    assert usersim.page_core("Example Domain \u2014 Mozilla Firefox") == "example domain"
    assert usersim.page_core("New tab - Profile 1 - Microsoft Edge") == ""
    assert usersim.page_core("") == ""


# -- events -------------------------------------------------------------------------------
def test_match_event():
    ev = {"kind": "process_exit", "id": "f1", "name": "Roblox.exe", "exit_code": 15, "text": ["OK", "5 minutes left"]}
    assert usersim.match_event(ev, {"kind": "process_exit", "id": "f1"})
    assert usersim.match_event(ev, {"name": "roblox.exe"})
    assert usersim.match_event(ev, {"kind": ["dialog", "process_exit"]})
    assert usersim.match_event(ev, {"text~": "minutes"})
    assert usersim.match_event(ev, {"text~": ["nope", "MINUTES"]})
    assert usersim.match_event(ev, {"exit_code>": 10, "exit_code<": 16})
    assert not usersim.match_event(ev, {"exit_code>": 15})
    assert not usersim.match_event(ev, {"id": "f2"})
    assert not usersim.match_event(ev, {"missing~": "x"})
    assert not usersim.match_event(ev, {"name>": 3})
    assert usersim.match_event(ev, {})


def test_event_log_persists_and_waits(tmp_path):
    path = str(tmp_path / "events.jsonl")
    log = usersim.EventLog(path)
    assert log.previous is None
    log.add("started", user="kid")
    ev = log.add("process_exit", id="f1", exit_code=15, kind="ignored", skipped=None)
    assert ev["kind"] == "process_exit" and "skipped" not in ev
    assert [e["seq"] for e in log.query(0)] == [1, 2]
    assert log.query(1, {"kind": "process_exit"})[0]["exit_code"] == 15

    def later():
        time.sleep(0.2)
        log.add("notification", title="PC Mole", text="5 minutes left")

    threading.Thread(target=later).start()
    hits = log.wait(2, {"kind": "notification", "text~": "minutes"}, timeout=5)
    assert hits and hits[0]["seq"] == 3
    assert log.wait(3, {"kind": "nothing"}, timeout=0.1) == []
    log.close()
    again = usersim.EventLog(path)   # a new run: the timeline goes on
    assert again.seq == 3
    assert "without stopping" in again.previous["ended"]
    again.add("stopped")
    again.close()
    third = usersim.EventLog(path)
    assert third.previous["ended"] == "stopped normally"
    assert third.add("started")["seq"] == 5
    third.close()


def test_input_as_pcmole_closes_a_window_is_not_taken_for_a_person(tmp_path):
    """ALIEN-17-R4: PC Mole's Ctrl+W on a blocked site was reported as somebody using the PC."""
    log = usersim.EventLog(str(tmp_path / "events.jsonl"))
    seq0, now = log.seq, time.time()
    log.add("human_input", count=1, first_t=now - 0.2, last_t=now - 0.1)   # the agent's Ctrl+W
    log.add("window_closed", id="b1", name="chrome.exe", by_simulator=False)
    log.add("human_input", count=3, first_t=now - 60, last_t=now - 50)     # somebody, a minute before
    log.add("window_closed", id="f2", name="probe.exe", by_simulator=True)  # the simulator's own close
    notes = []
    run = type("Run", (), {"note": staticmethod(notes.append)})()
    holder = type("Sim", (), {"events": log})()
    humans = usersim.Simulator._humans_besides_pcmole(holder, seq0, run)
    assert [e["count"] for e in humans] == [3]
    assert len(notes) == 1 and "chrome.exe" in notes[0] and "Ctrl+W" in notes[0]
    log.close()


def test_ctrl_w_that_pcmole_sends_again_is_not_taken_for_a_person():
    """ALIEN-17-R4, PC Mole 0.8.0: the first Ctrl+W left the tab open, the one PC Mole sent again closed it 6 s
    later - and the first was reported as somebody using the PC."""
    log = usersim.EventLog(None)
    now = time.time()
    run = usersim.ScenarioRun(type("Sim", (), {"events": log})(), "s1", "blocked_site", {})
    run.started = now - 30
    seq0 = log.seq
    log.add("human_input", count=2, first_t=now - 20, last_t=now - 19)    # somebody, before PC Mole began
    log.add("human_input", count=1, first_t=now - 6.0, last_t=now - 6.0)  # the first Ctrl+W: nothing closed
    log.add("human_input", count=1, first_t=now - 0.3, last_t=now - 0.3)  # the second one ...
    log.add("title_changed", id="b1", name="chrome.exe", new="WhatsApp - Google Chrome", page_changed=True)  # ... closed it
    run.data["pcmole_events"] = [{"ts": now - 6.1, "kind": "app_close", "detail": "chrome.exe (tab) rule=tiktok"},
                                 {"ts": now - 7.0, "kind": "usersim", "detail": "POST /scenario blocked_site"}]
    humans = usersim.Simulator._humans_besides_pcmole(type("Sim", (), {"events": log})(), seq0, run)
    assert [e["count"] for e in humans] == [2]
    assert sum("Ctrl+W" in n for n in run.notes) == 2 and any("'chrome.exe'" in n for n in run.notes)
    # a scenario that did not read PC Mole's event log: it is read now, for this user
    del run.data["pcmole_events"]
    asked = []

    class Pcmole:
        def request(self, method, path):
            asked.append(path)
            return 200, [{"ts": now - 6.1, "kind": "app_close", "detail": "chrome.exe (tab) rule=tiktok"}]

    sim = type("Sim", (), {"events": log, "pcmole": Pcmole(), "me": lambda self: ("kevin", {}, None)})()
    assert [e["count"] for e in usersim.Simulator._humans_besides_pcmole(sim, seq0, run)] == [2]
    assert len(asked) == 1 and "user=kevin" in asked[0]


def test_when_input_may_be_pcmoles_own():
    closes = [{"ts": 100.0, "detail": "chrome.exe (tab) rule=tiktok"}, {"ts": "soon"}, {"ts": True}, {}]
    assert usersim.pcmole_close_spans(closes, [90.0, 106.0, 120.0]) == [(99.0, 107.0, "chrome.exe")]
    assert usersim.pcmole_close_spans([{"ts": 100.0}], []) == [(99.0, 100.0 + usersim.PCMOLE_CLOSE_TRIES_S + 1.0,
                                                                "a window")]
    assert usersim._in_spans({"t": 5.0, "first_t": 99.5, "last_t": 106.5}, [(99.0, 107.0, "x")]) == (99.0, 107.0, "x")
    assert usersim._in_spans({"t": 5.0, "first_t": 98.0, "last_t": 100.0}, [(99.0, 107.0, "x")]) is None
    assert usersim._in_spans({"t": 100.0}, [(99.0, 107.0, "x")]) is not None   # without first_t / last_t


class _Jiggler:
    """What "activity" and its loop use of the simulator."""

    def __init__(self):
        self.stop_event, self._jiggle_wake = threading.Event(), threading.Event()
        self.jiggle, self.input_ok, self._nudged_at = None, None, float("-inf")
        self.events = usersim.EventLog(None)
        self.nudges: list = []

    def _nudge(self, style="mouse"):
        self.nudges.append(time.monotonic())
        return True

    def _input_refused(self):
        return "refused"


def test_activity_makes_no_second_input_at_once():
    """ALIEN-17-R4: "activity" made an input and woke its loop, which made another in the same tick of Windows'
    clock: the last-input time stayed as it was, and every scenario began with "Windows refused the input"."""
    assert usersim.jiggle_wait(float("-inf"), 5.0, 100.0) <= 0
    assert usersim.jiggle_wait(100.0, 5.0, 101.0) == pytest.approx(4.0)
    assert usersim.jiggle_wait(100.0, 5.0, 105.0) == 0
    sim = _Jiggler()
    loop = threading.Thread(target=usersim.Simulator._jiggle_loop, args=(sim,), daemon=True)
    loop.start()
    try:
        assert usersim.Simulator.act_activity(sim, {"mode": "active", "every": 1.0})["input_ok"] is True
        time.sleep(0.5)
        assert len(sim.nudges) == 1                     # the action's own: the loop waits its turn
        time.sleep(1.0)
        assert len(sim.nudges) == 2 and sim.nudges[1] - sim.nudges[0] >= 0.95
        assert sim.events.query(0, {"kind": "input"}) == []    # never "refused", then "taken" again
        usersim.Simulator.act_activity(sim, {"mode": "off"})
        time.sleep(0.3)
        count = len(sim.nudges)
        time.sleep(1.2)
        assert len(sim.nudges) == count                 # off: no input at all
    finally:
        sim.stop_event.set()
        sim._jiggle_wake.set()
        loop.join(5)


def test_ids_go_on_across_runs(tmp_path):
    """ALIEN-17-R4: the timeline goes on across runs, but ids began at 1 again - measure took the close of an
    earlier run's f4 for that of its own f4 ("closed after 2.8 s" of a program that stayed 185 s)."""
    events = [{"id": "f4"}, {"scenario": "s12"}, {"id": "b3"}, {"id": "x"}, {"id": "f²"}, {"id": 7}, {}, {"id": "f04x"}]
    assert usersim.highest_id(events) == 12
    assert usersim.highest_id([]) == 0
    path = str(tmp_path / "events.jsonl")
    log = usersim.EventLog(path)
    log.add("launched", id="f4", name="usersim-probe.exe")
    log.add("scenario_start", scenario="s5", name="smoke")
    log.close()
    again = usersim.EventLog(path)
    assert usersim.highest_id(again.query(0)) == 5    # the next run's first id is f6
    again.close()


def test_why_a_program_did_not_get_the_front(monkeypatch):
    """ALIEN-17-R4, Hydra's second seat: the Alienware on-screen display kept the front without running as
    administrator, and why_not_focused said nothing."""
    monkeypatch.setattr(usersim, "focus_window", lambda hwnd: False)
    monkeypatch.setattr(usersim, "front_blocker", lambda: None)
    monkeypatch.setattr(usersim, "foreground_window", lambda: 590998)
    monkeypatch.setattr(usersim, "window_info", lambda hwnd: {"hwnd": hwnd, "exe": "AlienwareOn-ScreenDisplay.exe",
                                                              "title": ""})
    result = usersim.focus_result(132286)
    assert result["focused"] is False and "AlienwareOn-ScreenDisplay.exe (no title) in front" in result["why_not_focused"]
    monkeypatch.setattr(usersim, "window_info", lambda hwnd: {"hwnd": 0})
    assert usersim.focus_result(132286)["why_not_focused"] == "no window is in front"
    monkeypatch.setattr(usersim, "front_blocker", lambda: "runs as administrator")
    assert usersim.focus_result(1) == {"focused": False, "why_not_focused": "runs as administrator"}
    monkeypatch.setattr(usersim, "focus_window", lambda hwnd: True)
    assert usersim.focus_result(1) == {"focused": True}


def test_a_silent_seat():
    assert usersim.seat_silent({"muted": True, "volume": 40}) == "this seat is muted"
    assert usersim.seat_silent({"muted": False, "volume": 0}) == "this seat's volume is 0"
    for heard in ({"muted": False, "volume": 5}, {}, None, {"muted": None, "volume": None}, {"volume": False}):
        assert usersim.seat_silent(heard) is None, heard


class _Browsing:
    """A seat whose browser does not open: what blocked_site does before it opens the page."""

    def __init__(self):
        self.events = usersim.EventLog(None)
        self.calls: list = []

    def me(self):
        return "kevin", {}, None

    def do(self, name, params):
        self.calls.append(name)
        return {"ok": False, "error": "not installed here"} if name == "open_url" else {"ok": True}


@pytest.mark.parametrize("browser, before", [("chrome", True), ("edge", True), ("firefox", False),
                                             (r"C:\Program Files\Mozilla Firefox\firefox.exe", False)])
def test_shift_goes_down_before_the_page_opens(browser, before):
    """ALIEN-17-R4: PC Mole closed the page 0.25 s before Shift went down. Firefox opens its Troubleshoot Mode
    when Shift is held as it starts: there Shift waits for the window."""
    sim = _Browsing()
    run = usersim.ScenarioRun(sim, "s1", "blocked_site", {})
    usersim.SCENARIOS["blocked_site"][0](sim, run, {"url": "https://www.tiktok.com/", "browser": browser,
                                                    "hold_shift": True})
    assert sim.calls == (["activity", "hold_key", "open_url", "release_keys"] if before
                         else ["activity", "open_url", "release_keys"])
    assert [(c["check"], c["result"]) for c in run.checks] == [("the page opened", "FAIL")]


def _shift_verdict(acted: float, ev_kind, closes, pressed: bool = True, logged: bool = True) -> list:
    """The checks of blocked_site with Shift held: PC Mole began closing ``acted`` s after Shift went down."""
    log = usersim.EventLog(None)
    sim = type("Sim", (), {"events": log})()
    run = usersim.ScenarioRun(sim, "s1", "blocked_site", {})
    seq0 = log.seq
    down = log.add("key_down", key="shift", vk=16) if pressed else {"t": time.time()}
    run.started = down["t"] - 3.0
    if logged:
        run.data["pcmole_events"] = [{"ts": down["t"] + acted + i, "kind": kind, "detail": detail}
                                     for i, (kind, detail) in enumerate(closes)]
        # the close of the run just before (PC Mole's log is read from 2 s before this one began) is not this one's
        run.data["pcmole_events"].append({"ts": run.started - 1.5, "kind": "app_close", "detail": "chrome.exe (tab) rule=x"})
    fields = {"session": {"change": "lock"}, "title_changed": {"new": "WhatsApp - Google Chrome", "page_changed": True}}
    ev = log.add(ev_kind, id="b1", **fields.get(ev_kind, {})) if ev_kind else None
    usersim._check_held_shift(sim, run, seq0, ev)
    return [c["result"] for c in run.checks]


def test_what_pcmole_does_with_shift_held():
    tab = ("app_close", "chrome.exe (tab) rule=tiktok")
    process = ("app_close", "chrome.exe (process) rule=tiktok")
    failed = ("app_close_failed", "chrome.exe rule=tiktok")
    assert _shift_verdict(-0.25, "title_changed", [tab]) == ["skip"]               # the laptop's run: no test of it
    assert _shift_verdict(0.5, "window_closed", [tab, process]) == ["pass", "pass"]  # the browser, not the tab
    assert _shift_verdict(0.5, "session", [tab, process, failed]) == ["pass", "pass"]  # or the seat locked
    assert _shift_verdict(0.5, "window_closed", [tab, failed]) == ["pass", "pass"]
    assert _shift_verdict(0.5, "window_closed", [tab]) == ["pass", "FAIL"]        # Ctrl+Shift+W: every tab
    # a tab went and the window stayed: the browser did not see Shift either (a Hydra seat), no test of PC Mole
    assert _shift_verdict(0.5, "title_changed", [tab]) == ["pass", "skip"]
    assert _shift_verdict(0.5, None, [tab]) == ["pass"]                           # nothing closed: said elsewhere
    assert _shift_verdict(0.5, "window_closed", [tab], logged=False) == ["pass", "skip"]
    assert _shift_verdict(0.5, "window_closed", [tab], pressed=False) == ["FAIL"]


def test_no_new_message_within_pcmoles_30_seconds_is_not_a_warning(tmp_path):
    """PC Mole shows the same rule's message at most every 30 s: a site opened again right after
    gets closed without one (ALIEN-17-R4: 3 of 4 runs in a row warned)."""
    log = usersim.EventLog(str(tmp_path / "events.jsonl"))
    log.add("notification", title="TikTok: not allowed now", text="tiktok.com is not allowed.")
    seq0, t0 = log.seq, time.time() + 1
    checks = []

    class Run:
        data: dict = {}

        def check(self, name, ok, detail="", severity="error"):
            checks.append((name, ok, detail))

        def sleep(self, seconds):
            pass

    sim = type("Sim", (), {"events": log})()
    assert usersim._user_feedback(sim, Run(), seq0, True, wait=0, t0=t0) == []
    assert checks[-1][1] is None and "every 30 s" in checks[-1][2]
    assert usersim._user_feedback(sim, Run(), seq0, True, wait=0, t0=t0 + 60) == []   # long before: a warning
    assert checks[-1][1] is False
    log.close()


def test_event_log_rotates(tmp_path):
    path = str(tmp_path / "events.jsonl")
    log = usersim.EventLog(path, max_bytes=2000)
    for i in range(50):
        log.add("tick", n=i)
    log.close()
    assert os.path.exists(path + ".1")
    assert log.query(0)[-1]["n"] == 49


# -- figures ------------------------------------------------------------------------------
def test_find_markers():
    doc = {"users": {"kid": {"activity_details": {"title": "Salary usersimab12title.xlsx", "url": None},
                             "top_sites": {"example.com": 1.0}},
                     "usersimab12key": 1},
           "events": [{"detail": "nothing"}, {"detail": "https://example.com/USERSIMAB12path"}]}
    hits = usersim.find_markers(doc, ["usersimab12"])
    paths = sorted(h["path"] for h in hits)
    assert paths == ["$.events[1].detail", "$.users.kid.activity_details.title", "$.users.usersimab12key"]
    assert usersim.find_markers(None, ["x"]) == []
    assert usersim.find_markers({"a": "b"}, [""]) == []


def test_dig():
    d = {"a": {"b": [10, {"c": 3}]}, "top_apps": {"chrome.exe": 4}}
    assert usersim.dig(d, "a.b.1.c") == 3
    assert usersim.dig(d, ["top_apps", "chrome.exe"]) == 4
    assert usersim.dig(d, "a.x", "default") == "default"
    assert usersim.dig(None, "a") is None


def test_counters_and_expectations():
    before = usersim.counter_snapshot({"used_minutes": 10, "remaining_minutes": 50, "work_details": {"idle_minutes": 1},
                                       "top_apps": {}}, (("top_apps[x]", ["top_apps", "x"]),
                                                         ("top_apps[y]", ["top_apps", "y"])))
    after = usersim.counter_snapshot({"used_minutes": 12.1, "remaining_minutes": 47.9, "work_details": {"idle_minutes": 1},
                                      "top_apps": {"x": 2.0}, "managed": True},
                                     (("top_apps[x]", ["top_apps", "x"]), ("top_apps[y]", ["top_apps", "y"])))
    deltas = usersim.counter_deltas(before, after)
    assert deltas == {"used_minutes": 2.1, "remaining_minutes": -2.1, "work_details.idle_minutes": 0.0,
                      "top_apps[x]": 2.0}
    assert usersim.judge(deltas, "used_minutes", "all", 2.0, 0.5)[0] is True
    assert usersim.judge(deltas, "remaining_minutes", "-all", 2.0, 0.5)[0] is True
    assert usersim.judge(deltas, "work_details.idle_minutes", "none", 2.0, 0.5)[0] is True
    assert usersim.judge(deltas, "used_minutes", 5, 2.0, 0.5)[0] is False
    assert usersim.judge(deltas, "used_minutes+top_apps[x]", "4.1", 2.0, 0.1)[0] is True
    ok, text = usersim.judge(deltas, "work_minutes", "all", 2.0, 0.5)
    assert ok is None and "not in" in text
    assert usersim.judge(deltas, "used_minutes", "lots", 2.0, 0.5)[0] is None


def test_redact_and_brief():
    assert usersim.redact({"pcmole_token": "abc", "pin": "1234", "name": "x", "token": ""}) == {
        "pcmole_token": "***", "pin": "***", "name": "x", "token": ""}
    assert usersim.brief({"ok": True, "id": "f1", "other": 1}) == "ok=True, id='f1'"
    assert usersim.as_list("a, b,,c") == ["a", "b", "c"]
    assert usersim.as_list(None, ["x"]) == ["x"]


# -- media ------------------------------------------------------------------------------
def test_png_from_bgra():
    # 2 x 2: red, green / blue, white (BGRA)
    bgra = bytes([0, 0, 255, 255, 0, 255, 0, 255, 255, 0, 0, 255, 255, 255, 255, 255])
    png = usersim.png_from_bgra(2, 2, bgra)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    width, height, depth, colour = struct.unpack(">IIBB", png[16:26])
    assert (width, height, depth, colour) == (2, 2, 8, 2)
    idat = png.index(b"IDAT")
    size = struct.unpack(">I", png[idat - 4:idat])[0]
    raw = zlib.decompress(png[idat + 4:idat + 4 + size])
    assert raw == b"\x00\xff\x00\x00\x00\xff\x00" + b"\x00\x00\x00\xff\xff\xff\xff"
    with pytest.raises(ValueError):
        usersim.png_from_bgra(3, 3, bgra)


def test_tone_wav():
    wav = usersim.tone_wav(1.0, 440, 0.5, rate=8000)
    assert wav[:4] == b"RIFF" and wav[8:16] == b"WAVEfmt "
    data_len = struct.unpack("<I", wav[40:44])[0]
    assert data_len == len(wav) - 44 and data_len % 2 == 0
    samples = struct.unpack(f"<{data_len // 2}h", wav[44:])
    assert max(samples) <= 16384 and min(samples) >= -16384 and max(samples) > 15000
    assert max(usersim.tone_wav(0.5, 440, 0.0)[44:]) == 0   # silent at volume 0


def test_toast_text_and_filetime():
    payload = ('<toast bannerOnly="true"><visual><binding template="ToastImageAndText02"><image id="1" src="x.png"/>'
               '<text id="1">PC Mole</text><text id="2">5 minutes left</text></binding></visual></toast>').encode()
    assert usersim.toast_text(payload) == ["PC Mole", "5 minutes left"]
    assert usersim.toast_text(b"\xef\xbb\xbf" + payload) == ["PC Mole", "5 minutes left"]
    assert usersim.toast_text("not xml") == []
    assert usersim.toast_text(None) == []
    assert abs(usersim.filetime_to_epoch(134408352407387517) - 1796361640.7) < 1
    assert usersim.filetime_to_epoch(0) is None and usersim.filetime_to_epoch("x") is None


def test_notification_watcher_reads_new_toasts(tmp_path):
    import sqlite3

    db = tmp_path / "wpndatabase.db"
    con = sqlite3.connect(db)
    con.executescript("CREATE TABLE NotificationHandler (RecordId INTEGER PRIMARY KEY, PrimaryId TEXT);"
                      "CREATE TABLE Notification ([Order] INTEGER PRIMARY KEY, Id INTEGER, HandlerId INTEGER, Type TEXT,"
                      " Payload BLOB, ArrivalTime INTEGER);"
                      "INSERT INTO NotificationHandler VALUES (1, 'NotifyIconGeneratedAumid_1'), (2, 'Some.App');"
                      "INSERT INTO Notification VALUES (1, 100, 2, 'toast', '<toast><text>old</text></toast>', 0);")
    con.commit()
    watcher = usersim.NotificationWatcher(str(db))
    assert watcher.poll() == []    # what was there before is not news
    con.execute("INSERT INTO Notification VALUES (2, 101, 1, 'toast', '<toast><text>PC Mole</text><text>Time is up"
                "</text></toast>', 134408352407387517)")
    con.execute("INSERT INTO Notification VALUES (3, 102, 2, 'badge', '<badge/>', 0)")
    con.execute("DELETE FROM Notification WHERE Id = 100")
    con.commit()
    new = watcher.poll()
    assert [(n["id"], n["title"], n["text"], n["tray_balloon"]) for n in new] == [(101, "PC Mole", "Time is up", True)]
    con.execute("INSERT INTO Notification VALUES (4, 99, 2, 'toast', '<toast><text>a lower id</text></toast>', 0)")
    con.commit()
    assert [n["title"] for n in watcher.poll()] == ["a lower id"]   # ids are not assumed to grow
    assert watcher.poll() == []
    con.close()
    assert usersim.NotificationWatcher(str(tmp_path / "none.db")).poll() == []


def test_tick_within_knows_its_own_input():
    assert usersim.tick_within(1000, 990, 1010)
    assert usersim.tick_within(950, 1000, 1010)            # within the slack
    assert not usersim.tick_within(900, 1000, 1010)
    assert not usersim.tick_within(1200, 1000, 1010)
    assert usersim.tick_within(5, 0xFFFFFFF0, 10)          # GetTickCount wrapped around
    assert not usersim.tick_within(0x7FFFFFFF, 0xFFFFFFF0, 10)


# -- access -------------------------------------------------------------------------------
def test_ip_allowed():
    assert usersim.ip_allowed("127.0.0.1")
    assert usersim.ip_allowed("::1")
    assert usersim.ip_allowed("192.168.1.55")
    assert usersim.ip_allowed("10.0.0.2")
    assert usersim.ip_allowed("::ffff:192.168.1.55")
    assert not usersim.ip_allowed("8.8.8.8")
    assert not usersim.ip_allowed("not an ip")
    assert usersim.ip_allowed("192.168.1.55", ["192.168.1.55/32"])
    assert not usersim.ip_allowed("192.168.1.56", ["192.168.1.55"])
    assert usersim.ip_allowed("127.0.0.1", ["192.168.1.55"])


def test_bearer_ok():
    assert usersim.bearer_ok("Bearer abc", None, "abc")
    assert usersim.bearer_ok("bearer abc ", None, "abc")
    assert usersim.bearer_ok(None, "abc", "abc")
    assert not usersim.bearer_ok("Bearer abd", None, "abc")
    assert not usersim.bearer_ok(None, None, "abc")
    assert not usersim.bearer_ok("Bearer ", None, "")
    assert not usersim.bearer_ok("Basic abc", None, "abc")


def test_build_request():
    assert usersim.build_request("ping", []) == ("GET", "/ping", None)
    assert usersim.build_request("status", []) == ("GET", "/status", None)
    method, path, body = usersim.build_request("events", ["since=4", "kind=dialog,notification"])
    assert method == "GET" and path.startswith("/events?") and "since=4" in path and "kind=dialog%2Cnotification" in path
    assert usersim.build_request("scenario", ["smoke", "wait=true"]) == (
        "POST", "/scenario", {"scenario": "smoke", "name": "smoke", "wait": True})
    # a scenario with a name= of its own: the name is its parameter, the scenario is named by "scenario"
    assert usersim.build_request("scenario", ["blocked_app", "name=x.exe"]) == (
        "POST", "/scenario", {"scenario": "blocked_app", "name": "x.exe"})
    assert usersim.build_request("result", ["s1", "wait=30"]) == ("GET", "/scenario?id=s1&wait=30", None)
    assert usersim.build_request("cancel", ["s1"]) == ("POST", "/scenario/cancel", {"id": "s1"})
    assert usersim.build_request("do", ["fake_app", "name=x.exe"]) == ("POST", "/do", {"action": "fake_app", "name": "x.exe"})
    assert usersim.build_request("fake_app", ["name=x.exe", "fullscreen=true"]) == (
        "POST", "/do", {"action": "fake_app", "name": "x.exe", "fullscreen": True})
    for verb, args in (("scenario", []), ("scenario", ["a=b"]), ("do", []), ("result", [])):
        with pytest.raises(usersim.UsageError):
            usersim.build_request(verb, args)


def test_a_scenario_with_a_name_of_its_own_can_be_started():
    """blocked_app takes name=program.exe: "name" named the scenario too, so it could never be started."""
    started = []

    class Run:
        def to_dict(self):
            return {"ok": True}

    class Fake:
        def start_scenario(self, name, params):
            started.append((name, params))
            return Run()

    act = usersim.Simulator.act_scenario
    act(Fake(), {"scenario": "blocked_app", "name": "x.exe", "expect": "open", "wait": False})
    act(Fake(), {"name": "smoke", "wait_timeout": 5})                        # as clients before 1.2.1 send it
    act(Fake(), {"scenario": "smoke", "name": "smoke"})                       # as clients since 1.2.1 send it
    assert started == [("blocked_app", {"name": "x.exe", "expect": "open"}), ("smoke", {}), ("smoke", {"name": "smoke"})]
    with pytest.raises(usersim.UsageError):
        act(Fake(), {"wait": True})


def test_every_action_and_scenario_is_documented():
    assert {"status", "fake_app", "open_url", "wait_for", "kill_agent", "screenshot"} <= set(usersim.ACTIONS)
    assert {"smoke", "classify", "measure", "presence", "blocked_app", "blocked_site", "time_up", "tamper_agent",
            "security", "workplace_privacy", "multiseat", "pause", "my_time", "reports", "focus", "agent_required",
            "bounds", "delta_push", "soak", "sign_in_hours"} == set(usersim.SCENARIOS)
    for name, (_fn, doc, _logged) in usersim.ACTIONS.items():
        assert doc, name
    for name, (_fn, doc) in usersim.SCENARIOS.items():
        assert len(doc) > 40, name
    with open(os.path.join(ROOT, "tools", "usersim", "README.md"), encoding="utf-8") as fh:
        readme = fh.read()
    table = readme.split("## Scenarios")[1].split("## Recipes")[0]
    for name in usersim.SCENARIOS:                      # the README's table has a row for each
        assert f"| `{name}" in table, name


# -- what the scenarios for 0.8.0 work out -------------------------------------------------
def test_spans_of_a_day():
    def span(a, b, kind):
        return {"from_minute": a, "to_minute": b, "kind": kind, "allowed": kind == "open"}

    day = [span(0, 420, "bedtime"), span(420, 480, "hours"), span(480, 1200, "open"), span(1200, 1440, "bedtime")]
    assert usersim.spans_problem(day) is None
    assert usersim.span_at(day, 450)["kind"] == "hours" and usersim.span_at(day, 1439)["kind"] == "bedtime"
    assert usersim.span_at(day, 1440) is None and usersim.span_at(None, 5) is None
    assert usersim.spans_problem([]) == "no spans" and usersim.spans_problem(None) == "no spans"
    assert "a hole at minute 420" in usersim.spans_problem([day[0], day[2], day[3]])
    assert "an overlap at minute 480" in usersim.spans_problem([day[0], day[1], span(470, 1200, "open"), day[3]])
    assert "end at minute 1200" in usersim.spans_problem(day[:3])
    assert "unknown kind" in usersim.spans_problem([span(0, 1440, "nap")])
    assert "allowed=True" in usersim.spans_problem([dict(span(0, 1440, "bedtime"), allowed=True)])
    assert "empty span" in usersim.spans_problem([span(0, 0, "open")])
    assert "without minutes" in usersim.spans_problem([{"kind": "open"}])


# -- sign-in hours: what the scenario closes, puts back and reads from PC Mole's log ------------
def test_a_day_of_sign_in_hours_as_the_state_shows_it():
    assert usersim.day_windows("07:00-12:00, 13:00-24:00") == [(420, 720), (780, 1440)]
    assert usersim.day_windows(" 16:00-24:00,00:00-01:00 ") == [(0, 60), (960, 1440)]
    assert usersim.day_windows("any") == usersim.day_windows("ALL") == [(0, 1440)]
    assert usersim.day_windows("never") == []
    for bad in (None, "", "7-8", "07:00-07:00", "20:00-07:00", "07:00-25:00", "07:60-08:00", "noon-ish", 42):
        assert usersim.day_windows(bad) is None, bad
    for text in ("07:00-12:00, 13:00-24:00", "00:00-01:00", "never", "all"):
        assert usersim.windows_text(usersim.day_windows(text)) == text
    assert usersim.hhmm(0) == "00:00" and usersim.hhmm(845) == "14:05" and usersim.hhmm(1440) == "24:00"


WEEK = {"mon": "07:00-20:00", "tue": "07:00-20:00", "wed": "any", "thu": "never", "fri": "16:00-24:00",
        "sat": "00:00-01:00, 09:00-22:00", "sun": "any"}


def test_the_gap_the_scenario_closes():
    gap = usersim.sign_in_gap(WEEK, "mon", 842, 845)
    assert gap == {**WEEK, "wed": "all", "sun": "all", "mon": "07:00-14:02, 14:05-20:00"}
    assert usersim.sign_in_gap(WEEK, "wed", 0, 3)["wed"] == "00:03-24:00"
    assert usersim.sign_in_gap(WEEK, "wed", 1437, 1440)["wed"] == "00:00-23:57"
    assert usersim.sign_in_gap(WEEK, "mon", 1195, 1205)["mon"] == "07:00-19:55"     # past the end: cut to it
    assert usersim.sign_in_gap(WEEK, "mon", 400, 403) is None       # not open then: nothing to close
    assert usersim.sign_in_gap(WEEK, "mon", 1200, 1203) is None
    assert usersim.sign_in_gap(WEEK, "thu", 600, 603) is None
    for bad in (None, {"mon": "07:00-20:00"}, {**WEEK, "tue": "soon"}):
        assert usersim.sign_in_gap(bad, "mon", 842, 845) is None
    assert usersim.sign_in_gap(WEEK, "funday", 842, 845) is None
    assert usersim.sign_in_gap(WEEK, "mon", 845, 845) is None and usersim.sign_in_gap(WEEK, "wed", 1438, 1441) is None


def test_the_gap_is_what_pc_mole_reads_and_never_wider():
    """What the scenario sends is read by the service as the same hours with the gap cut out: narrower
    every day (no parent PIN), and today closed from the end to the start again."""
    from pcmole.config import parse_sign_in_hours
    from pcmole.util import windows_cover

    before, _spans = parse_sign_in_hours(WEEK)
    gap = usersim.sign_in_gap(WEEK, "sat", 600, 610)
    after, _spans = parse_sign_in_hours(gap)
    assert all(windows_cover(before[d], after[d]) for d in range(7))
    assert after[5] == [(0, 60), (540, 600), (610, 1320)]
    assert {d: after[d] for d in range(7) if d != 5} == {d: before[d] for d in range(7) if d != 5}
    assert parse_sign_in_hours(usersim.sign_in_restore({"source": "Home Assistant", "schedule": WEEK}))[0] == before


def test_what_puts_the_sign_in_hours_back():
    assert usersim.sign_in_restore({"source": "config", "schedule": WEEK}) is None      # drop what was set
    assert usersim.sign_in_restore({"source": "Home Assistant", "schedule": WEEK}) == WEEK
    assert usersim.sign_in_restore({"source": "Home Assistant", "schedule": {**WEEK, "mon": "soon"}}) is None
    assert usersim.sign_in_restore({"source": "Home Assistant"}) is None and usersim.sign_in_restore(None) is None


def test_what_pc_mole_logged_about_the_sign_out():
    evs = [{"ts": 1000.0, "kind": "logoff", "detail": "used=60s limit=600 reason=hours (sign-in hours)"},
           {"ts": 1000.5, "kind": "time_up", "detail": "logoff (hours)"},
           {"ts": 990.0, "kind": "lock", "detail": "used=1s limit=600 reason=hours"},      # before: not this run's
           {"ts": 1001.0, "kind": "logoff", "detail": "used=1s limit=600 reason=daily"},  # another end: not counted
           {"ts": True, "kind": "lock"}, "junk", {"kind": "logoff"}]
    got = usersim.sign_in_verdict(evs, 995.0)
    assert got["signed_out"] is True and got["locked"] is False
    assert [e["detail"] for e in got["logoff"]] == ["used=60s limit=600 reason=hours (sign-in hours)"]
    assert [e["detail"] for e in got["time_up"]] == ["logoff (hours)"]
    locked = usersim.sign_in_verdict(evs, 980.0)
    assert locked["locked"] is True and locked["signed_out"] is True
    assert usersim.sign_in_verdict(None, 0) == {"signed_out": False, "locked": False, "logoff": [], "lock": [], "time_up": []}


def test_export_rows():
    export = {"days": [{"date": "2026-12-11", "total_minutes": 5}, {"date": "2026-12-12", "total_minutes": 7}]}
    assert usersim.export_day(export, "2026-12-12")["total_minutes"] == 7
    assert usersim.export_day(export, "2026-12-10") is None and usersim.export_day(None, "2026-12-12") is None
    assert usersim.csv_rows('date,kind,name,minutes\r\n2026-12-12,app,"a, b",1.5\r\n\r\n') == [
        ["date", "kind", "name", "minutes"], ["2026-12-12", "app", "a, b", "1.5"]]


def test_merging_partial_states():
    whole = {"type": "state", "pc": {"a": 1}, "users": {"kevin": {"app": "x"}, "anna": {"app": "y"}}}
    known = usersim.merge_state({}, whole)
    assert known == {"pc": {"a": 1}, "users": whole["users"]}
    known = usersim.merge_state(known, {"type": "state", "partial": True, "users": {"kevin": {"app": "z"}},
                                        "users_all": ["kevin", "anna"]})
    assert known["pc"] == {"a": 1} and known["users"] == {"kevin": {"app": "z"}, "anna": {"app": "y"}}
    known = usersim.merge_state(known, {"type": "state", "partial": True, "pc": {"a": 2}, "users": {}, "users_all": ["kevin"]})
    assert known == {"pc": {"a": 2}, "users": {"kevin": {"app": "z"}}}       # anna is gone
    assert usersim.merge_state(known, {"type": "state", "pc": {}, "users": {}}) == {"pc": {}, "users": {}}


def test_websocket_frames():
    frame = usersim.ws_frame(0x1, b"hello", mask=b"abcd")
    assert frame[:2] == bytes([0x81, 0x85]) and frame[2:6] == b"abcd"
    assert usersim.ws_parse(frame) == (True, 0x1, b"hello", len(frame))
    assert usersim.ws_parse(frame[:-1]) is None and usersim.ws_parse(b"") is None and usersim.ws_parse(b"\x81") is None
    for size in (125, 126, 65535, 65536):                               # the three ways a length is written
        body = bytes(range(256)) * (size // 256 + 1)
        body = body[:size]
        mine = usersim.ws_frame(0x2, body)
        assert usersim.ws_parse(mine + b"more") == (True, 0x2, body, len(mine))
        server = bytes([0x82]) + (bytes([size]) if size < 126 else bytes([126]) + struct.pack(">H", size)
                                  if size < 65536 else bytes([127]) + struct.pack(">Q", size)) + body
        assert usersim.ws_parse(server) == (True, 0x2, body, len(server))
        assert usersim.ws_parse(server[:5]) is None
    assert usersim.ws_parse(bytes([0x01, 0x02]) + b"ab") == (False, 0x1, b"ab", 4)      # not the last part
    assert usersim.ws_accept("dGhlIHNhbXBsZSBub25jZQ==") == "s3pPLMBiTxaQ9kYGzzhZRbK+xOo="     # RFC 6455


def test_versions_and_soak_phases():
    assert usersim.version_at_least("0.8.0", 0, 8) and usersim.version_at_least("0.10.1", 0, 8)
    assert usersim.version_at_least("1.0", 0, 8) and usersim.version_at_least("0.8rc1", 0, 8)
    assert not usersim.version_at_least("0.7.1", 0, 8) and not usersim.version_at_least(None, 0, 8)
    assert not usersim.version_at_least("dev", 0, 8) and not usersim.version_at_least("", 0, 8)
    assert usersim.soak_phase(0, 240, 0, 3) == (0, "use", 0) and usersim.soak_phase(250, 240, 0, 3) == (1, "use", 1)
    assert usersim.soak_phase(239, 240, 60, 3) == (0, "use", 0) and usersim.soak_phase(241, 240, 60, 3) == (0, "rest", 0)
    assert usersim.soak_phase(300, 240, 60, 3) == (1, "use", 1) and usersim.soak_phase(900, 240, 60, 3) == (3, "use", 0)
    samples = [{"t": 0, "at": "a", "ticks": 5, "started": "s"}, {"t": 30, "at": "b", "ticks": 11, "started": "s"},
               {"t": 130, "at": "c", "ticks": 11, "started": "s"}, {"t": 160, "at": "d", "ticks": 3, "started": "later"}]
    assert usersim.stalls(samples, "ticks", 60) == [("b", "c", 11)]     # stood still; a restart is no stall
    assert usersim.stalls(samples, "ticks", 200) == [] and usersim.stalls([], "ticks", 60) == []


def test_a_secret_is_never_in_a_result():
    assert usersim.redact({"secret": "JBSWY3DP", "minutes": 2, "pin": "1234", "pcmole_token": "x"}) == {
        "secret": "***", "minutes": 2, "pin": "***", "pcmole_token": "***"}


# -- the HTTP server, with a stand-in for the simulator -------------------------------------
class _FakeSim:
    def __init__(self):
        self.calls = []
        self.scenarios = {}
        self.pcmole = self

    def do(self, name, params):
        self.calls.append((name, dict(params)))
        return {"ok": True, "action": name, "params": params}

    def request(self, method, path, body=None):
        self.calls.append(("pcmole", method, path, body))
        return 200, {"ok": True, "path": path}


@pytest.fixture()
def server():
    sim = _FakeSim()
    srv = usersim.bind_server(usersim.make_handler(sim, "s3cret", None), "127.0.0.1", 0, tries=1)
    thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        yield sim, f"http://127.0.0.1:{srv.server_address[1]}"
    finally:
        srv.shutdown()
        srv.server_close()


def _call(url, method="GET", body=None, token="s3cret"):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    data = json.dumps(body).encode() if body is not None else None
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def test_server_needs_the_token(server):
    sim, url = server
    assert _call(url + "/ping", token=None)[0] == 200
    assert _call(url + "/status", token=None)[0] == 401
    assert _call(url + "/status", token="wrong")[0] == 401
    assert _call(url + "/do", "POST", {"action": "lock"}, token=None)[0] == 401
    assert _call(url + "/status?token=s3cret", token=None)[0] == 200     # a GET may carry it in the query
    assert _call(url + "/do?token=s3cret", "POST", {"action": "lock"}, token=None)[0] == 401   # a POST may not
    assert not any(c[0] == "lock" for c in sim.calls)


def test_server_routes(server):
    sim, url = server
    status, body = _call(url + "/do", "POST", {"action": "fake_app", "name": "x.exe", "fullscreen": True})
    assert status == 200 and sim.calls[-1] == ("fake_app", {"name": "x.exe", "fullscreen": True})
    _call(url + "/do/wait_for?kind=process_exit&timeout=5")
    assert sim.calls[-1] == ("wait_for", {"kind": "process_exit", "timeout": 5})
    _call(url + "/events?since=3&kind=dialog")
    assert sim.calls[-1] == ("events", {"since": 3, "kind": "dialog"})
    _call(url + "/scenario", "POST", {"name": "smoke", "wait": True})
    assert sim.calls[-1] == ("scenario", {"name": "smoke", "wait": True})
    _call(url + "/scenario?id=s1")
    assert sim.calls[-1] == ("scenario_result", {"id": "s1"})
    status, body = _call(url + "/pcmole/api/users?n=5")
    assert status == 200 and body["status"] == 200 and sim.calls[-1] == ("pcmole", "GET", "/api/users?n=5", None)
    assert _call(url + "/do", "POST", {})[0] == 400
    assert _call(url + "/nothing")[0] == 404


def test_server_refuses_bad_bodies(server):
    _sim, url = server
    req = urllib.request.Request(url + "/do", data=b"not json", method="POST",
                                 headers={"Authorization": "Bearer s3cret", "Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with pytest.raises(urllib.error.HTTPError) as err:
        opener.open(req, timeout=10)
    assert err.value.code == 400
    assert _call(url + "/do", "POST", [1, 2])[0] == 400


def test_server_refuses_other_networks():
    sim = _FakeSim()
    srv = usersim.bind_server(usersim.make_handler(sim, "s3cret", ["10.9.9.9/32"]), "127.0.0.1", 0, tries=1)
    handler = srv.RequestHandlerClass
    assert handler is not None
    srv.server_close()
    assert usersim.ip_allowed("127.0.0.1", ["10.9.9.9/32"])          # this PC always
    assert not usersim.ip_allowed("192.168.1.20", ["10.9.9.9/32"])   # the rest only when allowed


def test_cli_without_windows_says_so(monkeypatch, capsys):
    monkeypatch.setattr(usersim, "IS_WIN", False)
    assert usersim.main(["serve"]) == 2
    assert "Windows" in capsys.readouterr().err
    assert usersim.main(["version"]) == 0
    assert usersim.VERSION in capsys.readouterr().out
    assert usersim.main(["nonsense"]) == 2


# -- PC Mole's relay ------------------------------------------------------------------------
def test_tcp_owner_and_relay_url():
    rows = [("127.0.0.1", 47400, "127.0.0.1", 50123, 900), ("127.0.0.1", 50123, "127.0.0.1", 47400, 5996)]
    assert usersim.tcp_owner(rows, ("127.0.0.1", 50123), ("127.0.0.1", 47400)) == 5996
    assert usersim.tcp_owner(rows, ("127.0.0.1", 47400), ("127.0.0.1", 50123)) == 900
    assert usersim.tcp_owner(rows, ("127.0.0.1", 1), ("127.0.0.1", 47400)) is None
    assert usersim.relay_url("https://127.0.0.1:47392", "192.168.1.56", "Luca") == \
        "https://192.168.1.56:47392/api/usersim/luca"
    assert usersim.relay_url("http://127.0.0.1:8080", None, "anna b") == "http://127.0.0.1:8080/api/usersim/anna%20b"
    assert usersim.relay_url(None, "192.168.1.56", "luca") is None


def test_server_takes_the_relay_without_a_token():
    sim = _FakeSim()
    asked = []

    def relay(ip, port, server_port):
        asked.append((ip, server_port))
        return relay.answer

    relay.answer = True
    srv = usersim.bind_server(usersim.make_handler(sim, "s3cret", None, relay), "127.0.0.1", 0, tries=1)
    thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        assert _call(url + "/status", token=None)[0] == 200
        assert asked[-1] == ("127.0.0.1", srv.server_address[1])
        relay.answer = False
        assert _call(url + "/status", token=None)[0] == 401
        assert _call(url + "/status")[0] == 200            # the token works whatever the relay says
        n = len(asked)
        assert _call(url + "/status")[0] == 200
        assert len(asked) == n                             # and the relay is not even asked then
    finally:
        srv.shutdown()
        srv.server_close()


def test_rank_ipv4s_puts_the_home_network_first():
    assert usersim.rank_ipv4s(["10.0.10.2", "192.168.1.55", "172.20.0.1"], "172.20.0.1") == [
        "192.168.1.55", "172.20.0.1", "10.0.10.2"]
    assert usersim.rank_ipv4s(["192.168.229.1", "192.168.1.55", "10.0.10.2"], "10.0.10.2")[0] == "192.168.1.55"
    assert usersim.rank_ipv4s(["10.0.0.5", "10.0.0.5"], None) == ["10.0.0.5"]
    assert usersim.rank_ipv4s([], None) == []


def _closed_reason_checks(closed: list, what: str, browser: str = "", since=None) -> tuple:
    """The check _check_closed_reason makes on a state whose activity_details.closed is ``closed``."""
    payload = {"activity_details": {"closed": closed}}
    sim = type("Sim", (), {"me": lambda self: ("kevin", payload, None), "events": usersim.EventLog(None)})()
    run = usersim.ScenarioRun(sim, "s1", "focus", {})
    usersim._check_closed_reason(sim, run, what, browser=browser, since=since)
    (check,) = run.checks
    return check["result"], check["detail"], run.data["closed_entry"]


def test_a_page_closed_before_its_address_was_read_is_found_under_the_browser():
    """ALIEN-17-R4 with 0.9.1: focus mode closed en.wikipedia.org 2 s after it opened, before PC Mole had its
    address; the state named the browser, and the check warned that there was no entry for the site."""
    opened = 1797258970.0     # 2026-12-14 16:36:10 +02:00
    at = datetime.fromtimestamp(opened + 2, timezone.utc).astimezone().isoformat(timespec="seconds")
    earlier = datetime.fromtimestamp(opened - 60, timezone.utc).astimezone().isoformat(timespec="seconds")
    page = {"at": at, "what": "chrome.exe", "reason": "Focus mode is on - this page is not allowed right now.",
            "rule": "focus", "source": "focus", "tab": True}
    result, detail, entry = _closed_reason_checks([page], "en.wikipedia.org", browser="chrome.exe", since=opened)
    assert result == "pass" and entry == page and "before it read its address" in detail
    # without the browser and the time, as before: no entry for the site
    assert _closed_reason_checks([page], "en.wikipedia.org")[0] == "warn"
    # a close of that browser from before the page opened is another one's
    assert _closed_reason_checks([dict(page, at=earlier)], "en.wikipedia.org", "chrome.exe", opened)[0] == "warn"
    # ... and so is the whole program closed, not a tab
    assert _closed_reason_checks([dict(page, tab=False)], "en.wikipedia.org", "chrome.exe", opened)[0] == "warn"
    # the site's own entry comes first
    site = dict(page, what="en.wikipedia.org")
    result, detail, entry = _closed_reason_checks([site, page], "en.wikipedia.org", "chrome.exe", opened)
    assert result == "pass" and entry == site and "before it read" not in detail
