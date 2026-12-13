"""A session that Windows ends - a sign-out (also a scheduled one), a shutdown - takes its agent along.

ALIEN-17-R4, PC Mole 0.8.0 with Hydra Multi-Seat: a scheduled task signed both seats out at 20:00. The
agent went with the session, the service took that for an agent that was killed, kept starting new ones
into the session while it was signing out (both seats stayed on "Signing out" for minutes) and flagged
tampering ("the agent in session 1 exited 3 times in 10 minutes").  Now the agent tells the service that its
session ends, and the service neither counts that end nor starts a new agent while the session goes.
"""
from __future__ import annotations

import pytest

from pcmole.agent import main as agent_main
from pcmole.agent import win_presence
from pcmole.corebase import NEVER, SESSION_ENDING_HOLD_SECONDS
from pcmole.models import SessionInfo

from tests.test_fix_core import agents_setup, build, tick, user_state


def ending(orch, value=True, sid=2):
    message = {"type": "session_ending"}
    if value is not None:
        message["ending"] = value
    orch.on_agent_message(sid, message)
    tick(orch, 1)


# -- the service ----------------------------------------------------------------------------------
def test_an_agent_ended_with_its_session_is_no_tampering_and_not_started_again():
    orch, sessions, api, _agents, launcher = agents_setup()
    first = launcher.launched[0]
    ending(orch)
    assert orch._agents[2].ending_since != NEVER
    for _ in range(5):                      # the sign-out takes minutes; the agent went with it at once
        launcher.launched[-1].alive = False
        tick(orch, 30)
    assert launcher.launched == [first]     # no agent started into the session that is signing out
    assert orch._agents[2].exits == [] and not user_state(api).get("tamper")
    sessions.sessions = []                  # signed out at last
    tick(orch)
    assert 2 not in orch._agents and launcher.launched == [first]


def test_without_the_word_an_agent_that_keeps_ending_is_still_tampering():
    orch, _sessions, api, _agents, launcher = agents_setup()
    for _ in range(3):
        launcher.launched[-1].alive = False
        tick(orch, 1)
        tick(orch, 100)                     # past the backoff: started again
    assert len(launcher.launched) == 4 and user_state(api)["tamper_reason"] == "agent_killed"


def test_a_cancelled_sign_out_and_one_that_never_ends():
    orch, _sessions, api, _agents, launcher = agents_setup()
    ending(orch, None)                      # "ending" left out: the session ends
    assert orch._agents[2].ending_since != NEVER
    ending(orch, False)                     # an app said no, the user stayed: cancelled
    assert orch._agents[2].ending_since == NEVER
    launcher.launched[-1].alive = False     # an agent ended now was ended by somebody
    tick(orch, 1)
    assert len(orch._agents[2].exits) == 1
    tick(orch, 100)
    assert len(launcher.launched) == 2
    # a sign-out that never comes to an end: after the hold the agent is handled as usual again
    ending(orch)
    launcher.launched[-1].alive = False
    tick(orch, 1)
    tick(orch, SESSION_ENDING_HOLD_SECONDS - 20)
    assert len(launcher.launched) == 2
    tick(orch, 30)
    assert len(launcher.launched) == 3 and orch._agents[2].ending_since == NEVER
    assert not user_state(api).get("tamper")


def test_a_silent_agent_of_a_session_that_ends_is_left_alone():
    orch, _sessions, api, _agents, launcher = agents_setup()
    ending(orch)
    for _ in range(8):                      # alive, but saying nothing any more: the session is going
        tick(orch, 20)
    assert launcher.terminated == [] and len(launcher.launched) == 1
    assert not user_state(api).get("tamper")


def test_a_new_logon_under_the_same_number_gets_its_agent():
    orch, sessions, _api, _agents = build(launcher=True)
    launcher = orch.launcher

    def seat(logon):
        return SessionInfo(session_id=2, user="kevin", state="active", locked=False, idle_seconds=0.0,
                           logon_time=logon)

    sessions.sessions = [seat(1_000.0)]
    tick(orch)
    ending(orch)
    launcher.launched[-1].alive = False
    tick(orch, 1)
    assert len(launcher.launched) == 1
    sessions.sessions = [seat(2_000.0)]     # signed out and in again, and Windows gave it the same number
    tick(orch, 20)
    assert len(launcher.launched) == 2 and orch._agents[2].ending_since == NEVER


def test_the_word_comes_from_this_sessions_agent_only():
    orch, _sessions, _api, _agents, launcher = agents_setup()
    ending(orch, sid=7)                     # no agent there: nothing happens
    assert 7 not in orch._agents and orch._agents[2].ending_since == NEVER
    orch.on_agent_message(2, {"type": "session_ending", "ending": "maybe"})   # anything but False: it ends
    tick(orch, 1)
    assert orch._agents[2].ending_since != NEVER


# -- the agent ------------------------------------------------------------------------------------
def test_what_windows_says_about_the_end_of_the_session():
    q, e = win_presence.WM_QUERYENDSESSION, win_presence.WM_ENDSESSION
    logoff, closeapp = 0x80000000, win_presence.ENDSESSION_CLOSEAPP
    assert win_presence.session_end_news(q, 0, 0) is True             # a shutdown
    assert win_presence.session_end_news(q, 0, logoff) is True        # a sign-out
    assert win_presence.session_end_news(q, 0, None) is True
    assert win_presence.session_end_news(e, 1, logoff) is True        # ... it happens
    assert win_presence.session_end_news(e, 0, logoff) is False       # ... it was cancelled
    assert win_presence.session_end_news(q, 0, closeapp) is None      # the Restart Manager closes one program
    assert win_presence.session_end_news(e, 1, closeapp | logoff) is None
    assert win_presence.session_end_news(win_presence.WM_CLOSE, 1, logoff) is None


def test_what_windows_says_about_the_lock_of_the_session():
    change = win_presence.WM_WTSSESSION_CHANGE
    assert win_presence.session_lock_news(change, win_presence.WTS_SESSION_LOCK) is True
    assert win_presence.session_lock_news(change, win_presence.WTS_SESSION_UNLOCK) is False
    assert win_presence.session_lock_news(change, 0x5) is None                 # a logon, say
    assert win_presence.session_lock_news(change, None) is None
    assert win_presence.session_lock_news(win_presence.WM_ENDSESSION, win_presence.WTS_SESSION_LOCK) is None


@pytest.mark.parametrize("desktop, windows, locked", [
    (False, None, False), (True, None, True),
    (False, True, True),        # a Hydra seat: the desktop reads as unlocked, Windows announced the lock
    (True, False, True),        # an announcement never takes a lock away (a screen saver's secure desktop)
    (False, False, False), (True, True, True),
])
def test_a_lock_counts_when_either_says_so(desktop, windows, locked):
    assert win_presence.locked_by_either(desktop, windows) is locked


def test_the_hidden_window_remembers_the_last_lock_or_unlock():
    monitor = win_presence.DisplayStateMonitor()
    assert monitor.session_locked is None
    monitor.session_change(win_presence.WM_WTSSESSION_CHANGE, win_presence.WTS_SESSION_LOCK)
    assert monitor.session_locked is True
    monitor.session_change(win_presence.WM_WTSSESSION_CHANGE, 0x5)                 # another change: no news
    assert monitor.session_locked is True
    monitor.session_change(win_presence.WM_WTSSESSION_CHANGE, win_presence.WTS_SESSION_UNLOCK)
    assert monitor.session_locked is False


def test_the_hidden_window_passes_it_on():
    monitor = win_presence.DisplayStateMonitor()
    monitor.session_end(win_presence.WM_QUERYENDSESSION, 0, 0x80000000)   # nobody listens yet: nothing happens
    heard: list = []
    monitor.on_session_end = heard.append
    monitor.session_end(win_presence.WM_QUERYENDSESSION, 0, 0x80000000)
    monitor.session_end(win_presence.WM_ENDSESSION, 0, 0x80000000)
    monitor.session_end(win_presence.WM_QUERYENDSESSION, 0, win_presence.ENDSESSION_CLOSEAPP)
    assert heard == [True, False]


class _Client:
    def __init__(self, ok=True):
        self.ok, self.sent = ok, []

    def send(self, message):
        self.sent.append(message)
        return self.ok


def test_the_agent_tells_the_service_once_per_change():
    agent = agent_main.Agent.__new__(agent_main.Agent)
    agent.client = _Client()
    agent._session_end(True)                # Windows asks ...
    agent._session_end(True)                # ... then tells: said once
    agent._session_end(False)               # cancelled
    agent._session_end(True)
    assert agent.client.sent == [{"type": "session_ending", "ending": True},
                                 {"type": "session_ending", "ending": False},
                                 {"type": "session_ending", "ending": True}]
    offline = agent_main.Agent.__new__(agent_main.Agent)
    offline.client = _Client(ok=False)
    offline._session_end(True)              # not connected: nothing to be done, nothing raised
    assert offline.client.sent == [{"type": "session_ending", "ending": True}]


def test_the_agent_listens_on_its_hidden_window(monkeypatch):
    monkeypatch.setenv("PCMOLE_SESSION", "2")
    agent = agent_main.Agent({"tray_icon": False, "url_method": "off", "audio": False, "volume_control": False,
                              "now_playing": False, "controller_input": False})
    assert agent.presence.display.on_session_end == agent._session_end
