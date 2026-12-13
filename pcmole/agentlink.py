"""The orchestrator's side of the per-session agents.

Taking their reports and messages, keeping one agent running per seat, showing
notifications and the tray status through them, locking a seat, and what a user
asks for from the tray (more time, the page with their own figures).

A part of :class:`pcmole.core.Orchestrator` (a mix-in: every method here is one of its methods).
"""
from __future__ import annotations

import base64
import logging
import math
import os
import secrets
import time
from datetime import date, datetime
from typing import Any, Optional

from .models import AgentReport, SessionInfo
from .timekeeper import TimeStatus
from .util import slugify
from .workplace import hours_summary, redact_report

from .corebase import (
    AGENT_EXIT_LIMIT, AGENT_EXIT_WINDOW, AGENT_MESSAGE_BURST, AGENT_MESSAGE_WINDOW, LOCK_CONFIRM_SECONDS,
    LOCK_RETRY_SECONDS, NEVER, NOTIFY_ACK_SECONDS, SESSION_ENDING_HOLD_SECONDS, SETTING_TIME_REQUEST,
    SETTING_TIME_REQUEST_COUNT, SETTING_TIME_REQUEST_LAST, _AgentSlot, _clean, _front, _int_or_none,
)

log = logging.getLogger("pcmole.core")   # one logger for the orchestrator, whatever file a part is in


class AgentLinkMixin:
    def on_agent_report(self, session_id: int, report: AgentReport) -> None:
        """A report from the agent of ``session_id`` (IPC thread).

        The agent runs as the monitored user: a report that did not pass
        ``AgentReport.from_dict`` is dropped and noted as a sign of tampering,
        and a report is dated by when it arrived, never by what it says."""
        if report.invalid:
            if self._agent_may_send(session_id):
                self._queue(("_bad_report", (session_id, report.invalid)))
            return
        if self.cfg.workplace_mode:
            # no window title, page address or media title is kept, whatever an agent sends
            report = redact_report(report)
        report.received = self._mono()
        previous = self._reports.get(session_id)
        self._reports[session_id] = report
        slot = self._agents.get(session_id)
        if slot:
            slot.last_report = report.received
        if previous is None or _front(previous) != _front(report):
            # another program or website in front: the rules look at it now, not on the next
            # tick (a blocked site stayed up to a whole tick longer).  The agent reports a change
            # at most once per poll, so this cannot make the loop spin.
            self._wake.set()

    def on_agent_message(self, session_id: int, message: dict[str, Any]) -> None:
        """Non-report messages from an agent (screenshot results, close results); handled on
        the main loop.  Only the kinds we ask for are taken, and only so many per agent:
        the rest is dropped here, before it costs the main loop anything."""
        kind = message.get("type") if isinstance(message, dict) else None
        if kind not in ("screenshot", "closed", "notified", "time_request", "oversized", "lock_result", "my_data",
                        "session_ending"):
            return
        if kind == "lock_result" and session_id not in self._lock_requested:
            return
        if kind == "notified" and str(message.get("id")) not in self._pending_notes:
            return
        if kind == "screenshot" and not any(p["session"] == session_id for p in list(self._pending_screenshots.values())):
            log.warning("unsolicited screenshot from session %s ignored", session_id)
            return
        if self._agent_may_send(session_id) and self._queue(("_agent_message", (session_id, message))):
            self._wake.set()

    def _agent_may_send(self, session_id: int) -> bool:
        """At most AGENT_MESSAGE_BURST messages per agent within AGENT_MESSAGE_WINDOW seconds.

        Runs on the IPC thread while the main loop may be pruning the same table: both hold
        ``_agent_messages_lock`` (not the tick's lock - an agent must not wait for a tick)."""
        now = self._mono()
        with self._agent_messages_lock:
            recent = [t for t in self._agent_messages.get(session_id, []) if now - t < AGENT_MESSAGE_WINDOW]
            allowed = len(recent) < AGENT_MESSAGE_BURST
            if allowed:
                recent.append(now)
            else:
                self._stats["dropped_messages"] += 1
            self._agent_messages[session_id] = recent
        return allowed

    def validate_agent_token(self, session_id: int, token: str) -> bool:
        slot = self._agents.get(session_id)
        return bool(slot and slot.token and secrets.compare_digest(slot.token, token))

    def on_agent_connected(self, session_id: int, user: str, pid: int) -> None:
        slot = self._agents.get(session_id)
        if slot:
            slot.connected = True
            slot.last_report = self._mono()
            slot.backoff = self.cfg.agent.relaunch_backoff_seconds
        # a fresh agent knows nothing: the tray status is sent again on the next tick
        self._agent_status_sent.pop(session_id, None)
        self._wake.set()

    def on_agent_disconnected(self, session_id: int) -> None:
        slot = self._agents.get(session_id)
        if slot:
            slot.connected = False
        self._reports.pop(session_id, None)
        self._agent_status_sent.pop(session_id, None)

    def _manage_agents(self, sessions: list[SessionInfo], mono: float) -> None:
        """Keep one agent running per seat: start it, start it again when it exits, and
        replace one that is still there but no longer says anything.

        A slot lives as long as its session: an agent keeps running through a disconnect
        (fast user switching) and is only started for an active seat.  When the session
        ends the agent is ended with it rather than left behind."""
        if self.launcher is None or self.agent_server is None or not self.cfg.agent.enabled:
            return
        present = {s.session_id: s for s in sessions if s.logged_in}
        active = {sid: s for sid, s in present.items() if s.state in ("active", "connected")}
        watchdog = float(getattr(self.cfg.agent, "watchdog_seconds", 90.0) or 0.0)
        # after a hole between ticks (the PC slept) or while a seat was disconnected, silence means nothing
        slept, self._agents_checked = mono - self._agents_checked > 30.0, mono
        for sid, slot in self._agents.items():
            if slept or (sid in active) != slot.was_active:
                slot.last_report = max(slot.last_report, mono)
            slot.was_active = sid in active
        for sid, slot in list(self._agents.items()):
            session = present.get(sid)
            if session is None or session.user != slot.user:
                # the session ended (or its number went to somebody else): take the agent along
                if slot.handle is not None:
                    self._end_agent(slot)
                del self._agents[sid]
                continue
            ending = self._session_is_ending(sid, slot, mono, session)
            if slot.handle is None:
                continue
            if not self.launcher.alive(slot.handle):
                self.launcher.release(slot.handle)
                self._agent_gone(sid, slot, mono)
                if ending:
                    log.info("agent for session %s ended with the session's sign-out; no new one while it ends", sid)
                elif sid in active and not slot.expected_exit:
                    log.info("agent for session %s exited; will relaunch", sid)
                    slot.exits = [t for t in slot.exits if mono - t < AGENT_EXIT_WINDOW] + [mono]
                    if len(slot.exits) > AGENT_EXIT_LIMIT:
                        self._flag_tamper(slot.user, "agent_killed",
                                          f"the agent in session {sid} exited {len(slot.exits)} times in "
                                          f"{int(AGENT_EXIT_WINDOW // 60)} minutes")
                slot.expected_exit = False
            elif ending:
                pass   # Windows is ending the session: an agent that stopped reporting is no reason for a new one
            elif sid in active and watchdog > 0 and mono - max(slot.launched_at, slot.last_report) > watchdog:
                # alive but silent (hung, or suspended by its user): a new one takes its place
                log.warning("agent for session %s (%s) has been silent for %d s; restarting it",
                            sid, slot.user, int(mono - max(slot.launched_at, slot.last_report)))
                self._end_agent(slot)
                self._agent_gone(sid, slot, mono)
                self._flag_tamper(slot.user, "agent_silent", f"the agent in session {sid} stopped reporting")
        for sid, session in active.items():
            slot = self._agents.get(sid)
            if slot is None:
                slot = _AgentSlot(backoff=self.cfg.agent.relaunch_backoff_seconds, user=session.user)
                self._agents[sid] = slot
            if slot.handle is not None or mono < slot.next_launch or self._session_is_ending(sid, slot, mono, session):
                continue   # (an agent started into a session that is signing out only stands in its way)
            slot.token = secrets.token_urlsafe(24)
            slot.handle = self.launcher.launch(sid, slot.token, session.user)
            slot.launched_at = slot.last_report = mono
            slot.next_launch = mono + slot.backoff
            if slot.handle is None:
                slot.backoff = min(slot.backoff * 2, self.cfg.agent.relaunch_backoff_max_seconds)

    def _session_ending(self, session_id: int, ending: bool) -> None:
        """The agent says Windows is ending its session (a sign-out - also one a scheduled task or a script
        starts - or a shutdown), or that a sign-out it announced was cancelled.

        It is ended with the session right after: that is no tampering, and a new agent started into a
        session that is signing out only stands in the sign-out's way. Neither happens while the session
        ends, for SESSION_ENDING_HOLD_SECONDS at most; a session still there after that is handled as any
        other. ``agent.required`` is not affected: a seat without an agent is still locked."""
        slot = self._agents.get(session_id)
        if slot is None:
            return
        if ending:
            if slot.ending_since == NEVER:
                log.info("session %s (%s) is ending: its agent goes with it and is not started again while it ends",
                         session_id, slot.user)
                session = self._session_by_id(session_id)
                slot.ending_logon = session.logon_time if session is not None else None
            slot.ending_since = self._mono()
        elif slot.ending_since != NEVER:
            log.info("session %s (%s): the sign-out was cancelled", session_id, slot.user)
            slot.ending_since, slot.ending_logon = NEVER, None

    def _session_is_ending(self, session_id: int, slot: _AgentSlot, mono: float,
                           session: Optional[SessionInfo] = None) -> bool:
        """Is Windows ending this session, as its agent said not long ago?  Not when the session that is
        there now is another logon under the same number."""
        if slot.ending_since == NEVER:
            return False
        renewed = (session is not None and session.logon_time is not None and slot.ending_logon is not None
                   and session.logon_time != slot.ending_logon)
        if mono - slot.ending_since < SESSION_ENDING_HOLD_SECONDS and not renewed:
            return True
        if not renewed:
            log.warning("session %s (%s) said it was ending %d s ago and is still here; its agent is handled as "
                        "usual again", session_id, slot.user, int(mono - slot.ending_since))
        slot.ending_since, slot.ending_logon = NEVER, None
        return False

    def _require_agents(self, now: datetime, by_user: dict[str, list[SessionInfo]], mono: float) -> None:
        """``agent.required``: a seat in use by a limited user who has rules, blocked items or
        focus mode on - and whose agent has not reported for ``agent.required_after_seconds`` -
        is locked (or logged off).

        The agent is what closes a blocked program, reads the website and enforces focus
        mode.  Its user can end it again and again, and any program on the PC can keep it
        from connecting; the service notices and counts the time on, but the rules have
        nothing to act on.  With this setting such a seat is not left usable.  The wait is
        longer than the watchdog needs to put a new agent in the place of a silent one."""
        mode = self.cfg.agent.required
        if mode == "off" or self.agent_server is None or not self.cfg.agent.enabled or self.cfg.workplace_mode:
            self._agentless.clear()
            return
        after = float(self.cfg.agent.required_after_seconds)
        # after a hole between ticks (the PC slept) silence means nothing: the count starts afresh
        hole, self._agentless_checked = mono - self._agentless_checked > 30.0, mono
        waiting: set[int] = set()
        for user, sessions in by_user.items():
            policy = self._effective_policy(user, self.timekeeper.policy_for(user))
            if policy is None or policy.unlimited:
                continue
            st = self._status(user, now)
            if not st.enforcing or not (policy.rules or st.focus_active):
                continue   # nothing an agent would have to enforce
            for seat in sessions:
                if seat.state != "active" or seat.locked or seat.report is not None:
                    continue
                sid = seat.session_id
                waiting.add(sid)
                since = self._agentless.get(sid)
                if since is None or hole:
                    self._agentless[sid] = mono
                elif mono - since >= after:
                    self._agent_missing(user, seat, mode, mono - since)
        for sid in [sid for sid in self._agentless if sid not in waiting]:
            del self._agentless[sid]
            self._agent_missing_told.pop(sid, None)

    def _agent_missing(self, user: str, seat: SessionInfo, mode: str, silent: float) -> None:
        """Lock or log off a seat whose agent stays away.  Told (the user, the log, Home
        Assistant) once per spell; the lock itself is asked for again for as long as the seat
        stays unlocked without an agent (``_lock_session`` paces that)."""
        sid = seat.session_id
        mono = self._mono()
        last = self._agent_missing_told.get(sid)
        if last is not None and mono - last < LOCK_RETRY_SECONDS:
            return   # asked a moment ago: a seat is not disconnected again on every tick
        self._agent_missing_told[sid] = mono
        if last is None:
            what = "logged off" if mode == "logoff" else "locked"
            log.warning("no agent has reported on session %s (%s) for %d s; the seat is %s (agent.required: %s)",
                        sid, user, int(silent), what, mode)
            self.store.log_event(user, "agent_required", f"session={sid} action={mode} silent={int(silent)}s")
            self._emit_user_event(user, "agent_required", session=sid, action=mode)
            self.notify_sessions([sid], self.messages("title_computer_time"),
                                 self.messages("agent_required_logoff" if mode == "logoff" else "agent_required_lock"),
                                 "critical")
        if mode == "logoff":
            self._logoff_session(sid)
        else:
            self._lock_session(sid, enforce=True)

    def my_time_offered(self) -> bool:
        """Can a limited user open the "My time" page from the tray right now?"""
        return bool(not self.cfg.workplace_mode and self.cfg.time_limits.my_time and self.my_data_server is not None)

    def _end_agent(self, slot: _AgentSlot) -> None:
        """Terminate an agent we started (and let go of its handle)."""
        handle, slot.handle = slot.handle, None
        try:
            getattr(self.launcher, "terminate", self.launcher.release)(handle)
        except Exception:  # noqa: BLE001
            log.debug("could not end the agent of session %s", getattr(handle, "session_id", "?"), exc_info=True)

    def _agent_gone(self, sid: int, slot: _AgentSlot, mono: float) -> None:
        slot.handle = None
        slot.connected = False
        slot.token = None   # the old token dies with the agent: nothing can connect in its name
        slot.next_launch = mono + slot.backoff
        slot.backoff = min(slot.backoff * 2, self.cfg.agent.relaunch_backoff_max_seconds)

    def _agent_sessions(self, user: str, only_active: bool = True) -> list[int]:
        return [s.session_id for s in self._last_sessions
                if s.user == user and (s.state == "active" if only_active else s.logged_in)]

    def _lock_session(self, session_id: int, enforce: bool = False) -> None:
        """Lock one session.  ``enforce``: the lock enforces a limit (time is up, a window that
        cannot be closed), it is not a button pressed in Home Assistant.

        The agent locks the workstation politely; if the session is still unlocked when we
        are asked again a while after - or the agent says it could not - it did not (hung,
        tampered with, or a seat that Windows will not lock): :meth:`_lock_fallback`.
        A second request right behind the first (a button pressed twice) is the same request:
        the session list is from the last tick and cannot show the lock yet."""
        mono = self._mono()
        session = self._session_by_id(session_id)
        if session is not None and session.locked:
            self._lock_failed_at.pop(session_id, None)   # it is locked: a later failure is a new one
            return
        if mono - self._lock_failed_at.get(session_id, NEVER) < LOCK_RETRY_SECONDS:
            return
        since = mono - self._lock_requested.get(session_id, NEVER)
        if 0 <= since < LOCK_CONFIRM_SECONDS:
            return
        still_unlocked = session is not None and session.state == "active" and not session.locked
        retry = still_unlocked and since < 300
        if not retry and self.agent_server is not None and self.agent_server.send(session_id, {"type": "lock"}):
            self._lock_requested[session_id] = mono
            self._lock_enforced[session_id] = enforce
            return
        self._lock_requested.pop(session_id, None)
        self._lock_enforced.pop(session_id, None)
        self._lock_fallback(session_id, enforce)

    def _lock_result(self, session_id: int, message: dict[str, Any]) -> None:
        """The agent's answer to "lock".  LockWorkStation failed: the fallback now, not at the
        next try (an older agent does not answer; the next try finds out all the same)."""
        if message.get("ok") is not False or session_id not in self._lock_requested:
            return
        session = self._session_by_id(session_id)
        if session is not None and session.locked:
            return   # locked after all (asked again while it already was)
        log.warning("the agent in session %s could not lock it", session_id)
        self._lock_requested.pop(session_id, None)
        self._lock_fallback(session_id, self._lock_enforced.pop(session_id, False))

    def _lock_fallback(self, session_id: int, enforce: bool) -> None:
        """A session that the agent did not lock.  An ordinary one is disconnected, which shows
        the lock screen.  A multiseat seat is not: disconnecting does nothing on ASTER and makes
        Hydra repair the seat (:meth:`_seat_lock_failed`)."""
        session = self._session_by_id(session_id)
        if session is not None and session.seat:
            self._seat_lock_failed(session, enforce)
            return
        if self.sessions is not None:
            try:
                self.sessions.disconnect(session_id)
            except Exception as exc:  # noqa: BLE001
                log.error("lock (disconnect) of session %s failed: %s", session_id, exc)

    def _seat_lock_failed(self, session: SessionInfo, enforce: bool) -> None:
        """A seat that could not be locked.  When the lock enforces a limit, the seat is logged
        off instead (``multiseat.lock_fallback: logoff``): a seat that stays usable after time
        ran out is what must not happen.  Otherwise (``none``, or a lock from Home Assistant)
        it is only reported, and an enforcing lock is asked for again every LOCK_RETRY_SECONDS."""
        sid, user = session.session_id, session.user
        fallback = self.cfg.multiseat.lock_fallback if enforce else "none"
        first = sid not in self._lock_failed_at
        self._lock_failed_at[sid] = self._mono()
        if fallback == "logoff":
            log.warning("session %s (%s, %s seat) could not be locked; logging it off", sid, user, session.seat)
            self.notify_sessions([sid], self.messages("title_computer_time"), self.messages("seat_not_locked"),
                                 "critical")
            self._logoff_session(sid)
        elif first:
            log.warning("session %s (%s, %s seat) could not be locked%s", sid, user, session.seat,
                        "; asking its agent again" if enforce else "")
        if fallback == "logoff" or first:
            self.store.log_event(user, "lock_failed", f"session={sid} seat={session.seat} fallback={fallback}")
            self._emit_user_event(user, "lock_failed", session=sid, seat=session.seat, fallback=fallback)

    def notify_sessions(self, session_ids: list[int], title: str, message: str, level: str = "info") -> None:
        """Show a message in these sessions: through the agent (a balloon), or - when there is
        none, or it answers that Windows kept the balloon off the screen, or it does not answer
        a warning at all - in a message box from the service (``WTSSendMessage``)."""
        for sid in session_ids:
            delivered = False
            if self.agent_server is not None:
                note_id = secrets.token_hex(4)
                delivered = self.agent_server.send(sid, {"type": "notify", "id": note_id, "title": title,
                                                         "message": message, "level": level})
                if delivered:
                    if len(self._pending_notes) > 200:   # nobody answers: the oldest go
                        for old in list(self._pending_notes)[:100]:
                            del self._pending_notes[old]
                    self._pending_notes[note_id] = {"session": sid, "title": title, "message": message, "level": level,
                                                    "at": self._mono()}
            if not delivered and self.sessions is not None:
                self.sessions.send_message(sid, title, message, timeout=60, critical=level == "critical")

    def _notified(self, session_id: int, message: dict[str, Any]) -> None:
        """The agent's answer to a notification: how it reached the user."""
        note = self._pending_notes.get(str(message.get("id")))
        if note is None or note["session"] != session_id:
            return
        del self._pending_notes[str(message.get("id"))]
        via = message.get("via")
        if via == "none" or (via == "quiet" and note["level"] != "info"):
            self._notify_fallback(note)

    def _notify_fallback(self, note: dict[str, Any]) -> None:
        if self.sessions is not None:
            self.sessions.send_message(note["session"], note["title"], note["message"], timeout=60,
                                       critical=note["level"] == "critical")

    def _check_notes(self, mono: float) -> None:
        """A warning the agent did not acknowledge within a few seconds (hung, suspended, or an
        older agent that never answers) is shown by the service itself; anything else is dropped."""
        for note_id, note in list(self._pending_notes.items()):
            if mono - note["at"] < NOTIFY_ACK_SECONDS:
                continue
            del self._pending_notes[note_id]
            if note["level"] in ("warning", "critical"):
                self._notify_fallback(note)

    def _send_agent(self, session_ids: list[int], message: dict[str, Any]) -> int:
        if self.agent_server is None:
            return 0
        return sum(1 for sid in session_ids if self.agent_server.send(sid, message))

    # -- "ask for more time" ---------------------------------------------------------------
    # what keeps a user off the PC that more minutes cannot help with
    _NOT_FOR_BONUS = {"hours": "it is outside the allowed hours", "bedtime": "it is bedtime",
                      "manual": "access is paused"}

    def _time_request_options(self, user: str, st: Optional[TimeStatus] = None) -> list[int]:
        """The minutes ``user`` may ask for from the tray ([]: not offered).  Nothing is
        offered while the allowed hours, bedtime or a pause keep the user off: bonus
        minutes cannot help with those, and asking would only raise false hopes."""
        requests = self.cfg.time_limits.time_requests
        if not requests.enabled or not requests.options or not self.timekeeper.is_managed(user):
            return []
        if st is None:
            st = self._status(user, self.clock())
        if st.limiting_factor in self._NOT_FOR_BONUS:
            return []
        return [int(m) for m in requests.options]

    def pending_time_request(self, user: str) -> Optional[dict[str, Any]]:
        """The request ``user`` made that nobody answered yet: {"minutes", "at", "expires"} (wall time)."""
        pending = self.store.get_setting(user, SETTING_TIME_REQUEST)
        if not isinstance(pending, dict) or not isinstance(pending.get("minutes"), int) \
                or not isinstance(pending.get("expires"), (int, float)):
            return None
        return pending

    def _time_request_stale(self, pending: dict[str, Any], today: date) -> bool:
        """A request is for the day it was made on (``day``; older ones have none): after
        midnight approving it would credit the new day, so it has expired instead."""
        day = pending.get("day")
        return isinstance(day, str) and day != today.isoformat()

    def _time_request(self, session_id: int, minutes: Any) -> None:
        """A child asked for more time from the tray.  The tray shows nothing of its own, so
        every request is answered with a notification - also one that is not taken."""
        user = next((s.user for s in self._last_sessions if s.session_id == session_id), None)
        if user is None:
            return
        _ok, text = self._ask_for_time(user, minutes)
        self.notify_sessions([session_id], self.messages("more_title"), text, "info")

    def _ask_for_time(self, user: str, minutes: Any) -> tuple[bool, str]:
        """Note that ``user`` asks for ``minutes`` more (from the tray or the "My time" page) and
        tell Home Assistant.  Returns whether the request was taken and what to tell the user."""
        requests = self.cfg.time_limits.time_requests
        text = self.messages
        now_ts, today = self._wall(), self.clock().date()
        if isinstance(minutes, bool) or not isinstance(minutes, int) or minutes not in self._time_request_options(user):
            why = self._why_no_minutes(user) if self.timekeeper.is_managed(user) else None
            return False, (text("more_no_help", why=why) if why else text("more_unavailable"))
        if self.pending_time_request(user) is not None:
            return False, text("more_already")
        last = self.store.get_setting(user, SETTING_TIME_REQUEST_LAST)
        wait = requests.cooldown_minutes * 60 - (now_ts - last) if isinstance(last, (int, float)) else 0
        if 0 < wait <= requests.cooldown_minutes * 60:
            return False, text("more_cooldown", n=max(1, math.ceil(wait / 60)))
        count_key = f"{SETTING_TIME_REQUEST_COUNT}:{today.isoformat()}"
        asked = int(self.store.get_setting(user, count_key, 0) or 0)
        if requests.max_per_day > 0 and asked >= requests.max_per_day:
            return False, text("more_max")
        pending = {"minutes": minutes, "at": now_ts, "expires": now_ts + max(1, requests.expire_minutes) * 60,
                   "day": today.isoformat()}
        self.store.set_setting(user, SETTING_TIME_REQUEST, pending)
        self.store.set_setting(user, SETTING_TIME_REQUEST_LAST, now_ts)
        self.store.set_setting(user, count_key, asked + 1)
        self.store.log_event(user, "time_requested", f"{minutes} min")
        self._emit_user_event(user, "time_requested", minutes=minutes)
        return True, text("more_asked", minutes=minutes)

    def _why_no_minutes(self, user: str) -> Optional[str]:
        """Why more minutes would not let ``user`` back on (the allowed hours, bedtime, a pause),
        in the words the user is shown; None when minutes can help."""
        factor = self._status(user, self.clock()).limiting_factor or ""
        return self.messages("why_" + factor) if factor in self._NOT_FOR_BONUS else None

    def _expire_time_request(self, user: str, force: bool = False) -> None:
        """A request nobody answered in time - or by midnight of the day it was made - expires."""
        pending = self.pending_time_request(user)
        if pending is None:
            return
        if not force and self._wall() < pending["expires"] and not self._time_request_stale(pending, self.clock().date()):
            return
        self.store.delete_setting(user, SETTING_TIME_REQUEST)
        self.store.log_event(user, "time_request_expired", f"{pending['minutes']} min")
        self._emit_user_event(user, "time_request_expired", minutes=pending["minutes"])
        self.notify_sessions([s.session_id for s in self._last_sessions if s.user == user and s.state == "active"],
                             self.messages("more_title"), self.messages("more_expired"), "info")

    # -- agent status (tray tooltip) ---------------------------------------------
    def _push_agent_status(self, now: datetime, by_user: dict[str, list[SessionInfo]]) -> None:
        if self.agent_server is None:
            return
        # An agent counts what is the same for the whole PC (a game controller, "keep the display
        # on") as its own only when no other seat is in use.  It cannot always see the other seats
        # itself (inside an ASTER workplace Windows lists none), so it is told how many there are.
        seats = sum(1 for ss in by_user.values() for s in ss if s.state == "active")
        for user, sessions in by_user.items():
            if self.cfg.workplace_mode:
                self._push_workplace_status(user, sessions, now, seats)
                continue
            st = self._status(user, now)
            text, state = self._tray_status(user, st, now)
            offered = self._time_request_options(user, st)
            view = self._users.get(user)
            closed = list(view.closed) if view is not None and st.managed else []
            payload = {"type": "status", "text": text, "remaining_minutes": st.remaining_minutes,
                       "used_minutes": round(st.used_seconds / 60), "limit_minutes": st.limit_minutes,
                       "focus": st.focus_active, "time_requests": offered,   # what "Ask for more time" offers
                       # the icon's state (the agent used to guess it from the words of the text)
                       "state": state,
                       # "My time": the page with the user's own figures can be opened from the tray
                       "my_time": bool(st.managed and self.my_time_offered()),
                       # the last things that were closed, and why (the tray's "Why was it closed?")
                       "closed": closed}
            # remembered per seat, and forgotten when its agent (re)connects: every agent gets the
            # status that applies, not only the first seat or the first agent
            for s in sessions:
                others = seats - (s.state == "active")
                shown = (text, tuple(offered), others, state, payload["my_time"], tuple(c.get("at") for c in closed))
                if self._agent_status_sent.get(s.session_id) != shown and \
                        self.agent_server.send(s.session_id, dict(payload, other_seats=others)):
                    self._agent_status_sent[s.session_id] = shown

    def _tray_status(self, user: str, st: TimeStatus, now: datetime) -> tuple[str, str]:
        """The line the tray shows for ``user`` and the state of its icon (ok | warn | blocked |
        focus).  The line says *why* nothing is left - a week that is used up no longer reads
        "0 min left today"."""
        text = self.messages
        if not (st.managed and st.enforcing):
            return text("tray_no_limit"), "ok"
        eff = st.effective_remaining_seconds
        if st.manually_blocked:
            until = self.timekeeper.blocked_until(user)
            if until is not None:
                return text("tray_paused_until", time=f"{datetime.fromtimestamp(until, now.tzinfo):%H:%M}"), "blocked"
            return text("tray_paused"), "blocked"
        if st.limiting_factor == "bedtime":
            return text("tray_bedtime"), "blocked"
        if st.limiting_factor == "hours":
            return text("tray_hours"), "blocked"
        if st.limiting_factor == "weekly":
            return text("tray_week_used"), "blocked"
        if st.limiting_factor == "daily":
            return text("tray_day_used"), "blocked"
        if st.limiting_factor is not None:   # ("error": the time left cannot be worked out)
            return text("tray_none_left"), "blocked"
        if st.focus_active:
            return text("tray_focus", time=text.duration((st.focus_until or 0) - now.timestamp())), "focus"
        if eff is None:
            return text("tray_no_limit_today"), "ok"
        # (what is left of the week when that is less than what is left of the day)
        weekly = st.weekly_remaining_seconds is not None and st.weekly_remaining_seconds == eff \
            and (st.remaining_seconds is None or st.weekly_remaining_seconds < st.remaining_seconds)
        line = text("tray_left_week" if weekly else "tray_left_today", time=text.duration(eff))
        return line, ("blocked" if eff <= 0 else "warn" if eff <= 15 * 60 else "ok")

    def _push_workplace_status(self, user: str, sessions: list[SessionInfo], now: datetime, seats: int) -> None:
        """The tray in workplace mode: whether this user's activity is recorded right now."""
        recorded = self.records(user)
        recording = recorded and self.records(user, now)
        if not recorded:
            text = "Your activity is not recorded on this PC"
        elif recording:
            text = "Work activity is recorded"
        else:
            text = "Not recording now (outside work hours)"
        my_data = bool(recorded and self.cfg.workplace.my_data)
        # the agent tells the employee again when the hours they are recorded in change
        hours = hours_summary(self.wp) if recorded else None
        payload = {"type": "status", "text": text, "workplace": True, "recorded": recorded, "recording": recording,
                   "my_data": my_data, "work_hours": hours, "time_requests": []}
        for s in sessions:
            others = seats - (s.state == "active")
            shown = (text, (), others, my_data, hours)
            if self._agent_status_sent.get(s.session_id) != shown and \
                    self.agent_server.send(s.session_id, dict(payload, other_seats=others)):
                self._agent_status_sent[s.session_id] = shown

    def _handle_agent_message(self, session_id: int, message: dict[str, Any]) -> None:
        kind = message.get("type")
        if kind == "screenshot":
            info = self._pending_screenshots.pop(str(message.get("id")), None)
            if info is None or info["session"] != session_id:
                log.warning("unsolicited screenshot from session %s ignored", session_id)
                return
            user = info["user"]
            if message.get("error"):
                # the text comes from the user's own process: one short line, wherever it goes
                reason = _clean(message["error"], 200)
                log.warning("screenshot for %s failed: %s", user, reason)
                view = self._ensure_user(user)
                view.last_refusal = {"ts": time.time(), "action": "screenshot", "reason": reason}
                return
            try:
                data = base64.b64decode(message.get("data", ""))
            except (ValueError, TypeError):
                log.warning("bad screenshot payload from session %s", session_id)
                return
            # everything in the reply comes from the user's own process: never trust it for file names
            fmt = str(message.get("format", self.cfg.screenshots.format)).lower()
            if fmt not in ("jpeg", "png"):
                fmt = self.cfg.screenshots.format
            meta = {"ts": datetime.now().isoformat(timespec="seconds"), "session": session_id, "format": fmt,
                    "width": _int_or_none(message.get("width")), "height": _int_or_none(message.get("height")),
                    "bytes": len(data)}
            view = self._ensure_user(user)
            view.screenshot = meta
            view.screenshot_data = data
            if self.cfg.screenshots.save_to_disk:
                self._save_screenshot(user, data, fmt)
            self.store.log_event(user, "screenshot", f"{meta['width']}x{meta['height']} {len(data)} bytes")
            self._emit_user_event(user, "screenshot_taken", bytes=len(data))
        elif kind == "closed":
            self._close_result(session_id, message)
        elif kind == "lock_result":
            self._lock_result(session_id, message)
        elif kind == "notified":
            self._notified(session_id, message)
        elif kind == "time_request":
            self._time_request(session_id, message.get("minutes"))
        elif kind == "my_data":
            self._my_data_request(session_id)
        elif kind == "session_ending":
            self._session_ending(session_id, message.get("ending") is not False)
        elif kind == "oversized":
            # the agent sent a line the IPC refused - in practice a screenshot too large to carry
            for req_id, info in [(r, i) for r, i in self._pending_screenshots.items() if i["session"] == session_id]:
                del self._pending_screenshots[req_id]
                view = self._ensure_user(info["user"])
                view.last_refusal = {"ts": time.time(), "action": "screenshot",
                                     "reason": "the screenshot was too large to transfer (lower screenshots.max_width or quality)"}
                log.warning("screenshot for %s was too large to transfer", info["user"])
                self.store.log_event(info["user"], "screenshot_failed", "too large to transfer")
        else:
            log.debug("agent message %s from session %s ignored", _clean(kind, 40), session_id)

    def _save_screenshot(self, user: str, data: bytes, fmt: str) -> None:
        folder = os.path.join(os.path.dirname(self.cfg.storage.path), "screenshots")
        try:
            os.makedirs(folder, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            ext = "jpg" if fmt == "jpeg" else fmt
            with open(os.path.join(folder, f"{slugify(user)}-{stamp}.{ext}"), "wb") as fh:
                fh.write(data)
            files = sorted(f for f in os.listdir(folder) if f.startswith(slugify(user) + "-"))
            for old in files[: max(0, len(files) - self.cfg.screenshots.keep)]:
                os.remove(os.path.join(folder, old))
        except OSError as exc:
            log.warning("could not save screenshot: %s", exc)
