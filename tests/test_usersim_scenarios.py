"""The user simulator's scenarios for what came with 0.8.0, run against the service itself: an
orchestrator on a simulated PC behind its real API server (and the real "My time" server), with
a stand-in for the simulator's seat.  What a scenario reads, sends and concludes is the real
thing; only the desktop is not (a program "in front" is what the seat's agent reports).

The scenarios wait in real time, so the simulated PC's clock follows the real one here.
"""
from __future__ import annotations

import base64
import re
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

    def __init__(self, pc: Sim, url: str, sid: int = 2, user: str = "kevin"):
        self.pc, self.session_id, self.user = pc, sid, user
        self.pcmole = usersim.PcmoleClient(url, TOKEN, timeout=5)
        self.events = usersim.EventLog(None)
        self.agent_pids, self.agent_name = {4242}, "pcmole-agent.exe"
        self.tracked: dict = {}
        self.front: dict = {}
        self._seen = 0
        self._n = 0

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

    def after_tick(self) -> None:
        """What the seat's agent would do with what the service sent it, as the simulator sees it."""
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

    def scenario(self, name: str, **params) -> usersim.ScenarioRun:
        run = usersim.ScenarioRun(self.seat, "s1", name, params)
        usersim.SCENARIOS[name][0](self.seat, run, params)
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
