"""The page for the person at the PC.

Workplace mode has "My activity": every employee opens their own figures from the
tray.  Parental mode has "My time": what is left today and this week, when
bedtime is, which programs have a limit and how much of it is used, why
something was closed - and the place to ask for more time, or to type a code a
parent read out from their phone when Home Assistant cannot be reached.

Both are the same mechanism: a server on 127.0.0.1 only, and a link the service
hands to the agent of the user's own session.  Whose figures a link shows is
decided by the session the (authenticated) agent belongs to; the link names
nobody.

A part of :class:`pcmole.core.Orchestrator` (a mix-in: every method here is one of its methods).
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Any, Optional

from .corebase import _clean, _hhmm, _iso
from .schedule import day_schedule
from .store import Store
from .totp import clean_code, decode_secret, matching_step
from .workplace import MY_DATA_PATH

log = logging.getLogger("pcmole.core")   # one logger for the orchestrator, whatever file a part is in

CODE_FAILURES = 5              # wrong codes of one user ...
CODE_WINDOW_SECONDS = 600.0    # ... within this long: no code is taken from that user for as long again
MAX_EXPORT_DAYS = 366


def used_codes_key(day: date) -> str:
    """The codes redeemed on ``day`` ("<minutes>:<time step>"), kept so that each works once."""
    return f"offline_codes_used:{day.isoformat()}"


class MyTimeMixin:
    # -- the link ------------------------------------------------------------------------------
    def _my_data_request(self, session_id: int) -> None:
        """Somebody chose "My activity" / "My time" in the tray: their agent gets a link to the page.

        Whose figures the link shows is decided here, by the session the (authenticated)
        agent belongs to - nothing the agent says names the user."""
        session = self._session_by_id(session_id)
        slot = self._agents.get(session_id)
        user = session.user if session is not None else (slot.user if slot is not None else None)
        url, error = self._my_page_link(user)
        if url is None:
            self._send_agent([session_id], {"type": "my_data", "error": error})
            return
        if self._send_agent([session_id], {"type": "my_data", "url": url}):
            log.info("\"%s\" opened for %s (session %s)", "My activity" if self.cfg.workplace_mode else "My time",
                     user, session_id)

    def _my_page_link(self, user: Optional[str]) -> tuple[Optional[str], Optional[str]]:
        """``(address, None)`` of a new link to ``user``'s page, or ``(None, why there is none)``."""
        error = None
        server = self.my_data_server
        if self.cfg.workplace_mode:
            if not self.cfg.workplace.my_data:
                error = "The \"My activity\" page is not available on this PC."
            elif not user or not self.records(user):
                error = "Your activity is not recorded on this PC."
        elif not self.cfg.time_limits.my_time:
            error = self.messages("page_not_available")
        elif not user or not self.timekeeper.is_managed(user):
            error = self.messages("page_no_limit_account")
        if error is None and server is None:
            error = self.messages("page_later")
        if error is not None or user is None or server is None:
            return None, error
        token = self.my_data_links.issue(user)
        return f"http://127.0.0.1:{server.port}{MY_DATA_PATH}?t={token}", None

    def my_page_link(self, user: str) -> dict[str, Any]:
        """The ``my_page_link`` command: a link to ``user``'s page for somebody who may send
        commands.  It shows nothing the API does not already serve to that token, and what the
        page can do (ask for time, redeem a parent's code) grants nothing by itself.  For tests
        that drive the page (the user simulator) and for a dashboard that shows it; the address
        is on 127.0.0.1 - it opens on the PC itself only."""
        url, error = self._my_page_link(user)
        if url is None:
            return {"ok": False, "error": error}
        self.store.log_event(user, "my_page_link", "My activity" if self.cfg.workplace_mode else "My time")
        return {"ok": True, "url": url, "hours": round(self.my_data_links.ttl / 3600)}

    def api_my_data(self, token: Optional[str]) -> Optional[dict[str, Any]]:
        """The figures behind a link; None when it is no (valid) link."""
        user = self.my_data_links.user(token)
        if user is None:
            return None
        with self._lock:
            if self.cfg.workplace_mode:
                return dict(self.my_data(user, self.clock()), kind="activity")
            if not self.cfg.time_limits.my_time or not self.timekeeper.is_managed(user):
                return None
            return self.my_time(user, self.clock())

    # -- "My time" -------------------------------------------------------------------------------
    def my_time(self, user: str, now: datetime) -> dict[str, Any]:
        """What a limited user sees of themselves."""
        tk = self.timekeeper
        st = self._status(user, now)
        policy = tk.policy_for(user)
        view = self._ensure_user(user)
        text, state = self._tray_status(user, st, now)
        effective = self._effective_policy(user, policy)
        rules = []
        for rule, status in zip(effective.rules, self.rules.statuses(user, effective, now, view.activity)):
            if not status.enabled:
                continue
            windows = rule.allowed_windows.get(now.weekday(), [])
            rules.append({
                "name": rule.name, "state": status.state, "blocked": rule.blocked,
                "apps": list(rule.apps), "sites": list(rule.sites), "categories": list(rule.categories),
                "limit_minutes": status.limit_minutes, "used_minutes": round(status.used_seconds / 60, 1),
                "remaining_minutes": status.remaining_minutes,
                "weekly_limit_minutes": status.weekly_limit_minutes,
                "weekly_remaining_minutes": status.weekly_remaining_minutes,
                "hours_today": ", ".join(f"{_hhmm(s)}-{_hhmm(e)}" for s, e in windows if e > s) or None,
            })
        sessions = [s for s in self._last_sessions if s.user == user]
        return {
            "kind": "time", "user": user, "name": policy.label if policy else user, "device": self.cfg.device.name,
            "date": now.date().isoformat(), "now": now.isoformat(timespec="minutes"),
            "status": text, "state": state,
            "enforcing": st.enforcing,
            "limit_minutes": st.limit_minutes, "used_minutes": round(st.used_seconds / 60, 1),
            "remaining_minutes": st.remaining_minutes, "bonus_minutes": round(st.bonus_seconds / 60),
            "weekly_limit_minutes": st.weekly_limit_minutes,
            "weekly_used_minutes": round(st.weekly_used_seconds / 60, 1),
            "weekly_remaining_minutes": st.weekly_remaining_minutes,
            "out_of_time": st.out_of_time, "limiting_factor": st.limiting_factor,
            "focus": {"active": st.focus_active, "until": _iso(st.focus_until, now.tzinfo) if st.focus_until else None,
                      "pauses_limit": st.focus_pauses_limit, "message": policy.focus.message if policy else None},
            "schedule": day_schedule(tk, user, now),
            "rules": rules,
            "blocked": self.blocked_items(user),
            "closed": list(view.closed)[::-1],        # newest first
            "time_request": self._time_request_payload(user, now),
            "request_options": self._time_request_options(user, st),
            "offline_codes": bool(self.cfg.time_limits.offline_codes.enabled),
            "profile": tk.active_profile(user) or "normal",
            "history": self.store.history(user, 7, now.date()),
            "logged_in": any(s.logged_in for s in sessions),
            "link_hours": round(self.my_data_links.ttl / 3600),
            # the page's own texts in the language in force (it has the English ones built in)
            "labels": self.messages.group("page_"),
        }

    def api_my_action(self, token: Optional[str], action: str, data: Any) -> Optional[dict[str, Any]]:
        """What the "My time" page can ask for: more time (``request``, as from the tray) or
        the redeeming of a code (``code``).  None when the link is not one; otherwise
        ``{"ok", "message"}`` - the page shows the message."""
        user = self.my_data_links.user(token)
        if user is None:
            return None
        data = data if isinstance(data, dict) else {}
        with self._lock:
            if self.cfg.workplace_mode or not self.cfg.time_limits.my_time or not self.timekeeper.is_managed(user):
                return {"ok": False, "message": "Not available."}
            with self.store.said_by(f"{user} on the \"My time\" page"):
                if action == "request":
                    ok, message = self._ask_for_time(user, data.get("minutes"))
                elif action == "code":
                    ok, message = self._redeem_code(user, data.get("code"))
                else:
                    return {"ok": False, "message": "Not available."}
            self._push_soon()
        self._wake.set()
        return {"ok": ok, "message": message}

    # -- codes for when Home Assistant is not there -----------------------------------------------------
    def _redeem_code(self, user: str, typed: Any) -> tuple[bool, str]:
        """Check a code from a parent's authenticator app and grant what it stands for.

        The amount is told by which secret the code belongs to.  Each code works once,
        whoever types it; wrong codes are counted, and after ``CODE_FAILURES`` of them no
        code is taken from that user for ten minutes.  Nothing is granted - and the code is
        not used up - while bedtime, the allowed hours or a pause keep the user off: more
        minutes could not help with those."""
        codes = self.cfg.time_limits.offline_codes
        text = self.messages
        if not codes.enabled:
            return False, text("code_not_set_up")
        mono = self._mono()
        failures = [t for t in self._code_failures.get(user, []) if mono - t < CODE_WINDOW_SECONDS]
        self._code_failures[user] = failures
        if len(failures) >= CODE_FAILURES:
            wait = max(1, int((CODE_WINDOW_SECONDS - (mono - failures[0])) // 60) + 1)
            return False, text("code_too_many", n=wait)
        code = clean_code(typed)
        if code is None:
            return False, text("code_six_digits")
        now = self.clock()
        why = self._why_no_minutes(user)
        if why:
            return False, text("more_no_help", why=why)
        found: Optional[tuple[int, int]] = None
        for minutes, secret in codes.codes.items():
            step = matching_step(decode_secret(secret), code, self._wall(), codes.valid_seconds)
            if step is not None and found is None:
                found = (minutes, step)
        if found is None:
            failures.append(mono)
            self.store.log_event(user, "offline_code_wrong", f"{len(failures)} of {CODE_FAILURES}")
            if len(failures) >= CODE_FAILURES:
                log.warning("%s typed %d wrong codes for more time; none is taken for %d minutes",
                            user, len(failures), int(CODE_WINDOW_SECONDS // 60))
                self._emit_user_event(user, "offline_code_refused", attempts=len(failures))
            return False, text("code_wrong")
        minutes, step = found
        today = now.date()
        mark = f"{minutes}:{step}"
        for day in (today, today - timedelta(days=1)):   # (a code typed just before midnight, again just after)
            used = self.store.get_setting(Store.GLOBAL, used_codes_key(day), [])
            if isinstance(used, list) and mark in used:
                return False, text("code_used")
        used = self.store.get_setting(Store.GLOBAL, used_codes_key(today), [])
        used = [str(u) for u in used] if isinstance(used, list) else []
        self.store.set_setting(Store.GLOBAL, used_codes_key(today), used[-200:] + [mark])
        self._code_failures.pop(user, None)
        self.timekeeper.add_bonus_minutes(user, today, minutes, reason="offline code")
        self.store.log_event(user, "offline_code", f"{minutes} min")
        log.info("%s redeemed a code for %d minutes", user, minutes)
        self._emit_user_event(user, "offline_code_used", minutes=minutes)
        return True, text("more_granted", minutes=minutes)

    # -- export -----------------------------------------------------------------------------------------
    def export_usage(self, user: str, days: Any = 90, now: Optional[datetime] = None) -> dict[str, Any]:
        """What is recorded about ``user`` for the last ``days`` days (today included), day by
        day: the totals, and the programs, games and websites with their minutes.  The data is
        the family's - or, in workplace mode, the employee's - and was only reachable with a
        SQLite tool and administrator rights."""
        now = now or self.clock()
        try:
            count = int(float(days))
        except (TypeError, ValueError, OverflowError):
            count = 90
        count = max(1, min(count, MAX_EXPORT_DAYS, int(self.cfg.storage.retention_days)))
        end = now.date()
        start = end - timedelta(days=count - 1)
        rows = self.store.export_days(user, start, end)
        return {"user": user.lower(), "device": self.cfg.device.name, "from": start.isoformat(), "to": end.isoformat(),
                "mode": self.cfg.mode, "days": rows}

    def api_export(self, user: str, days: Any = 90) -> Optional[dict[str, Any]]:
        user = user.lower()
        with self._lock:
            if user not in self._users and self.cfg.user_policy(user) is None:
                return None
            return self.export_usage(user, days)

    def api_my_export(self, token: Optional[str], days: Any = 90) -> Optional[dict[str, Any]]:
        """The export of whoever a link belongs to (the download button of the page)."""
        user = self.my_data_links.user(token)
        if user is None:
            return None
        with self._lock:
            if self.cfg.workplace_mode and not self.records(user):
                return None
            return self.export_usage(user, days)

    def api_schedule(self, user: str) -> Optional[dict[str, Any]]:
        """Today as a list of spans (``GET /api/users/<user>/schedule``); None for an unknown
        user, ``{"managed": False}`` for one who is not limited."""
        user = user.lower()
        with self._lock:
            if user not in self._users and self.cfg.user_policy(user) is None:
                return None
            schedule = day_schedule(self.timekeeper, user, self.clock())
            if schedule is None:
                return {"user": user, "managed": False, "spans": []}
            return dict(schedule, managed=True, name=_clean(self.timekeeper.policy_for(user).label, 80))


def export_csv(export: dict[str, Any]) -> str:
    """An export as CSV: one row per day and figure - ``date,kind,name,minutes`` with the kinds
    total, gaming, browsing, app, game, site (and work, other, idle ... in workplace mode)."""
    import csv
    import io

    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(["date", "kind", "name", "minutes"])

    def safe(name: Any) -> str:
        # a name comes from the user's own programs and page titles: never a formula in a spreadsheet
        text = str(name)
        return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text

    for day in export.get("days", []):
        date_text = day["date"]
        for kind in ("total", "gaming", "browsing"):
            writer.writerow([date_text, kind, "", day.get(f"{kind}_minutes", 0)])
        for kind, key in (("app", "apps"), ("game", "games"), ("site", "sites"), ("work", "work")):
            for name, minutes in (day.get(key) or {}).items():
                writer.writerow([date_text, kind, safe(name), minutes])
    return out.getvalue()
