"""A user's day as a list of spans: when the PC is open to them and why not otherwise.

Worked out with the same pieces the time keeper enforces with (the allowed hours
of the policy in force with the sign-in hours, the bedtime windows with their extensions, the focus
schedule), so the picture a dashboard draws and what really happens cannot part
ways - and "why can he not log in at 6:50?" has its answer on the screen.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Optional

from .timekeeper import TimeKeeper, bedtime_windows, wall_seconds_ahead

DAY_MINUTES = 1440


def _hhmm(minute: float) -> str:
    minute = int(round(minute))
    return "24:00" if minute >= DAY_MINUTES else f"{minute // 60:02d}:{minute % 60:02d}"


def _inside(minute: float, windows: list) -> bool:
    return any(start <= minute < end for start, end in windows)


def day_spans(allowed: list, bedtime: Optional[list]) -> list[dict[str, Any]]:
    """The day cut at every boundary of ``allowed`` (the allowed hours; empty: no restriction)
    and ``bedtime`` (the windows the bedtime schedule leaves open; None: no bedtime).  Each
    span is ``open``, closed by ``bedtime`` or closed by the allowed ``hours`` - bedtime
    first, as in the verdict of the time keeper.  Neighbours of one kind are one span."""
    edges = {0, DAY_MINUTES}
    for start, end in list(allowed) + list(bedtime or []):
        edges.update((max(0, min(DAY_MINUTES, start)), max(0, min(DAY_MINUTES, end))))
    points = sorted(edges)
    spans: list[dict[str, Any]] = []
    for start, end in zip(points, points[1:]):
        middle = (start + end) / 2
        if bedtime is not None and not _inside(middle, bedtime):
            kind = "bedtime"
        elif allowed and not _inside(middle, allowed):
            kind = "hours"
        else:
            kind = "open"
        if spans and spans[-1]["kind"] == kind:
            spans[-1]["to_minute"] = end
        else:
            spans.append({"from_minute": start, "to_minute": end, "kind": kind})
    for span in spans:
        span["from"], span["to"] = _hhmm(span["from_minute"]), _hhmm(span["to_minute"])
        span["allowed"] = span["kind"] == "open"
    return spans


def day_schedule(tk: TimeKeeper, user: str, now: datetime) -> Optional[dict[str, Any]]:
    """Today for ``user``; None for somebody who is not limited (nothing closes their day)."""
    policy = tk.policy_for(user, create=False)
    if policy is None or policy.unlimited:
        return None
    key = user.lower()
    day = now.date()
    weekday = day.weekday()
    st = tk.status(key, now)
    allowed = tk.allowed_windows(key, weekday, policy)   # (the sign-in hours count as allowed hours)
    bedtime = None
    if policy.has_bedtime:
        ext = tk._bedtime_ext(key, policy, day)[2]                           # noqa: SLF001 - as status() does
        ext_before = tk._bedtime_ext(key, policy, day - timedelta(days=1))[2]   # noqa: SLF001
        bedtime = bedtime_windows(policy, day, ext, ext_before)
    minute = now.hour * 60 + now.minute + now.second / 60
    focus = [{"from": _hhmm(start), "to": _hhmm(end), "from_minute": start, "to_minute": min(end, DAY_MINUTES),
              "source": "schedule"} for start, end in policy.focus.schedule.get(weekday, []) if end > start]
    if st.focus_active and st.focus_source == "manual" and st.focus_until:
        until = datetime.fromtimestamp(st.focus_until, now.tzinfo)
        end = DAY_MINUTES if until.date() > day else until.hour * 60 + until.minute
        focus.append({"from": _hhmm(minute), "to": _hhmm(end), "from_minute": int(minute), "to_minute": end,
                      "source": "manual"})
    # when the time left runs out if the PC is used from now on without a break
    ends_at = None
    left = st.effective_remaining_seconds
    if left is not None and not st.out_of_time and left > 0:
        ends = now + timedelta(seconds=left)
        ends_at = ends.isoformat(timespec="minutes") if ends.date() == day else None
    paused_until = tk.blocked_until(key)
    next_open = None
    if st.out_of_time and st.limiting_factor in ("bedtime", "hours"):
        spans = day_spans(allowed, bedtime)
        later = [s for s in spans if s["allowed"] and s["from_minute"] > minute]
        if later:
            ahead = wall_seconds_ahead(now, later[0]["from_minute"] - minute) or 0.0
            next_open = (now + timedelta(seconds=ahead)).isoformat(timespec="minutes")
    return {
        "user": key, "date": day.isoformat(), "now": now.isoformat(timespec="minutes"),
        "profile": tk.active_profile(key) or "normal",
        "spans": day_spans(allowed, bedtime),
        "focus": focus,
        "limit_minutes": st.limit_minutes,
        "used_minutes": round(st.used_seconds / 60, 1),
        "remaining_minutes": st.remaining_minutes,
        "weekly_limit_minutes": st.weekly_limit_minutes,
        "weekly_remaining_minutes": st.weekly_remaining_minutes,
        "bonus_minutes": round(st.bonus_seconds / 60),
        "bedtime": _hhmm(st.bedtime_minute % DAY_MINUTES) if st.has_bedtime and st.bedtime_minute is not None else None,
        "wake": _hhmm(st.wake_minute) if st.has_bedtime and st.wake_minute is not None else None,
        "bedtime_extension_minutes": st.bedtime_extension_minutes + st.bedtime_auto_extension_minutes,
        "allowed_now": not st.out_of_time,
        "limiting_factor": st.limiting_factor,
        "enforcing": st.enforcing,
        "time_ends_at": ends_at,          # None: no limit counts down, or it would last past midnight
        "next_open_at": next_open,        # closed by the hours or bedtime: when the day opens again (today)
        "paused": st.manually_blocked,
        "paused_until": datetime.fromtimestamp(paused_until, now.tzinfo).isoformat(timespec="minutes")
                        if paused_until is not None else None,
    }
