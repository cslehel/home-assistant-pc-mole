"""The user simulator's scenarios for what came with 0.8.0, run against the service itself: an
orchestrator on a simulated PC behind its real API server (and the real "My time" server), with
a stand-in for the simulator's seat.  What a scenario reads, sends and concludes is the real
thing; only the desktop is not (a program "in front" is what the seat's agent reports).

The scenarios wait in real time, so the simulated PC's clock follows the real one here.
"""
from __future__ import annotations

import base64
import os
import re
import shutil
import tempfile
import threading
import time
from datetime import datetime

import pytest

from pcmole import totp
from pcmole.api import ApiServer
from pcmole.config import ApiConfig
from pcmole.core import my_data_server
from pcmole.winsessions import multiseat_seat

from tests.test_review4_usecases import Sim, shell  # noqa: F401 - nothing here may reach the real PC
from tests.test_usersim import usersim

TOKEN = "everyday-token-1"
SECRET = base64.b32encode(b"fifteen-minutes-secret").decode().rstrip("=")
MONDAY_3PM = datetime(2026, 9, 28, 15, 0, 0)

BASE = """
device: {name: TestPC}
telemetry: {interval_seconds: 0}
time_limits:
  users:
    - name: kevin
      daily_limit_minutes: 600
      grace_seconds: 60
    - {name: dad, unlimited: true}
"""
FULL = """
device: {name: TestPC}
telemetry: {interval_seconds: 0}
time_limits:
  time_requests: {options: [15, 30]}
  offline_codes:
    codes: {15: "%s"}
  users:
    - name: kevin
      daily_limit_minutes: 600
      weekly_limit_minutes: 3000
      bedtime: "21:00"
      wake_time: "07:00"
      allowed_hours: "08:00-20:00"
      focus: {allow_apps: [notepad.exe], counts_toward_limit: true}
      rules:
        - {name: TikTok, sites: [tiktok.com], blocked: true}
    - {name: dad, unlimited: true}
""" % SECRET


class Seat:
    """What a scenario needs of the simulator, at a seat of a simulated PC."""

    me = usersim.Simulator.me
    poll_me = usersim.Simulator.poll_me
    pcmole_mode = usersim.Simulator.pcmole_mode
    finish_sign_in_hours = usersim.Simulator.finish_sign_in_hours
    _finish_sign_in_hours = usersim.Simulator._finish_sign_in_hours

    def __init__(self, pc: Sim, url: str, sid: int = 2, user: str = "kevin"):
        self.pc, self.session_id, self.user = pc, sid, user
        self.pcmole = usersim.PcmoleClient(url, TOKEN, timeout=5)
        self.events = usersim.EventLog(None)
        self.agent_pids, self.agent_name = {4242}, "pcmole-agent.exe"
        self.tracked: dict = {}
        self.front: dict = {}
        self._seen = 0
        self._n = 0
        self.dir = tempfile.mkdtemp(prefix="usersim-seat-")
        self.session_end_hooks: list = []
        self._ended = False

    def _check_agent(self) -> None:
        pass

    def do(self, name: str, params: dict) -> dict:
        if name == "fake_app":
            self._n += 1
            tid = f"f{self._n}"
            self.front[tid] = (params["name"], time.time())
            self.pc.show(self.session_id, name=params["name"], title=params.get("title", ""))
            return {"ok": True, "focused": True, "id": tid, "name": params["name"], "hwnd": 1000 + self._n, "pid": 100 + self.session_id}
        if name == "close":
            self.front.pop(params.get("id"), None)
            self.pc.show(self.session_id, name="explorer.exe")
            return {"ok": True}
        if name == "activity":
            self.pc.reports[self.session_id].idle_seconds = 0.0 if params.get("mode") == "active" else 600.0
            return {"ok": True}
        return {"ok": False, "error": f"this seat has no {name}"}

    def _session_ends(self) -> None:
        """Windows signs the session out: what the simulator's session window sees (on a thread of its own)."""
        self.events.add("session_ending", logoff=True, note="Windows asks whether the session may end")
        self.events.add("session_end", logoff=True, note="the session ends now")
        for hook in list(self.session_end_hooks):
            hook({"logoff": True})

    def after_tick(self) -> None:
        """What the seat's agent would do with what the service sent it, as the simulator sees it."""
        if not self._ended and self.session_id in self.pc.sessions.logged_off:
            self._ended = True
            threading.Thread(target=self._session_ends, daemon=True).start()
        new, self._seen = self.pc.agents.sent[self._seen:], len(self.pc.agents.sent)
        for sid, message in new:
            if sid != self.session_id:
                continue
            if message.get("type") == "close":
                for tid, (name, started) in list(self.front.items()):
                    if name.lower() == str(message.get("name", "")).lower():
                        del self.front[tid]
                        self.pc.show(sid, name="explorer.exe")
                        self.events.add("process_exit", id=tid, name=name, exit_code=15, meaning="ended by PC Mole",
                                        after_s=round(time.time() - started, 1), killed_by_pcmole=True)
            elif message.get("type") == "notify":
                self.events.add("notification", title=message.get("title"), text=message.get("message"), app="PC Mole")
            elif message.get("type") == "lock":
                self.events.add("session", change="lock")


class Pc:
    """A simulated PC that runs: its clock follows the real one (``speed`` times as fast)."""

    def __init__(self, text: str, start: datetime, speed: float = 1.0, page: bool = False, seat_of: str = ""):
        self.sim = Sim(text, start=start)
        self.sim.login("dad", 1)
        self.sim.login("kevin", 2)
        if seat_of:
            self.sim.sessions.sessions[-1].seat = seat_of
        self.sim.show(1, name="explorer.exe")
        self.sim.show(2, name="explorer.exe")
        self.api = ApiServer(ApiConfig(enabled=True, host="127.0.0.1", port=0, token=TOKEN), self.sim.orch)
        self.api.start()
        self.sim.orch.api = self.api          # state pushes go to the clients of the real server
        self.page = None
        if page:
            self.page = my_data_server(self.sim.orch.cfg, self.sim.orch)
            self.page.cfg.port = 0
            self.page.start()
            self.sim.orch.my_data_server = self.page
        self.seat = Seat(self.sim, f"http://127.0.0.1:{self.api.port}")
        self.speed = speed
        self.errors: list = []
        self._stop = threading.Event()
        self._began = time.monotonic()
        self.sim.tick()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.wait(0.1):
            try:
                self.sim.t = (time.monotonic() - self._began) * self.speed
                self.sim.tick()
                self.seat.after_tick()
            except Exception as exc:  # noqa: BLE001 - reported by the test
                self.errors.append(exc)
                return

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(5)
        for server in (self.api, self.page):
            if server is not None:
                server.stop()
        shutil.rmtree(self.seat.dir, ignore_errors=True)

    def scenario(self, scenario: str, /, **params) -> usersim.ScenarioRun:
        """(``scenario`` is positional only: blocked_app has a ``name`` of its own.)"""
        run = usersim.ScenarioRun(self.seat, "s1", scenario, params)
        usersim.SCENARIOS[scenario][0](self.seat, run, params)
        assert not self.errors, self.errors
        return run


@pytest.fixture()
def pc(request):
    made = []

    def make(text=BASE, start=MONDAY_3PM, **kw) -> Pc:
        made.append(Pc(text, start, **kw))
        return made[-1]

    yield make
    for one in made:
        one.stop()


def results(run) -> dict:
    return {c["check"]: c["result"] for c in run.checks}


def all_pass(run, but=()) -> dict:
    got = results(run)
    bad = {name: (result, next(c["detail"] for c in run.checks if c["check"] == name))
           for name, result in got.items() if result != "pass" and name not in but}
    assert not bad, bad
    return got


def test_the_schedule_and_the_export_agree_with_the_state(pc):
    one = pc(FULL)
    time.sleep(0.5)
    got = all_pass(one.scenario("reports", days=7), but=("today is in the export",))
    assert got["the spans cover the day, each open or closed for a reason"] == "pass"
    assert got["'allowed now' is what the state says"] == "pass"
    assert got["the schedule's figures are those of the state (limit, used, profile, paused)"] == "pass"
    assert got["the export as CSV: date, kind, name, minutes"] == "pass"
    assert "the export needs a token (workplace)" not in got


def test_the_schedule_of_somebody_without_limits(pc):
    one = pc(FULL)
    one.seat.session_id, one.seat.user = 1, "dad"
    got = all_pass(one.scenario("reports"), but=("today is in the export",))
    assert got["nothing closes the day of somebody without limits"] == "pass"


def test_minutes_through_the_api_are_bounded_and_put_back(pc):
    one = pc(BASE)
    got = all_pass(one.scenario("bounds"))
    assert len(got) == 8 and got["a pause of a thousand million minutes is refused"] == "pass"
    state = one.sim.orch.api_user("kevin")
    assert state["bonus_local_minutes"] == 0 and state["blocked"] is False and state["focus_active"] is False


def test_bounds_changes_nothing_when_the_pin_keeps_the_bonus(pc):
    one = pc(BASE.replace("  users:", "  parent_pin: '4711'\n  users:"))
    run = one.scenario("bounds")
    assert list(results(run).values()) == ["FAIL"] and "pin" in run.checks[0]["detail"].lower()
    assert one.sim.orch.api_user("kevin")["bonus_local_minutes"] == 0
    assert all_pass(one.scenario("bounds", pin="4711"))


@pytest.fixture()
def no_lan(monkeypatch):
    """(Trying the page on every address of this PC takes seconds per address on Windows.)"""
    monkeypatch.setattr(usersim, "local_ipv4s", lambda: [])


def test_the_my_time_page_and_a_code_from_the_secret(pc, no_lan):
    one = pc(FULL.replace('bedtime: "21:00"', 'bedtime: "23:59"').replace('allowed_hours: "08:00-20:00"', "warn_at_minutes: [5]")
             .replace('wake_time: "07:00"', 'wake_time: "00:01"'), start=datetime.now(), page=True)
    run = one.scenario("my_time", port=one.page.port, secret=SECRET)
    got = all_pass(run)
    assert got["PC Mole made a link to the page"] == "pass" and got["the link shows this user's figures"] == "pass"
    assert got["a code from the secret is taken"] == "pass" and run.data["code_minutes"] == 15
    assert got["the same code does not work a second time"] == "pass"
    assert got["the bonus of the code was taken back"] == "pass"
    assert one.sim.orch.api_user("kevin")["bonus_local_minutes"] == 0
    assert not re.search(r"t=[\w-]{8,}", str(run.to_dict()))             # the link is in no result
    assert SECRET not in str(run.to_dict()) and run.to_dict()["params"]["secret"] == "***"


def test_my_time_without_a_page_and_with_a_wrong_secret(pc, no_lan):
    off = pc(BASE)
    run = off.scenario("my_time", port=1)
    assert list(results(run).values()) == ["FAIL"] and "nothing answers" in run.checks[0]["detail"]
    one = pc(FULL, start=datetime.now().replace(hour=15, minute=0), page=True)
    run = one.scenario("my_time", port=one.page.port, secret=base64.b32encode(b"another-secret-entirely").decode())
    got = results(run)
    assert got["a code from the secret is taken"] == "FAIL" and "the minutes of the code were added to today" not in got
    assert one.sim.orch.api_user("kevin")["bonus_local_minutes"] == 0


def test_the_link_command_is_refused_like_the_tray(pc):
    one = pc(FULL, page=True)
    assert one.sim.command(action="my_page_link", user="dad") == {
        "ok": False, "error": "There is no time limit for your account on this PC."}
    assert one.sim.command(action="my_page_link", user="nobody")["error"] == "unknown user nobody"
    assert one.sim.command(action="my_page_link")["error"] == "user required"
    answer = one.sim.command(action="my_page_link", user="kevin")
    assert answer["ok"] and answer["url"].startswith(f"http://127.0.0.1:{one.page.port}/me?t=") and answer["hours"] == 8
    assert one.sim.orch.api_my_data(answer["url"].split("?t=")[1])["user"] == "kevin"
    assert one.sim.orch.store.recent_events(1, kind="my_page_link")[0]["user"] == "kevin"
    off = pc(BASE)                                                       # no server runs: no link
    assert off.sim.command(action="my_page_link", user="kevin") == {
        "ok": False, "error": "The page cannot be opened right now; try again in a minute."}


def test_a_pause_that_ends_by_itself(pc):
    one = pc(BASE, speed=10.0)                                           # a minute in six seconds
    run = one.scenario("pause", minutes=1)
    got = results(run)
    # (the scenario counts real seconds: on this fast clock the pause is over "too early" for it)
    early = "the pause ended by itself, at its time"
    assert got.pop(early) == "FAIL" and "after " in next(c["detail"] for c in run.checks if c["check"] == early)
    assert set(got.values()) == {"pass"}, run.checks
    assert got["the state says until when (pause_details)"] == "pass"
    assert got["the event log records the pause, and who asked for it (origin)"] == "pass"
    assert got["the event log says that it ended by itself"] == "pass"
    assert one.sim.orch.api_user("kevin")["blocked"] is False


def test_focus_mode_closes_what_is_not_allowed_and_says_why(pc):
    one = pc(FULL)
    run = one.scenario("focus", minutes=5, stay=3, timeout=20)
    got = all_pass(run, but=("a new tab costs the tab, not the browser",))
    assert got["usersim-game.exe (not allowed) is closed"] == "pass"
    assert got["the state says why it was closed (activity_details.closed)"] == "pass"
    assert run.data["closed_entry"]["source"] == "focus"
    assert got["notepad.exe (allowed) stays open"] == "pass"
    assert got["a new tab costs the tab, not the browser"] == "skip"
    assert got["focus mode ended again"] == "pass" and one.sim.orch.api_user("kevin")["focus_active"] is False


def _console_in_front_after_a_close(one, monkeypatch):
    """As on a real seat: when a program the scenario started is closed, the simulator's own console comes to the
    front - for a moment long enough for PC Mole to look at it."""
    monkeypatch.setattr(usersim, "own_exe_name", lambda: "pcmole-usersim.exe")
    plain_do = one.seat.do

    def do(name, params):
        res = plain_do(name, params)
        if name == "close":
            one.sim.show(one.seat.session_id, name="pcmole-usersim.exe", title=r"C:\Users\Kevin\pcmole-usersim.exe")
            time.sleep(1.0)
        return res

    monkeypatch.setattr(one.seat, "do", do)


def test_focus_mode_spares_the_simulator_itself(pc, monkeypatch):
    """ALIEN-17-R4: focus mode closed the simulator's own window when it came to the front between the steps -
    twice - and the run was lost."""
    one = pc(FULL)
    _console_in_front_after_a_close(one, monkeypatch)
    run = one.scenario("focus", minutes=5, stay=3, timeout=20)
    closes = [m for sid, m in one.sim.agents.sent if sid == 2 and m.get("type") == "close"]
    assert closes and all(m.get("name") != "pcmole-usersim.exe" for m in closes), closes
    assert results(run)["focus mode ended again"] == "pass"
    assert one.sim.orch.store.recent_events(5, kind="focus_start")[0]["user"] == "kevin"


def test_focus_mode_with_a_pin_and_none_given_says_what_it_could_not_allow(pc, monkeypatch):
    """An extra allow-list is a grant: with a parent PIN and no pin=, focus mode starts without it, and says so."""
    one = pc(FULL.replace("  users:", "  parent_pin: '4711'\n  users:", 1))
    _console_in_front_after_a_close(one, monkeypatch)
    run = one.scenario("focus", minutes=5, stay=3, timeout=20)
    assert results(run)["focus mode started for 5 min"] == "pass"
    assert any("without allowing the simulator (pcmole-usersim.exe)" in n for n in run.notes), run.notes


WINDOWS_SAYS = [{"id": 0, "station": "Services", "state": "disconnected", "user": ""},
                {"id": 1, "station": "Console", "state": "active", "user": "dad"},
                {"id": 2, "station": "", "state": "disconnected", "user": "kevin"}]
HYDRA_ON = {"flag": True, "flag_path": r"C:\Windows\hydra-armed.flag", "service_installed": True,
            "service_state": "running", "on": True}


def test_a_hydra_seat_as_windows_and_pc_mole_see_it(pc, monkeypatch):
    monkeypatch.setattr(usersim, "windows_sessions", lambda: [dict(s) for s in WINDOWS_SAYS])
    monkeypatch.setattr(usersim, "hydra_signs", lambda: dict(HYDRA_ON))
    one = pc(BASE, seat_of="hydra")
    run = one.scenario("multiseat", timeout=10, lock=True)
    got = all_pass(run)
    assert got["PC Mole found the same multiseat software"] == "pass"
    assert got["PC Mole marks it as the seat it is"] == "pass" and got["this seat has an agent that reports"] == "pass"
    assert got["session 1 (dad): PC Mole takes it for what Windows says"] == "pass"
    assert got["input at this seat makes this seat's session active"] == "pass"
    assert got["the seat was locked"] == "pass"
    assert run.data["pcmole"]["multiseat"] == "hydra" and run.data["hydra"]["on"] is True


def test_a_further_hydra_seat_that_windows_calls_the_console(pc, monkeypatch):
    """ALIEN-17-R4: from Hydra's second seat Windows named that seat's own session as the console's, and the
    scenario called it the first seat; a program started there did not get the front, and the check blamed
    one user at two seats (they were two)."""
    monkeypatch.setattr(usersim, "windows_sessions", lambda: [dict(s) for s in WINDOWS_SAYS])
    monkeypatch.setattr(usersim, "hydra_signs", lambda: dict(HYDRA_ON))
    monkeypatch.setattr(usersim, "IS_WIN", True)
    monkeypatch.setattr(usersim.w, "WTSGetActiveConsoleSessionId", lambda: 2, raising=False)
    one = pc(BASE, seat_of="hydra")
    plain_do = one.seat.do
    kept = "Windows left AlienwareOn-ScreenDisplay.exe (no title) in front; a person has to click the window once"

    def do(name, params):
        if name == "fake_app":
            return {"ok": True, "focused": False, "why_not_focused": kept, "id": "f1", "hwnd": 1001, "pid": 9}
        return plain_do(name, params)

    monkeypatch.setattr(one.seat, "do", do)
    run = one.scenario("multiseat", timeout=5)
    got = results(run)
    check = "PC Mole sees the program in front of this seat"
    assert got.pop(check) == "skip" and kept in next(c["detail"] for c in run.checks if c["check"] == check)
    assert set(got.values()) == {"pass"}, run.checks
    assert run.data["console_session"] == 2
    assert any(n.startswith("this is a further seat; PC Mole should take it for a hydra seat") for n in run.notes), run.notes


def test_measure_judges_its_own_program_only(pc, monkeypatch):
    """ALIEN-17-R4: the timeline of an earlier run had an f1 that closed after 2.8 s; measure took it for its own
    f1 and warned that the program closed while measured."""
    one = pc(BASE)
    one.seat.events.add("process_exit", id="f1", name="usersim-probe.exe", after_s=2.8, meaning="a run before")
    plain_do = one.seat.do

    def do(name, params):   # no window handle: nothing on this PC is brought to the front
        res = plain_do(name, params)
        return dict(res, hwnd=None) if name == "fake_app" else res

    monkeypatch.setattr(one.seat, "do", do)
    run = one.scenario("measure", seconds=10, app="usersim-homework.exe")
    got = results(run)
    assert "the program stayed open while measured" not in got, run.checks
    assert got["used_minutes all"] == "pass"


def test_a_hydra_seat_that_pc_mole_does_not_take_for_one(pc, monkeypatch):
    monkeypatch.setattr(usersim, "windows_sessions", lambda: [dict(s) for s in WINDOWS_SAYS])
    monkeypatch.setattr(usersim, "hydra_signs", lambda: dict(HYDRA_ON))
    one = pc(BASE)
    one.sim.sessions.sessions[-1].state = "disconnected"                 # what the service is left with without the detection
    time.sleep(0.5)
    got = results(one.scenario("multiseat", timeout=1))
    assert got["PC Mole found the same multiseat software"] == "FAIL"
    assert got["PC Mole takes this seat for one in use"] == "FAIL" and got["PC Mole marks it as the seat it is"] == "FAIL"


def test_an_ordinary_pc_is_no_multiseat_pc(pc, monkeypatch):
    monkeypatch.setattr(usersim, "windows_sessions", lambda: [dict(WINDOWS_SAYS[1], id=2, user="kevin")])
    monkeypatch.setattr(usersim, "hydra_signs", lambda: dict(HYDRA_ON, flag=False, service_state=None, on=False))
    one = pc(BASE)
    one.sim.sessions.sessions = [s for s in one.sim.sessions.sessions if s.session_id == 2]
    time.sleep(0.5)
    got = results(one.scenario("multiseat", timeout=10))
    assert got.pop("multiseat software is on, as far as this seat can tell") == "warn"
    assert set(got.values()) == {"pass"}, got


@pytest.mark.parametrize("state", ["active", "connected", "disconnected", "other"])
@pytest.mark.parametrize("station", ["", "Console", "Multiseat", "multiseat", "RDP-Tcp#3", "rdp-tcp#0", "31C5CE94259D4006A9E4#0"])
@pytest.mark.parametrize("hydra", [False, True])
def test_the_simulator_expects_the_seat_the_service_makes(state, station, hydra):
    assert usersim.expected_seat(state, station, hydra) == multiseat_seat(state, station, "auto", hydra)


def test_changes_only_as_home_assistant_asks_for_them(pc):
    one = pc(BASE)
    run = one.scenario("delta_push", seconds=10)
    got = all_pass(run)
    assert got["the first state is whole"] == "pass" and got["later states are partial"] == "pass"
    assert got["the user's part arrives when the program in front changes"] == "pass"
    assert got["the state put together from the parts is the one the API serves"] == "pass"
    assert len(run.data["pushes"]) > 10 and run.data["pushes"][0]["partial"] is False


def test_a_program_that_never_got_the_front_is_no_failure_of_the_push(pc, monkeypatch):
    """ALIEN-17-R4: Windows' "Open with" kept the front, the program never came forward - and delta_push failed
    "the user's part arrives when the program in front changes"."""
    one = pc(BASE)
    plain_do = one.seat.do

    def do(name, params):
        if name == "fake_app":   # started, but the front stayed where it was
            return {"ok": True, "focused": False, "id": "f9", "name": params["name"], "hwnd": 1009, "pid": 9}
        return plain_do(name, params)

    monkeypatch.setattr(one.seat, "do", do)
    monkeypatch.setattr(usersim, "window_info", lambda hwnd: {"hwnd": hwnd, "exe": "OpenWith.exe"})
    run = one.scenario("delta_push", seconds=10)
    got = results(run)
    check = "the user's part arrives when the program in front changes"
    assert got.pop(check) == "skip" and "OpenWith.exe" in next(c["detail"] for c in run.checks if c["check"] == check)
    assert set(got.values()) == {"pass"}, run.checks


def test_classify_judges_only_what_is_in_front(pc, monkeypatch):
    """ALIEN-17-R4: Windows' "Open with" took the front from the first program, and classify judged what PC Mole
    said of that window; a website whose browser did not open, and one with no expectation, gave no check."""
    one = pc(BASE)
    seat, plain_do = one.seat, one.seat.do
    front = {"hwnd": 0, "exe": "explorer.exe"}

    def do(name, params):
        res = plain_do(name, params)
        if name == "fake_app":
            front.update(hwnd=res["hwnd"], exe=params["name"])
        return res

    def foreground_window():
        if front["exe"] == "RobloxPlayerBeta.exe":   # by the time the simulator looks, "Open with" is in front
            one.sim.show(seat.session_id, name="OpenWith.exe")
            front.update(hwnd=1, exe="OpenWith.exe")
        return front["hwnd"]

    monkeypatch.setattr(seat, "do", do)
    monkeypatch.setattr(usersim, "foreground_window", foreground_window)
    monkeypatch.setattr(usersim, "window_info", lambda hwnd: {"hwnd": hwnd, "exe": front["exe"]})
    run = one.scenario("classify", seconds=2, items=[
        {"app": "RobloxPlayerBeta.exe", "title": "Roblox", "expect": "gaming", "why": "the games list"},
        {"app": "usersim-editor.exe", "title": "usersim editor", "expect": "app", "why": "an ordinary program"},
        {"app": "usersim-notes.exe", "title": "usersim notes", "why": "seen, nothing expected"},
        {"url": "https://en.wikipedia.org/wiki/Main_Page", "why": "a website"}])
    assert results(run) == {"RobloxPlayerBeta.exe: activity gaming (the games list)": "skip",
                            "usersim-editor.exe: activity app (an ordinary program)": "pass",
                            "usersim-notes.exe: seen by PC Mole": "pass",
                            "en.wikipedia.org: seen by PC Mole": "skip"}, run.checks
    detail = {c["check"]: c["detail"] for c in run.checks}
    assert "PC Mole saw it, then 'OpenWith.exe' was in front" in detail["RobloxPlayerBeta.exe: activity gaming (the games list)"]
    assert "this seat has no open_url" in detail["en.wikipedia.org: seen by PC Mole"]
    assert "app 'usersim-notes.exe'" in detail["usersim-notes.exe: seen by PC Mole"]
    roblox = run.data["rows"][0]
    assert roblox["in_front"] is False and roblox["front_was"] == "OpenWith.exe" and roblox["activity"] != "gaming"


def test_sound_at_a_muted_seat_is_no_test_of_presence(pc):
    """ALIEN-17-R4: the seat was muted, and "passive while sound plays" failed."""
    one = pc(BASE)
    one.sim.reports[2].muted = True
    time.sleep(0.5)
    run = one.scenario("presence", phases=["passive"])
    assert results(run) == {"passive while sound plays": "skip"}
    assert "this seat is muted" in run.checks[0]["detail"]


def test_the_socket_reads_what_the_server_pushes(pc):
    one = pc(BASE)
    ws = usersim.StateSocket(f"http://127.0.0.1:{one.api.port}", TOKEN, delta=False)
    try:
        hello = ws.read(5)
        assert hello["type"] == "hello" and hello["writable"] is True
        states = [m for m in (ws.read(2) for _ in range(5)) if isinstance(m, dict) and m.get("type") == "state"]
        assert states and all("partial" not in m and "kevin" in m["users"] for m in states)
    finally:
        ws.close()


def test_a_short_soak(pc):
    one = pc(BASE)
    run = one.scenario("soak", minutes=0.1, use_seconds=2, sample_seconds=0.5)
    got = all_pass(run)
    assert {"PC Mole's API answered every time", "the service was never degraded", "the service did not restart",
            "no round of the main loop failed", "the main loop never stood still", "the agent of this seat stayed the same",
            "the program in front was seen", "no counter went backwards"} <= set(got)
    assert run.data["samples_taken"] >= 6 and run.data["api_failures"] == []


def test_a_soak_ends_when_the_seat_is_locked_and_notices_a_service_in_trouble(pc):
    one = pc(BASE)
    one.sim.orch._degraded = True
    threading.Timer(3.0, lambda: one.seat.events.add("session", change="lock")).start()
    run = one.scenario("soak", minutes=1, use_seconds=4, sample_seconds=1)
    got = results(run)
    assert got["the service was never degraded"] == "FAIL"
    assert any("the seat was locked" in note for note in run.notes) and run.data["elapsed_minutes"] < 0.5


def test_the_code_of_the_simulator_is_the_code_of_the_service():
    secret = totp.new_secret()
    for at in (0, 59, 1111111109, 1798761600.5, time.time()):
        assert usersim.totp_code(secret, at) == totp.code_at(totp.decode_secret(secret), int(at // 30))
    assert usersim.totp_code("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", 59) == "287082"           # RFC 6238, the last six digits
    assert usersim.totp_code("gezd gnbv gy3t qojq gezd gnbv gy3t qojq", 59) == "287082"


# -- sign-in hours ---------------------------------------------------------------------------------
SIGN_IN = """
device: {name: TestPC}
telemetry: {interval_seconds: 0}
time_limits:
  users:
    - name: kevin
      daily_limit_minutes: 600
      action: lock
      grace_seconds: 6
      warn_at_minutes: [1]
    - {name: dad, unlimited: true}
"""
WITH_PIN = SIGN_IN.replace("time_limits:\n", "time_limits:\n  parent_pin: '4321'\n")
SIGNED_OUT = "PC Mole signed the user out (not locked the seat)"


def _check(run, start: str) -> tuple:
    """The result and the detail of the check whose name begins with ``start``."""
    return next((c["result"], c["detail"]) for c in run.checks if c["check"].startswith(start))


def test_the_end_of_the_sign_in_hours_signs_out_and_puts_them_back(pc, monkeypatch):
    monkeypatch.setattr(usersim, "SESSION_END_WAIT", 0.2)
    one = pc(SIGN_IN, speed=10.0)                                          # a minute in six seconds
    run = one.scenario("sign_in_hours", minutes=2, closed=3)
    got = all_pass(run)
    assert got[SIGNED_OUT] == "pass" and got["the user was warned before (notification or message box)"] == "pass"
    assert got["the sign-in hours were put back as the session ended"] == "pass"
    assert got["the state counts down to the sign-out (sign_in_details)"] == "pass"
    assert got["PC Mole's event log has the sign-out for the sign-in hours"] == "pass"
    assert _check(run, "PC Mole closed signing in from ")[0] == "pass"
    assert _check(run, "the day's schedule is closed at ")[0] == "pass"
    assert run.data["action"] == "lock" and run.data["put_back"] == "config.yaml's"
    assert re.fullmatch(r"15:0[23]", run.data["closed_from"]) and run.data["pcmole"]["signed_out"]
    assert one.sim.sessions.logged_off == [2]                            # signed out: no lock
    assert not one.seat.events.query(0, {"kind": "session", "change": "lock"})
    assert one.sim.orch.timekeeper.sign_in_override("kevin") is None    # config.yaml's again
    assert not os.path.exists(os.path.join(one.seat.dir, usersim.SIGN_IN_FILE))


def test_with_a_parent_pin_the_hours_are_put_back_at_the_next_start(pc, monkeypatch):
    monkeypatch.setattr(usersim, "SESSION_END_WAIT", 0.2)
    one = pc(WITH_PIN, speed=10.0)
    before = {"weekdays": "07:00-21:00", "weekend": "08:00-22:00"}
    status, answer = one.seat.pcmole.request("POST", "/api/command", {"action": "set_sign_in_hours", "user": "kevin",
                                                                      "hours": before, "pin": "4321"})
    assert status == 200 and answer["ok"], answer
    tk = one.sim.orch.timekeeper
    windows = dict(tk.sign_in_windows("kevin"))
    run = one.scenario("sign_in_hours", minutes=2, closed=3)               # no pin=: narrower needs none ...
    got = results(run)
    assert _check(run, "PC Mole closed signing in from ")[0] == "pass" and got[SIGNED_OUT] == "pass"
    failed = _check(run, "the sign-in hours were put back")                # ... putting them back does
    assert failed[0] == "FAIL" and "parent pin required" in failed[1] and "next start" in failed[1]
    assert [c["check"] for c in run.checks].count("the sign-in hours were put back as the session ended") == 1
    assert run.data["put_back"] == {"mon": "07:00-21:00", "tue": "07:00-21:00", "wed": "07:00-21:00",
                                    "thu": "07:00-21:00", "fri": "07:00-21:00", "sat": "08:00-22:00", "sun": "08:00-22:00"}
    path = os.path.join(one.seat.dir, usersim.SIGN_IN_FILE)
    assert os.path.exists(path)
    # the next start, with a token but no PIN: still closed, and it says what to do
    assert one.seat.finish_sign_in_hours()["restored"] is False and os.path.exists(path)
    refused = one.seat.events.query(0, {"kind": "sign_in_hours_restore_failed"})
    assert refused and "sign_in_hours_finish pin=" in refused[-1]["note"]
    done = one.seat.finish_sign_in_hours("4321")                           # sign_in_hours_finish pin=4321
    assert done["restored"] is True and done["pcmole"]["signed_out"] and not done["pcmole"]["locked"]
    assert not os.path.exists(path) and one.seat.finish_sign_in_hours() is None
    assert tk.sign_in_windows("kevin") == windows                         # as before the run
    result = one.seat.events.query(0, {"kind": "sign_in_hours_result"})[-1]
    assert result["scenario"] == "s1" and result["ended"]["logoff"] is True and result["pcmole"]["signed_out"]


def test_without_a_token_the_next_start_waits_for_one(pc):
    one = pc(SIGN_IN)
    path = os.path.join(one.seat.dir, usersim.SIGN_IN_FILE)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write('{"user": "kevin", "restore": null, "set_at": 0, "restored": false}')
    one.seat.pcmole.token = None
    assert one.seat.finish_sign_in_hours() == {"restored": False, "detail": "no PC Mole token"}
    assert one.seat.events.query(0, {"kind": "sign_in_hours_pending"}) and os.path.exists(path)
    one.seat.pcmole.token = TOKEN
    assert one.seat.finish_sign_in_hours()["restored"] is True and not os.path.exists(path)


def test_nothing_is_closed_when_the_hours_end_before_or_the_day_does(pc):
    one = pc(SIGN_IN.replace("      action: lock", "      action: lock\n      sign_in_hours: 07:00-15:01"))
    run = one.scenario("sign_in_hours", minutes=2)
    assert _check(run, "signing in is open at ")[0] == "skip"
    assert one.sim.orch.timekeeper.sign_in_override("kevin") is None
    assert not os.path.exists(os.path.join(one.seat.dir, usersim.SIGN_IN_FILE))
    late = pc(SIGN_IN, start=datetime(2026, 9, 28, 23, 57))
    run = late.scenario("sign_in_hours", minutes=2, closed=3)
    assert results(run)["enough of PC Mole's day is left"] == "skip"
    assert late.sim.orch.timekeeper.sign_in_override("kevin") is None


def test_a_pc_mole_without_sign_in_hours_is_a_skip(pc, monkeypatch):
    one = pc(SIGN_IN)
    real = usersim.Simulator.me

    def older(sim):
        key, payload, why = real(sim)
        return key, {k: v for k, v in (payload or {}).items() if k != "sign_in_details"}, why

    monkeypatch.setattr(Seat, "me", older)
    run = one.scenario("sign_in_hours")
    assert results(run) == {"PC Mole has sign-in hours": "skip"}


# -- blocked_app ----------------------------------------------------------------------------------
def test_a_blocked_program_is_closed_and_the_state_says_why(pc):
    one = pc(BASE)
    status, answer = one.seat.pcmole.request("POST", "/api/command", {"action": "block_item", "user": "kevin",
                                                                      "item": "usersim-blocked.exe"})
    assert status == 200 and answer["ok"], answer
    run = one.scenario("blocked_app", name="usersim-blocked.exe", timeout=30)
    got = all_pass(run)
    assert got["closed within 30 s"] == "pass" and got["PC Mole logged the close (app_close)"] == "pass"
    assert got["the state says why it was closed (activity_details.closed)"] == "pass"


def test_a_program_that_never_got_the_front_tests_nothing(pc, monkeypatch):
    """After a restart the laptop's on-screen display kept the front: PC Mole closes what is in use, so the
    program it never saw in front was taken for one PC Mole did not close."""
    one = pc(BASE)
    real = Seat.do

    def unfocused(self, name, params):
        res = real(self, name, params)
        if name == "fake_app":
            res.update(focused=False, why_not_focused="Windows left AlienwareOn-ScreenDisplay.exe (no title) in front")
        return res

    monkeypatch.setattr(Seat, "do", unfocused)
    run = one.scenario("blocked_app", name="usersim-blocked.exe")
    assert results(run) == {"PC Mole closed the program": "skip"}
    assert "AlienwareOn-ScreenDisplay.exe" in run.checks[0]["detail"]
