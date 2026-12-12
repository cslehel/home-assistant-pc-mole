"""Per-app rules and focus mode, as the orchestrator enforces them.

The rule engine (``pcmole/rules.py``) decides; this is what carries a decision
out at every seat of a user - the notification, the request to close what is in
front and the escalation when it stays - and the user's rules as they are in
force: those of config.yaml with the ones made in Home Assistant and the block
list on top.

A part of :class:`pcmole.core.Orchestrator` (a mix-in: every method here is one of its methods).
"""
from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime
from typing import Any, Optional

from .config import AppRule, ConfigError, UserPolicy, parse_rule
from .models import Activity, SessionInfo
from .rules import RuleDecision, closable

from .corebase import (
    CLOSE_ESCALATE_SECONDS, CLOSE_REPEAT_SECONDS, SETTING_CUSTOM_RULES, UNKNOWN_SITE_CONFIRM_SECONDS, _clean,
    _int_or_none, _is_app_item, _iso,
)

log = logging.getLogger("pcmole.core")   # one logger for the orchestrator, whatever file a part is in


class ClosingMixin:
    # -- per-app rules & focus mode ----------------------------------------------------
    def _enforce_rules(self, now: datetime, by_user: dict[str, list[SessionInfo]]) -> None:
        for user, sessions in by_user.items():
            self._step(f"rules of {user}", self._enforce_user, user, now, sessions)

    def _enforce_user(self, user: str, now: datetime, sessions: list[SessionInfo]) -> None:
        """Rules and focus mode for every seat of ``user`` an agent reports on - with two
        sessions of the same user (multiseat) the second is enforced as well, not only the
        "best" one.  The rule time itself is counted once per user (``_track_user``)."""
        view = self._users[user]
        previous, view.closings = view.closings, {}   # put back below while the same window is still there
        policy = self._effective_policy(user, self.timekeeper.policy_for(user))
        if policy is None or policy.unlimited:
            return
        best = self._pick_session(sessions)
        seats = [s for s in sessions if s.state == "active" and s.report is not None]
        if not seats:
            return
        seats.sort(key=lambda s: s is not best)   # the main seat first: it gets the notifications that are due
        st = self._status(user, now)
        focus_active = st.focus_active
        if not (policy.rules or focus_active):
            return
        extra_allow = self.timekeeper.focus_extra_allow(user) if focus_active else None
        for seat in seats:
            activity = view.activity if seat is best else self._session_activity(seat)
            # Our own agent in front (its tray menu) is never closed or warned about.  It is told by
            # the process id we started - not by its name, and not by a pid the agent claims.
            fg = seat.report.foreground
            slot = self._agents.get(seat.session_id)
            agent_pid = getattr(slot.handle, "pid", None) if slot is not None and slot.handle is not None else None
            decisions = self.rules.tick(
                user, policy, now, activity, focus_active=focus_active, focus_extra_allow=extra_allow,
                enforcing=st.enforcing, agent_foreground=bool(fg is not None and agent_pid and fg.pid == agent_pid),
                unknown_site_pending=self._unknown_site_pending(seat.session_id, fg, activity, focus_active),
            )
            if seat.session_id in previous:
                view.closings[seat.session_id] = previous[seat.session_id]
            closed = False
            for decision in decisions:
                try:
                    closed = self._apply_decision(user, seat, decision, closed, activity) or closed
                except Exception:  # noqa: BLE001
                    log.exception("rule decision %s for %s failed", decision.slug, user)
            if not closed:
                view.closings.pop(seat.session_id, None)

    def _unknown_site_pending(self, session_id: int, fg: Any, activity: Activity, focus_active: bool = True) -> bool:
        """Has the browser window in front had an unknown site - or one only guessed from its
        title - only for a moment?

        The agent's first read of a page or a web app can fail or come late; focus mode waits
        UNKNOWN_SITE_CONFIRM_SECONDS for the same window (process, and app id when there
        is one - not the title, which a page can keep changing) before closing it.  A
        read with a site in between ends the wait; a window that stays unknown is closed."""
        if not focus_active or not (activity.site_unknown or activity.site_guessed) or fg is None:
            self._unknown_sites.pop(session_id, None)   # the wait starts afresh with focus mode
            return False
        window = (fg.pid, (fg.name or "").lower(), activity.app_id)
        mono = self._mono()
        seen = self._unknown_sites.get(session_id)
        # a record not looked at for a while (focus was off, no rules ran) is not continuous
        stale = seen is not None and not 0 <= mono - seen[2] <= UNKNOWN_SITE_CONFIRM_SECONDS + 2 * self.cfg.time_limits.tick_seconds
        if seen is None or seen[0] != window or stale:
            self._unknown_sites[session_id] = (window, mono, mono)
            return True
        self._unknown_sites[session_id] = (window, seen[1], mono)
        return mono - seen[1] < UNKNOWN_SITE_CONFIRM_SECONDS

    def _apply_decision(self, user: str, session: SessionInfo, decision: RuleDecision, closed: bool = False,
                        activity: Optional[Activity] = None) -> bool:
        """Carry out one decision of the rule engine; True when it asked for a window to be closed."""
        fg = session.report.foreground if session.report else None
        if decision.notify:
            self.notify_sessions([session.session_id], decision.title, decision.message, decision.level)
            if decision.minutes_left == 0 or decision.source == "focus":
                self._emit_user_event(user, "app_limit_reached", rule=decision.slug, source=decision.source,
                                      app=decision.app, action=decision.kind)
        if closed or decision.kind != "close" or fg is None or not fg.name or not closable(fg.name):
            return False
        self._close_window(user, session, fg, decision, activity)
        return True

    def _close_window(self, user: str, session: SessionInfo, fg: Any, decision: RuleDecision,
                      activity: Optional[Activity] = None) -> None:
        """Ask the agent to close what is in front - and keep at it.

        The request is repeated on every tick for as long as the window stays, but the
        ``app_closed`` event and the log line are written once per window.  When it is still
        there after CLOSE_ESCALATE_SECONDS, or the agent says it could not do it, the next
        step follows: the whole program instead of the tab, then locking the seat
        (``app_close_failed``) - a window that cannot be closed must not stay usable."""
        view = self._users[user]
        mono = self._mono()
        activity = activity or view.activity
        key = (session.session_id, fg.name.lower(), fg.pid, activity.domain if decision.close_tab else None)
        closing = view.closings.get(session.session_id)
        if closing is None or closing["key"] != key:
            closing = view.closings[session.session_id] = {
                "key": key, "step": "tab" if decision.close_tab else "process", "since": mono,
                "failed": 0, "announced": False, "session": session.session_id}
        elif closing["step"] != "lock" and (mono - closing["since"] >= CLOSE_ESCALATE_SECONDS or closing["failed"] >= 2):
            closing.update(step="process" if closing["step"] == "tab" else "lock", since=mono, failed=0, announced=False,
                           asked=None)
        if closing["step"] == "lock":
            if not closing["announced"]:
                closing["announced"] = True
                log.warning("%s could not be closed for %s; locking session %s", fg.name, user, session.session_id)
                self.store.log_event(user, "app_close_failed", f"{fg.name} rule={decision.slug}")
                self._emit_user_event(user, "app_close_failed", rule=decision.slug, app=fg.name)
            self._lock_session(session.session_id, enforce=True)
            return
        # Not again on a tick the agent's own answer woke: the report it would act on is from before
        # the close, and "nothing there to close" would count as a failure (tab, browser, lock in 0.2 s).
        asked = closing.get("asked")
        if asked is not None and mono - asked < max(CLOSE_REPEAT_SECONDS, self.cfg.agent.poll_seconds + 0.5):
            return
        tab = closing["step"] == "tab"
        message = {"type": "close", "pid": fg.pid, "name": fg.name, "title": fg.title, "tab": tab, "reason": decision.title}
        if fg.created:
            message["created"] = fg.created   # the agent only touches the process that was reported, not a reused pid
        if not self._send_agent([session.session_id], message):
            log.info("cannot close %s for %s: no agent in session %s", fg.name, user, session.session_id)
            return
        closing["asked"] = mono
        if not closing["announced"]:
            closing["announced"] = True
            self.store.log_event(user, "app_close", f"{fg.name} ({'tab' if tab else 'process'}) rule={decision.slug}")
            self._emit_user_event(user, "app_closed", rule=decision.slug, app=fg.name, tab=tab)
            # the answer to "why was that closed?": the tray, the "My time" page, Home Assistant
            view.closed.append({"at": _iso(self._wall(), self.clock().tzinfo),
                                "what": _clean(activity.domain or fg.name, 80), "reason": _clean(decision.message, 200),
                                "rule": decision.slug, "source": decision.source, "tab": tab})
            self._agent_status_sent.pop(session.session_id, None)   # the tray's list is sent again

    def _close_result(self, session_id: int, message: dict[str, Any]) -> None:
        """The agent's answer to a close request: a failure brings the next step forward."""
        result = _clean(message.get("result"), 40)
        log.info("agent in session %s closed %s (%s)", session_id, _clean(message.get("name"), 80), result)
        # "error": the agent could not even read the request (malformed) - nothing was closed,
        # which is a failure like any other and brings the next step forward
        failed = result in ("tab_failed", "noop", "refused", "terminated 0", "error") \
            or result.startswith(("refused", "failed", "error"))
        pid = _int_or_none(message.get("pid"))
        if not failed:
            return
        for view in self._users.values():
            # only the answer to the request a rule made (same seat, same process) counts; an
            # "error" may come without the pid (it could not be read): then the seat is enough
            closing = view.closings.get(session_id)
            if closing is not None and (closing["key"][2] == pid or (not pid and result.startswith("error"))):
                closing["failed"] += 1

    # -- rules made or changed from Home Assistant ------------------------------------------
    def _custom_rules(self, user: str) -> dict[str, AppRule]:
        """Rules stored for ``user`` from Home Assistant, by slug (parsed once, until they change)."""
        cached = self._custom_rules_cache.get(user)
        if cached is not None:
            return cached
        stored = self.store.get_setting(user, SETTING_CUSTOM_RULES, {})
        rules: dict[str, AppRule] = {}
        for slug, definition in (stored.items() if isinstance(stored, dict) else []):
            try:
                rule = parse_rule(definition, f"user {user!r}: rules from Home Assistant")
            except ConfigError as exc:
                log.warning("ignoring a stored rule: %s", exc)
                continue
            if rule.slug == slug:
                rules[slug] = rule
        self._custom_rules_cache[user] = rules
        return rules

    def _rules_policy(self, user: str, policy: Optional[UserPolicy]) -> Optional[UserPolicy]:
        """The user's policy with the rules from Home Assistant applied: one of them replaces
        the configured rule of the same name, the others are added.  These are the rules
        that have entities; :meth:`_effective_policy` adds the block list on top."""
        if policy is None or policy.unlimited:
            return policy
        custom = self._custom_rules(user)
        if not custom:
            return policy
        cached = self._rules_policy_cache.get(user)
        if cached is not None and cached[0] is policy and cached[1] is custom:
            return cached[2]
        configured = {r.slug for r in policy.rules}
        merged = replace(policy, rules=[custom.get(r.slug, r) for r in policy.rules]
                         + [r for slug, r in custom.items() if slug not in configured])
        self._rules_policy_cache[user] = (policy, custom, merged)
        return merged

    def user_rules_policy(self, user: str) -> Optional[UserPolicy]:
        return self._rules_policy(user, self.timekeeper.policy_for(user))

    def _effective_policy(self, user: str, policy: Optional[UserPolicy]) -> Optional[UserPolicy]:
        """The user's policy with the rules from Home Assistant, plus one always-blocked rule
        per item blocked from Home Assistant."""
        policy = self._rules_policy(user, policy)
        if policy is None:
            return None
        items = tuple(self.blocked_items(user))
        if not items:
            return policy
        cached = self._policy_cache.get(user)
        if cached is not None and cached[0] is policy and cached[1] == items:
            return cached[2]
        extra = [AppRule(name=f"Blocked {item}", apps=[item] if _is_app_item(item) else [],
                         sites=[] if _is_app_item(item) else [item], blocked=True, warn_at_minutes=[],
                         message=self.messages("blocked_item", item=item)) for item in items]
        merged = replace(policy, rules=list(policy.rules) + extra)
        self._policy_cache[user] = (policy, items, merged)
        return merged
