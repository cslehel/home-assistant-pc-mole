"""What the orchestrator publishes: the state of the PC and of every user.

The payloads the local API serves and pushes (``pc_payload``, ``user_payload``),
the entity catalog that goes with them, the usage report, the service's health
figures and the read-only half of the API backend.

A part of :class:`pcmole.core.Orchestrator` (a mix-in: every method here is one of its methods).
"""
from __future__ import annotations

import logging
import os
import sys
import time
from datetime import date, datetime, timedelta
from typing import Any, Optional

from . import __version__, usersim_relay
from .config import UserPolicy
from .entities import PC_TRIGGERS, USER_TRIGGERS, Entity, catalog_hash
from .models import Activity, SessionInfo
from .presence import user_state as presence_user_state
from .timekeeper import TimeStatus
from .workplace import OVERRIDABLE, app_is_work, hours_summary, in_work_hours, is_work, norm_app, site_verdict

from .corebase import (
    DAYS, MAX_PUBLISHED_TITLE, PRESENCE_KINDS, SETTING_BLOCKED_ITEMS, SETTING_WEEKLY_SUMMARY, _clean, _hhmm,
    _is_app_item, _iso, _public_url,
)
from .statekeys import RULES, Pc, Rule, User

log = logging.getLogger("pcmole.core")   # one logger for the orchestrator, whatever file a part is in


def _windows_by_day(windows: dict[int, list]) -> dict[str, str]:
    """Windows per day of the week as text, as config.yaml reads it back: ``{"mon": "07:00-20:00", ...}``
    ("any": no restriction, "never": none open that day)."""
    out = {}
    for i, day in enumerate(DAYS):
        day_windows = windows.get(i, [])
        out[day] = (", ".join(f"{s // 60:02d}:{s % 60:02d}-{e // 60:02d}:{e % 60:02d}" for s, e in day_windows if e > s)
                    or ("never" if day_windows else "any"))
    return out


class PayloadsMixin:
    def health(self) -> dict[str, Any]:
        return {
            "degraded": self._degraded or bool(self._down) or bool(self.config_problem)
                        or self.store.unavailable is not None,
            # the database: "ok", or what happened to it (it could not be opened and everything is
            # in memory; it was corrupt and a backup - or an empty one - took its place)
            "database": self._database_state(),
            # config.yaml could not be read (at start, or after an edit while the service ran):
            # the service runs on the last configuration that worked
            "config_problem": _clean(self.config_problem, 300) if self.config_problem else None,
            "tick_failures": self._stats["tick_failures"],
            "failed_ticks_in_a_row": self._failed_ticks_in_a_row,
            "failing_steps": dict(self._failing_steps),
            "not_started": {self._PART_NAMES[name]: error for name, (_part, _due, error) in self._down.items()},
            "last_good_tick": _iso(self._last_good_tick) if self._last_good_tick else None,
            "dropped_messages": self._stats["dropped_messages"],
        }

    def _database_state(self) -> str:
        store = self.store
        if store.unavailable is not None:
            return f"cannot be opened ({_clean(store.unavailable, 120)}): running from memory"
        if store.restored_from:
            return f"was corrupt: restored from the backup {os.path.basename(store.restored_from)}"
        if store.recovered_from:
            return f"was corrupt: started empty (the old file is {os.path.basename(store.recovered_from)})"
        return "ok"

    def workplace_details(self) -> dict[str, Any]:
        """What counts as work and when activity is recorded, as in force (the PC's state)."""
        wp = self.wp
        overrides = self.workplace_overrides()
        return {"apps": list(wp.work_apps), "sites": list(wp.work_sites), "categories": list(wp.work_categories),
                "work_hours": hours_summary(wp), "unknown_sites_are_work": wp.unknown_sites_are_work,
                "set_in_home_assistant": [key for key in OVERRIDABLE if key in overrides]}

    def _time_request_payload(self, user: str, now: datetime) -> Optional[dict[str, Any]]:
        pending = self.pending_time_request(user)
        if pending is None:
            return None
        return {"minutes": pending["minutes"], "at": _iso(pending.get("at"), now.tzinfo),
                "expires": _iso(pending["expires"], now.tzinfo)}

    def _stored_summary(self, user: str) -> dict[str, Any]:
        stored = self.store.get_setting(user, SETTING_WEEKLY_SUMMARY)
        return stored if isinstance(stored, dict) else {}

    def my_data(self, user: str, now: datetime) -> dict[str, Any]:
        """What an employee sees of themselves: exactly what is recorded about them."""
        wp = self.wp
        today = now.date()

        def minutes(kinds: dict[str, float]) -> dict[str, float]:
            return {f"{k}_minutes": round(kinds.get(k, 0.0) / 60, 1)
                    for k in ("work", "other", "idle", "away", "locked", "unknown")}

        days = [{"date": (today - timedelta(days=offset)).isoformat(),
                 **minutes(self.store.work_day(user, today - timedelta(days=offset)))}
                for offset in range(6, -1, -1)]
        week = minutes(self.store.work_range(user, self.timekeeper.week_start(today), today))
        browsers = {norm_app(b) for b in self.cfg.activity.browsers}
        apps = []
        for name, secs in self.store.top_apps(user, today, 25):
            label = name.split(":", 1)[-1]
            verdict = "browser" if norm_app(label) in browsers else ("work" if app_is_work(wp, label) else "other")
            apps.append({"name": label, "minutes": round(secs / 60, 1), "verdict": verdict})
        sites = [{"name": domain, "minutes": round(secs / 60, 1),
                  "verdict": site_verdict(wp, domain, self.classifier.site_category(domain))}
                 for domain, secs in self.store.top_sites(user, today, 25)]
        hours = None
        if wp.has_work_hours:
            hours = {day: ", ".join(f"{s // 60:02d}:{s % 60:02d}-{e // 60:02d}:{e % 60:02d}"
                                    for s, e in wp.work_windows.get(i, []) if e > s) or "off"
                     for i, day in enumerate(DAYS)}
        return {
            "user": user, "name": user, "device": self.cfg.device.name, "date": today.isoformat(),
            "recording": self.records(user, now), "excluded": not self.records(user),
            "in_work_hours": in_work_hours(wp, now),
            "today": days[-1], "days": days, "week": week,
            "apps": [a for a in apps if a["minutes"] >= 0.5], "sites": [s for s in sites if s["minutes"] >= 0.5],
            "declared": {"apps": list(wp.work_apps), "sites": list(wp.work_sites),
                         "categories": list(wp.work_categories), "unknown_sites_are_work": wp.unknown_sites_are_work},
            "work_hours": hours,
            "retention_days": self.cfg.storage.retention_days,
            "link_hours": round(self.my_data_links.ttl / 3600),
            "recorded": [
                "when you are logged in, and whether you are at the PC: active, idle (no input for a while), "
                "away or with the screen locked",
                "the name of the program in front (e.g. excel) and, in a browser, the website (e.g. github.com)",
                "time per day at work programs and websites and at other ones",
            ],
            "not_recorded": [
                "screenshots", "window titles, document or file names", "page addresses (only the website's name)",
                "what you type", "the titles of music or videos that play",
            ],
        }

    # ------------------------------------------------------------------
    # state for Home Assistant
    # ------------------------------------------------------------------
    def user_status(self, sessions: list[SessionInfo]) -> str:
        logged = [s for s in sessions if s.logged_in]
        if not logged:
            return "logged_off"
        active = [s for s in logged if s.state == "active"]
        if not active:
            return "disconnected"
        # (Windows' flag, or - when that says nothing or "no" - the seat's agent: the presence is
        # "away (locked)" then, and the status must not say "active" next to it.  Only what is
        # shown: what counts as time keeps going by Windows' flag, which a user cannot forge.)
        unlocked = [s for s in active if not (s.locked or (s.report is not None and s.report.locked))]
        if not unlocked:
            return "locked"
        states = [s.presence or "active" for s in unlocked]
        if any(st in ("active", "passive") for st in states):
            return "active"
        if any(st == "idle" for st in states):
            return "idle"
        return "away"

    def _payload(self, user: str, now: datetime, sessions: list[SessionInfo]) -> dict[str, Any]:
        """``user_payload``; inside a tick it is built once and shared by everything that reads it."""
        if self._tick_now is not now:
            return self.user_payload(user, now, sessions)
        payload = self._tick_payloads.get(user)
        if payload is None:
            payload = self._tick_payloads[user] = self.user_payload(user, now, sessions)
        return payload

    def user_payload(self, user: str, now: datetime, sessions: list[SessionInfo]) -> dict[str, Any]:
        st: TimeStatus = self._status(user, now)
        policy: Optional[UserPolicy] = self.timekeeper.policy_for(user)
        view = self._ensure_user(user)
        today = now.date()
        totals = self.store.usage(user, today)
        top_apps = self.store.top_apps(user, today, self.cfg.activity.top_n * 2)
        games = {a[5:]: round(s / 60, 1) for a, s in top_apps if a.startswith("game:")}
        # (a name without the "app:" / "game:" prefix - a row somebody else wrote - is a program,
        # as in the weekly summary: it must not cost the user's whole state)
        apps = {a.split(":", 1)[-1]: round(s / 60, 1) for a, s in top_apps}
        sites = {d: round(s / 60, 1) for d, s in self.store.top_sites(user, today, self.cfg.activity.top_n)}
        act = view.activity
        best = self._pick_session(sessions)
        report = best.report if best else None
        presence = self._presence.get(best.session_id) if best else None
        media = report.media if report else None
        unlimited = 1440
        presence_minutes = self.presence_today(user, now)
        payload: dict[str, Any] = {
            "user": user,
            "name": policy.label if policy else user,
            "date": today.isoformat(),
            "managed": st.managed,
            User.STATUS: self.user_status(sessions),
            User.PRESENCE: presence_user_state(sessions),
            User.PRESENCE_DETAILS: presence.to_dict() if presence else {"state": "none"},
            User.LOGGED_IN: any(s.logged_in for s in sessions),
            User.SESSIONS: [s.to_dict() for s in sessions],
            User.ACTIVITY: act.category,
            # no query string / fragment and a capped title: this goes to HA (and its history) on every push
            User.ACTIVITY_DETAILS: {User.APP: act.app, "exe": act.exe,
                                 "title": _clean(act.title, MAX_PUBLISHED_TITLE) if act.title else act.title,
                                 User.DOMAIN: act.domain, "url": _public_url(act.url),
                                 # a web app window whose address could not be read (domain only a guess)
                                 "site_unknown": act.site_unknown, "app_id": act.app_id,
                                 # what was closed lately, and why (newest last)
                                 "closed": list(view.closed)},
            User.APP: act.app,
            User.DOMAIN: act.domain,
            User.NOW_PLAYING: (media.label() or None) if media and media.is_playing else None,
            User.MEDIA: media.to_dict() if media else {},
            User.VOLUME: report.volume if report else None,
            User.MUTED: report.muted if report else None,
            # the seat's display as its agent sees it (None: no agent, or Windows did not say)
            User.DISPLAY_ON: (report.display_state != "off") if report and report.display_state else None,
            User.USED_MINUTES: round(totals.active / 60, 1),
            User.GAMING_MINUTES: round(totals.gaming / 60, 1),
            User.BROWSING_MINUTES: round(totals.browsing / 60, 1),
            User.WEEKLY_USED_MINUTES: round(st.weekly_used_seconds / 60, 1) if st.managed else round(self._week_used(user, today) / 60, 1),
            User.TOP_GAMES: games,
            User.TOP_APPS: dict(list(apps.items())[: self.cfg.activity.top_n]),
            User.TOP_APP: next(iter(apps), None),
            User.TOP_SITES: sites,
            User.HISTORY: self.store.history(user, self.cfg.activity.history_days, today),
            User.USAGE_RECENT: self._recent_usage_cached(user, now),
            User.IDLE_MINUTES_TODAY: presence_minutes.get("idle", 0.0),
            User.AWAY_MINUTES_TODAY: presence_minutes.get("away", 0.0),
            "locked_minutes_today": presence_minutes.get("locked", 0.0),
            "time_limits_enabled": self.timekeeper.global_enabled,
            "screenshot": view.screenshot,
            # a sign that the user worked around PC Mole (see _flag_tamper); stays until a parent clears it
            User.TAMPER: view.tamper is not None,
            # None for an account not checked (a parent, an excluded one): not "is no administrator"
            "administrator": (user in self._admin_accounts) if user in self._admin_monitored else None,
            User.TAMPER_REASON: view.tamper["reason"] if view.tamper else None,
            "tamper_at": _iso(view.tamper.get("ts"), now.tzinfo) if view.tamper else None,
            User.TAMPER_DETAILS: {"reason": view.tamper["reason"], "at": _iso(view.tamper.get("ts"), now.tzinfo),
                               "detail": view.tamper.get("detail") or None} if view.tamper else {},
        }
        if self.cfg.workplace_mode:
            payload.update(self._workplace_payload(user, now, act))
        if st.managed and policy is not None:
            weekday_default = policy.daily_limits.get(0)
            weekend_default = policy.daily_limits.get(5)
            focus_minutes = int(self.store.get_setting(user, "focus_minutes", policy.focus.default_minutes) or policy.focus.default_minutes)
            effective = self._effective_policy(user, policy)
            rule_statuses = self.rules.statuses(user, effective, now, act)
            break_status = self.breaks.status(user, policy.breaks, now.timestamp())
            blocked_items = self.blocked_items(user)
            custom = self._custom_rules(user)
            configured = {r.slug for r in policy.rules}
            rules = {}
            for rule, rs in zip(effective.rules, rule_statuses):
                d = rs.to_dict()
                d[Rule.STATE] = rs.state
                d[Rule.LIMIT_MINUTES] = unlimited if rs.limit_minutes is None else rs.limit_minutes
                d[Rule.WEEKLY_LIMIT] = rs.weekly_limit_minutes or 0
                if rule.definition:  # not for the block list's entries, which are no rules to edit
                    d["definition"] = rule.definition
                    d["source"] = ("config" if rs.slug not in custom else
                                   "config, changed in Home Assistant" if rs.slug in configured else "Home Assistant")
                rules[rs.slug] = d
            payload.update(
                {
                    User.REMAINING_MINUTES: st.remaining_minutes,
                    User.LIMIT_MINUTES: st.limit_minutes,
                    User.LIMIT_TODAY: unlimited if st.limit_minutes is None else st.limit_minutes,
                    User.WEEKDAY_LIMIT: st.weekday_limit if st.weekday_limit is not None else (unlimited if weekday_default is None else weekday_default),
                    User.WEEKEND_LIMIT: st.weekend_limit if st.weekend_limit is not None else (unlimited if weekend_default is None else weekend_default),
                    User.WEEKLY_LIMIT: st.weekly_limit_minutes or 0,
                    "weekly_limit_minutes": st.weekly_limit_minutes,
                    User.WEEKLY_REMAINING_MINUTES: st.weekly_remaining_minutes,
                    User.WEEKLY_DETAILS: {
                        "week_start": self.timekeeper.week_start(today).isoformat(),
                        User.LIMIT_MINUTES: st.weekly_limit_minutes,
                        User.USED_MINUTES: round(st.weekly_used_seconds / 60, 1),
                        User.REMAINING_MINUTES: st.weekly_remaining_minutes,
                        "other_pcs_today_minutes": round(st.external_used_seconds / 60, 1),
                    },
                    User.ROLLOVER_MINUTES: round(st.rollover_seconds / 60),
                    # the bonus that counts (with a shared budget: also what other PCs granted) and,
                    # for the number entity and the other PCs, what was granted on this PC alone
                    "bonus_minutes": round(st.bonus_seconds / 60),
                    User.BONUS_LOCAL_MINUTES: round(self.timekeeper.local_bonus_seconds(user, today) / 60, 1),
                    User.BEDTIME_EXTENSION_LOCAL_MINUTES: self.timekeeper.local_bedtime_extension_minutes(
                        user, self.timekeeper.bedtime_day(user, now)),
                    User.PROFILE: self.timekeeper.active_profile(user) or "normal",
                    "profiles": ["normal", *self.timekeeper.profile_names(user)],
                    User.TIME_REQUEST: self._time_request_payload(user, now),
                    User.TIME_REQUEST_MINUTES: (self.pending_time_request(user) or {}).get("minutes", 0),
                    User.WEEKLY_SUMMARY: self._stored_summary(user),
                    User.LAST_WEEK_MINUTES: self._stored_summary(user).get("total_minutes", 0),
                    User.EARNED_MINUTES: round(st.earned_seconds / 60),
                    User.ADD_MINUTES: 0,
                    User.LIMIT_ENABLED: st.limit_enabled,
                    User.BLOCKED: st.manually_blocked,
                    # a pause with an end of its own (block with minutes / until): when it is over
                    User.PAUSE_DETAILS: self._pause_details(user, st, now),
                    User.LOGIN_BLOCKED: st.block_desired,
                    User.IN_ALLOWED_HOURS: st.in_window,
                    # today's sign-in hours (the time entities; None: none today) and where they come from
                    **self._sign_in_payload(user, policy, st, today),
                    "grace_active": st.grace_active,
                    "out_of_time": st.out_of_time,
                    "limiting_factor": st.limiting_factor,
                    User.BEDTIME: _hhmm(st.bedtime_minute) if st.has_bedtime else "none",
                    User.PAST_BEDTIME: st.past_bedtime,
                    "bedtime_extension_minutes": st.bedtime_extension_minutes,
                    User.BEDTIME_DETAILS: {
                        "wake": _hhmm(st.wake_minute), User.BEDTIME: _hhmm(st.bedtime_minute),
                        "extension_minutes": st.bedtime_extension_minutes,
                        "auto_extension_minutes": st.bedtime_auto_extension_minutes,
                        User.REMAINING_MINUTES: None if st.bedtime_remaining_seconds is None else round(st.bedtime_remaining_seconds / 60),
                        "parent_present": self.timekeeper.parent_present,
                    } if st.has_bedtime else {},
                    User.FOCUS_ACTIVE: st.focus_active,
                    User.FOCUS_MINUTES: focus_minutes,
                    User.FOCUS_REMAINING_MINUTES: round(max(0.0, (st.focus_until or 0) - now.timestamp()) / 60) if st.focus_active else 0,
                    User.FOCUS_DETAILS: {
                        "source": st.focus_source,
                        "until": _iso(st.focus_until, now.tzinfo) if st.focus_until else None,
                        "pauses_limit": st.focus_pauses_limit,
                        "allow_apps": policy.focus.allow_apps, "allow_sites": policy.focus.allow_sites,
                        "allow_categories": policy.focus.allow_categories,
                        "allow_unknown_sites": policy.focus.allow_unknown_sites,
                        "extra_allow": self.timekeeper.focus_extra_allow(user) if st.focus_active else [],
                    },
                    User.BLOCKED_COUNT: len(blocked_items),
                    User.BLOCKED_DETAILS: {"items": blocked_items,
                                        "apps": [i for i in blocked_items if _is_app_item(i)],
                                        "sites": [i for i in blocked_items if not _is_app_item(i)]},
                    User.BREAKS_ENABLED: self.timekeeper.breaks_enabled(user, policy),
                    User.CONTINUOUS_MINUTES: break_status.get("continuous_minutes"),
                    User.BREAK_DETAILS: break_status,
                    RULES: rules,
                    User.LIMIT_DETAILS: {
                        User.LIMIT_MINUTES: st.limit_minutes,
                        "bonus_minutes": round(st.bonus_seconds / 60),
                        User.ROLLOVER_MINUTES: round(st.rollover_seconds / 60),
                        User.EARNED_MINUTES: round(st.earned_seconds / 60),
                        User.USED_MINUTES: round(st.used_seconds / 60, 1),
                        "window_remaining_minutes": None if st.window_remaining_seconds is None else round(st.window_remaining_seconds / 60),
                        "limit_today_override": st.limit_today_override,
                        "limiting_factor": st.limiting_factor,
                        "warn_at_minutes": policy.warn_at_minutes,
                        "action": policy.action,
                        "schedule": {day: policy.daily_limits.get(i) for i, day in enumerate(DAYS)},
                        "allowed_hours": {
                            day: ", ".join(f"{s // 60:02d}:{s % 60:02d}-{e // 60:02d}:{e % 60:02d}" for s, e in policy.allowed_windows.get(i, [])) or "any"
                            for i, day in enumerate(DAYS)
                        },
                        "sign_in_hours": _windows_by_day(self.timekeeper.sign_in_windows(user, policy)),
                        "bedtime_schedule": {day: _hhmm(policy.bedtime.get(i)) for i, day in enumerate(DAYS)} if policy.has_bedtime else None,
                        "block_method": self.cfg.time_limits.block_method,
                        "count_idle": policy.count_idle, "count_passive": policy.count_passive,
                        "pin_required": self.pin.enabled,
                        "last_refusal": view.last_refusal,
                        "rewards": [{"name": r.name, "minutes": r.minutes, "daily_max": r.daily_max,
                                     "claimed_today": self.timekeeper.reward_claims(user, r.slug, today)} for r in policy.rewards],
                    },
                }
            )
        return payload

    def _sign_in_payload(self, user: str, policy: UserPolicy, st: TimeStatus, today: date) -> dict[str, Any]:
        tk = self.timekeeper
        span = tk.sign_in_span(user, today.weekday(), policy)
        override = tk.sign_in_override(user)
        return {
            User.SIGN_IN_FROM: None if span is None else _hhmm(span[0]),
            User.SIGN_OUT_AT: None if span is None else _hhmm(span[1]),
            User.SIGN_IN_DETAILS: {
                "today": None if span is None else f"{_hhmm(span[0])}-{_hhmm(span[1])}",
                "within": st.in_sign_in_hours,
                "remaining_minutes": None if st.sign_in_remaining_seconds is None
                else round(st.sign_in_remaining_seconds / 60),
                "source": "config" if override is None else "Home Assistant",
                "schedule": _windows_by_day(tk.sign_in_windows(user, policy)),
            },
        }

    def _pause_details(self, user: str, st: TimeStatus, now: datetime) -> dict[str, Any]:
        until = self.timekeeper.blocked_until(user) if st.manually_blocked else None
        return {"until": _iso(until, now.tzinfo) if until is not None else None,
                "remaining_minutes": max(0, round((until - now.timestamp()) / 60)) if until is not None else None}

    def _workplace_payload(self, user: str, now: datetime, act: Activity) -> dict[str, Any]:
        """What workplace mode changes in a user's state: the program and the website in front
        but no window title, page address or media title, and the time split into work and
        other (and idle, away, locked) for today and the week."""
        wp = self.wp
        today = now.date()
        kinds = self.store.work_day(user, today)
        week = self.store.work_range(user, self.timekeeper.week_start(today), today)
        browsers = {norm_app(b) for b in self.cfg.activity.browsers}
        other_apps: dict[str, float] = {}
        for name, secs in self.store.top_apps(user, today, self.cfg.activity.top_n * 3):
            label = name.split(":", 1)[-1]
            # (a browser is judged by its websites, listed with those)
            if norm_app(label) not in browsers and not app_is_work(wp, label) and len(other_apps) < self.cfg.activity.top_n:
                other_apps[label] = round(secs / 60, 1)
        other_sites: dict[str, float] = {}
        for domain, secs in self.store.top_sites(user, today, self.cfg.activity.top_n * 3):
            if site_verdict(wp, domain, self.classifier.site_category(domain)) == "other" \
                    and len(other_sites) < self.cfg.activity.top_n:
                other_sites[domain] = round(secs / 60, 1)
        return {
            User.ACTIVITY_DETAILS: {User.APP: act.app, User.DOMAIN: act.domain, "site_unknown": act.site_unknown,
                                 "work": is_work(wp, act) if act.is_active else None},
            User.NOW_PLAYING: None,
            User.MEDIA: {},
            User.WORK_MINUTES: round(kinds.get("work", 0.0) / 60, 1),
            User.OTHER_MINUTES: round(kinds.get("other", 0.0) / 60, 1),
            User.WORK_DETAILS: {
                "recording": self.records(user, now),
                "in_work_hours": in_work_hours(wp, now),
                "idle_minutes": round(kinds.get("idle", 0.0) / 60, 1),
                "away_minutes": round(kinds.get("away", 0.0) / 60, 1),
                "locked_minutes": round(kinds.get("locked", 0.0) / 60, 1),
                "unknown_minutes": round(kinds.get("unknown", 0.0) / 60, 1),
                "week_work_minutes": round(week.get("work", 0.0) / 60, 1),
                "week_other_minutes": round(week.get("other", 0.0) / 60, 1),
                "week_idle_minutes": round(week.get("idle", 0.0) / 60, 1),
            },
            User.OTHER_DETAILS: {"apps": other_apps, "sites": other_sites},
        }

    def usage_report(self, user: str, hours: Optional[float] = None, now: Optional[datetime] = None,
                     limit: int = 25) -> dict[str, Any]:
        """Applications, games and websites ``user`` used in the last ``hours`` hours, longest first.

        Usage is recorded per clock hour, so the window starts at the full hour ``hours`` ago
        (``from``); minutes are time in the foreground while the user was active."""
        now = now or self.clock()
        hours = float(self.cfg.activity.report_hours if hours is None else hours)
        hours = max(1.0, min(hours, 336.0))
        since = (now - timedelta(hours=hours)).replace(minute=0, second=0, microsecond=0)
        usage = self.store.recent_usage(user, since)

        def ranked(kind: str) -> dict[str, float]:
            items = sorted(usage.get(kind, {}).items(), key=lambda kv: kv[1], reverse=True)[:max(1, limit)]
            return {name: round(secs / 60, 1) for name, secs in items if secs >= 30}

        apps_seconds = sum(usage.get("app", {}).values()) + sum(usage.get("game", {}).values())
        presence = usage.get("presence", {})
        return {
            "user": user, "hours": round(hours, 1),
            "from": since.isoformat(timespec="minutes"), "to": now.isoformat(timespec="minutes"),
            "total_minutes": round(apps_seconds / 60, 1),
            "website_minutes": round(sum(usage.get("site", {}).values()) / 60, 1),
            # where the logged-in time went: at the PC (active), watching / listening (passive),
            # no input for a while (idle), gone (away), screen locked
            **{f"{kind}_minutes": round(presence.get(kind, 0.0) / 60, 1) for kind in PRESENCE_KINDS},
            "apps": ranked("app"), "games": ranked("game"), "sites": ranked("site"),
        }

    def presence_today(self, user: str, now: datetime) -> dict[str, float]:
        """Minutes per presence state since midnight (refreshed at most once a minute)."""
        cached = self._presence_cache.get(user)
        stamp = time.monotonic()
        if cached is None or stamp - cached[0] >= 60 or cached[1] != now.date():
            midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
            seconds = self.store.recent_usage(user, midnight).get("presence", {})
            cached = (stamp, now.date(), {kind: round(seconds.get(kind, 0.0) / 60, 1) for kind in PRESENCE_KINDS})
            self._presence_cache[user] = cached
        return cached[2]

    # -- apps / websites blocked from Home Assistant -----------------------------------------
    def blocked_items(self, user: str) -> list[str]:
        value = self.store.get_setting(user, SETTING_BLOCKED_ITEMS, [])
        return [str(v) for v in value] if isinstance(value, list) else []

    def _recent_usage_cached(self, user: str, now: datetime) -> dict[str, Any]:
        """The report for the state payload, refreshed at most once a minute (it is a database query)."""
        cached = self._report_cache.get(user)
        stamp = time.monotonic()
        if cached is None or stamp - cached[0] >= 60 or cached[1].get("hours") != float(self.cfg.activity.report_hours):
            cached = (stamp, self.usage_report(user, now=now, limit=self.cfg.activity.top_n * 2))
            self._report_cache[user] = cached
        return cached[1]

    def _week_used(self, user: str, today: date) -> float:
        return self.store.usage_range(user, self.timekeeper.week_start(today), today).active

    def pc_payload(self, sessions: list[SessionInfo]) -> dict[str, Any]:
        snap: dict[str, Any] = {}
        if self.telemetry is not None:
            try:
                snap = self.telemetry.snapshot()
            except Exception:  # noqa: BLE001
                log.exception("telemetry snapshot failed")
        readings = self.hwsensors.latest() if self.hwsensors is not None else []
        for r in readings:
            snap[f"hw_{r.key}"] = r.value
        snap["hw_sensor_count"] = len(readings)
        if self.devices is not None:
            try:
                snap.update(self.devices.snapshot())
            except Exception:  # noqa: BLE001
                log.exception("device snapshot failed")
        if self.winupdate is not None:
            try:
                snap.update(self.winupdate.snapshot())
            except Exception:  # noqa: BLE001
                log.exception("windows update snapshot failed")
        if self.updater is not None:
            try:
                snap.update(self.updater.snapshot())
            except Exception:  # noqa: BLE001
                log.exception("self-update snapshot failed")
        active = [s for s in sessions if s.state == "active"]
        snap["device_name"] = self.cfg.device.name
        snap[Pc.ACTIVE_SESSIONS] = len(active)
        snap[Pc.SESSIONS] = [s.to_dict() for s in sessions]
        users = sorted({s.user for s in sessions if s.logged_in})
        snap[Pc.LOGGED_IN_USERS] = ", ".join(users) if users else "none"
        snap[Pc.ANY_USER_ACTIVE] = any(not s.locked for s in active)
        snap[Pc.ANYONE_PRESENT] = any(s.presence in ("active", "passive") for s in active)
        snap[Pc.TIME_LIMITS_ENABLED] = self.timekeeper.global_enabled
        # tells the Home Assistant integration to pass this PC the usage of the other PCs
        snap["shared_budget"] = bool(self.cfg.time_limits.shared_budget and self.fleet is not None)
        snap[Pc.PARENT_PRESENT] = self.timekeeper.parent_present
        snap["parent_pin_enabled"] = self.pin.enabled
        snap[Pc.PARENT_UNLOCKED] = self.pin.unlocked()
        snap[Pc.PARENT_PIN_STATE] = ""
        snap["pin_last_refusal"] = self._pin_notice
        snap[Pc.SERVICE_STATUS] = "running"
        until = self.usersim_relay_until()
        snap[Pc.USERSIM_RELAY] = until is not None
        snap[Pc.ADMIN_ACCOUNT] = bool(self._admin_accounts)
        snap[Pc.ADMIN_ACCOUNT_DETAILS] = {"accounts": list(self._admin_accounts),
                                         "checked": _iso(self._admin_checked, self.clock().tzinfo)
                                         if self._admin_checked else None}
        snap[Pc.USERSIM_RELAY_DETAILS] = {"until": _iso(until, self.clock().tzinfo) if until else None,
                                         "hours": usersim_relay.DEFAULT_HOURS}
        snap[Pc.MODE] = self.cfg.mode
        if self.cfg.workplace_mode:
            details = self.workplace_details()
            snap[Pc.WORKPLACE_DETAILS] = details
            snap[Pc.WORKPLACE_HOURS] = details["work_hours"]
            snap[Pc.WORKPLACE_WORK_COUNT] = len(details["apps"]) + len(details["sites"]) + len(details["categories"])
        snap[Pc.SERVICE_INFO] = {
            "version": __version__,
            Pc.MODE: self.cfg.mode,
            "python": sys.version.split()[0],
            "started": datetime.fromtimestamp(self._started_at).isoformat(timespec="seconds"),
            "ticks": self._stats["ticks"],
            "events": self._stats["events"],
            "agents_connected": sorted(self.agent_server.connected_sessions()) if self.agent_server else [],
            "hw_backend": getattr(getattr(self.hwsensors, "backend", None), "name", None),
            "gpu_backend": getattr(getattr(self.telemetry, "gpu", None), "name", None),
            "config": self.cfg.source_path,
            "block_method": self.cfg.time_limits.block_method,
            "multiseat": self._multiseat(),
            # what happens to a seat whose agent stays away: "off", "lock" or "logoff"
            "agent_required": self.cfg.agent.required,
            # the zone the service keeps to: configured, else pinned at the first run (_pin_zone)
            "time_zone": self.cfg.time_limits.time_zone
                         or (f"{self._pinned_zone} (pinned)" if self._own_clock and self._pinned_zone else "local"),
            "managed_users": self.timekeeper.managed_users(),
            "device_name": self.cfg.device.name,
            "restart_needed": self._restart_needed,
            "database": self._database_state(),
            "api": (f"{'https' if self.cfg.api.tls_cert and self.cfg.api.tls_key else 'http'}://"
                    f"{self.cfg.api.host}:{self.cfg.api.port}/") if self.api is not None else None,
            "pin": self.pin.status(),
        }
        # health of the service itself (see _finish_tick) and the version of the entity catalog
        health = self.health()
        snap[Pc.DEGRADED] = health["degraded"]
        snap[Pc.TICK_FAILURES] = health["tick_failures"]
        snap[Pc.LAST_GOOD_TICK] = health["last_good_tick"]
        snap[Pc.HEALTH] = health
        snap["config_problem"] = health["config_problem"]
        # what config.yaml was warned about when it was last read (a misspelt setting ...)
        snap[Pc.CONFIG_WARNINGS] = len(self.cfg.warnings)
        snap[Pc.CONFIG_WARNING_DETAILS] = {"warnings": [_clean(w, 400) for w in self.cfg.warnings[:20]],
                                          "file": self.cfg.source_path}
        try:
            snap["catalog_hash"] = self._catalog(snap)[2]
        except Exception:  # noqa: BLE001 - the state is worth more than the hint to refresh
            log.debug("could not work out the catalog hash", exc_info=True)
            snap["catalog_hash"] = None
        self._last_pc_snapshot = snap
        self._last_pc_snapshot_at = self._mono()
        return snap

    def _fresh_pc_snapshot(self) -> dict[str, Any]:
        """The PC payload, rebuilt when the cached one is older than the telemetry interval."""
        max_age = max(0.0, float(self.cfg.telemetry.interval_seconds))
        if self._last_pc_snapshot is None or self._mono() - self._last_pc_snapshot_at >= max_age:
            return self.pc_payload(self._last_sessions)
        return self._last_pc_snapshot

    def _catalog(self, snap: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]], str]:
        """(users, entries, hash) of the entity catalog that goes with the PC payload ``snap``."""
        readings = self.hwsensors.latest() if self.hwsensors is not None else []
        ents: list[Entity] = list(self.entities.pc_entities(snap)) + list(self.entities.hw_entities(readings))
        users: dict[str, dict[str, Any]] = {}
        for user in self._visible_users({s.user for s in self._last_sessions}):
            managed = self.timekeeper.is_managed(user)
            policy = self.user_rules_policy(user)
            users[user] = {"name": policy.label if policy else user, "managed": managed}
            ents += self.entities.user_entities(user, policy, managed, self.timekeeper.profile_names(user))
        entries = [entry for entry in (e.catalog_entry() for e in ents) if entry]
        return users, entries, catalog_hash(entries)

    def _visible_users(self, logged_in: set[str]) -> list[str]:
        """Users that are reported to Home Assistant (the same set in the catalog and in state).
        In workplace mode: the users whose activity is recorded, and nobody else."""
        if self.cfg.workplace_mode:
            return [u for u in sorted(self._users) if self.records(u)]
        return [u for u in sorted(self._users)
                if self.timekeeper.is_managed(u) or self.cfg.activity.track_unmanaged_users or u in logged_in]

    def _api_push(self, now: datetime, by_user: dict[str, list[SessionInfo]], mono: float) -> None:
        if self.api is None or self.api.client_count == 0:
            return
        if mono - self._last_api_push < self.cfg.api.push_interval_seconds:
            return
        self._last_api_push = mono
        users: dict[str, dict[str, Any]] = {}
        for user in self._visible_users(set(by_user)):   # one user whose payload fails costs the others nothing
            payload = self._step(f"payload {user}", self._payload, user, now, by_user.get(user, []))
            if payload is not None:
                users[user] = payload
        self.api.push({"type": "state", "pc": self._fresh_pc_snapshot(), "users": users})

    # ------------------------------------------------------------------
    # local API backend
    # ------------------------------------------------------------------
    def api_health(self) -> dict[str, Any]:
        return {"ok": True, "version": __version__, "device": self.cfg.device.id, "name": self.cfg.device.name,
                "uptime_seconds": round(time.time() - self._started_at),
                "ticks": self._stats["ticks"],
                "restart_needed": self._restart_needed, "degraded": self._degraded,
                "tick_failures": self._stats["tick_failures"],
                "last_good_tick": _iso(self._last_good_tick) if self._last_good_tick else None}

    def api_entities(self) -> dict[str, Any]:
        """The entity catalog for the native Home Assistant integration.

        Each entry says which platform to create, where in the ``pc`` / ``users[user]``
        payload its value lives and which entity key to ``set`` for commands."""
        with self._lock:
            users, entries, digest = self._catalog(self._fresh_pc_snapshot())
            # "hash" is also in the PC state (catalog_hash): when the two differ, fetch this again
            return {"device": self.entities.device_block(), "version": __version__,
                    "users": users, "entities": entries, "hash": digest,
                    "triggers": {"user": dict(USER_TRIGGERS), "pc": dict(PC_TRIGGERS)}}

    def api_screenshot(self, user: str) -> Optional[tuple[bytes, str]]:
        """The last screenshot taken of ``user`` as (bytes, format) or None."""
        view = self._users.get(user.lower())
        if view is None or view.screenshot_data is None:
            return None
        return view.screenshot_data, str((view.screenshot or {}).get("format") or self.cfg.screenshots.format)

    def api_status(self) -> dict[str, Any]:
        with self._lock:
            if self._last_pc_snapshot is not None and 0 <= self._mono() - self._last_pc_snapshot_at < 5:
                return dict(self._last_pc_snapshot)
            return self.pc_payload(self._last_sessions)

    def api_users(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            now = self.clock()
            by_user: dict[str, list[SessionInfo]] = {}
            for s in self._last_sessions:
                by_user.setdefault(s.user, []).append(s)
            return {u: self.user_payload(u, now, by_user.get(u, [])) for u in self._visible_users(set(by_user))}

    def api_user(self, user: str) -> Optional[dict[str, Any]]:
        user = user.lower()
        with self._lock:
            if user not in self._users and self.cfg.user_policy(user) is None:
                return None
            return self.api_users().get(user) or self.user_payload(user, self.clock(), [])

    def api_report(self, user: str, hours: Optional[float] = None) -> Optional[dict[str, Any]]:
        user = user.lower()
        with self._lock:
            if user not in self._users and self.cfg.user_policy(user) is None:
                return None
            return self.usage_report(user, hours)

    def api_events(self, n: int, user: Optional[str] = None, since: Optional[float] = None,
                   announced: bool = False) -> list[dict[str, Any]]:
        """Recent entries of the event log, newest first.  With ``announced`` the events that
        were pushed to Home Assistant instead (device triggers), in the shape they were pushed
        in - what a client that was disconnected for a moment asks for with ``since``."""
        if announced:
            user = user.lower() if user else None
            events = [dict(e, type="event") for e in list(self._recent_events)
                      if (since is None or e["ts"] > since) and (user is None or e.get("user") == user)]
            return events[::-1][:max(1, int(n))]
        # every row also says "event" (what the pushed events call their kind) next to "kind"
        return [dict(row, event=row["kind"]) for row in self.store.recent_events(n, user=user, since=since)]
