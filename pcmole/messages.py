"""The texts the person at the PC sees - warnings, notifications, the tray, the "My time" page.

They used to be written where they were used, in four places and in English.  Here
they are templates with names: ``language:`` in config.yaml picks a built-in
translation (``pcmole/messages_lang.py``), and ``messages:`` replaces single
texts with a family's own wording::

    language: de
    messages:
      time_over: "Schluss für heute!"
      warn_daily: "Noch {n} Minuten, dann ist Schluss."

A template may use the placeholders of the English text it replaces (``{n}``,
``{rule}`` ...), not others.  A text whose number is 1 may have a second form
under ``<name>_one`` ("1 minute left"); a language without one uses the plain
form for every number.

What Home Assistant shows a parent (entity names, the errors of commands) is not
in here: that is the integration's own translation.
"""
from __future__ import annotations

import difflib
import string
from typing import Any, Optional

# name -> the English text.  The names are part of the configuration format (``messages:``).
EN: dict[str, str] = {
    # -- lengths of time --------------------------------------------------------------------------
    "duration_minutes": "{minutes} min",
    "duration_hours": "{hours} h {minutes:02d} min",
    "unlimited": "unlimited",
    # -- the time limit: warnings ("5 minutes left") --------------------------------------------------
    "warn_title": "{n} minutes left",
    "warn_title_one": "1 minute left",
    "warn_daily": "Your computer time ends in about {n} minutes. Please save your work.",
    "warn_daily_one": "Your computer time ends in about 1 minute. Please save your work.",
    "warn_weekly": "Your computer time for this week ends in about {n} minutes. Please save your work.",
    "warn_weekly_one": "Your computer time for this week ends in about 1 minute. Please save your work.",
    "warn_bedtime": "Bedtime is in about {n} minutes. Please save your work.",
    "warn_bedtime_one": "Bedtime is in about 1 minute. Please save your work.",
    "warn_hours": "Your allowed hours end in about {n} minutes. Please save your work.",
    "warn_hours_one": "Your allowed hours end in about 1 minute. Please save your work.",
    # -- the time limit: time is up ---------------------------------------------------------------------
    "title_time_up": "Time is up",
    "title_weekly": "Weekly time is up",
    "title_bedtime": "Bedtime",
    "title_hours": "Outside allowed hours",
    "title_manual": "Access paused",
    "grace_why_daily": "You have used your computer time for today ({used}).",
    "grace_why_weekly": "You have used your computer time for this week ({used}).",
    "grace_why_bedtime": "It is bedtime.",
    "grace_why_hours": "You are outside your allowed computer hours.",
    "grace_why_manual": "Your computer access has been paused.",
    "grace_why_error": "Your remaining computer time cannot be worked out right now.",
    "grace_logoff": "{why} You will be logged off in {seconds} seconds. Save your work now.",
    "grace_lock": "{why} You will be locked in {seconds} seconds. Save your work now.",
    "grace_shutdown": "{why} You will be shut down in {seconds} seconds. Save your work now.",
    "time_over": "Your computer time is over.",
    "title_computer_time": "Computer time",
    "seat_not_locked": "This seat could not be locked, so you are being logged off.",
    "agent_required_lock": "PC Mole's helper program is not running on this seat, so it is being locked. "
                           "It starts again by itself.",
    "agent_required_logoff": "PC Mole's helper program is not running on this seat, so it is being logged off. "
                             "It starts again by itself.",
    # -- rules for programs and websites ----------------------------------------------------------------
    "rule_title": "{rule}: not allowed now",
    "rule_not_allowed": "{what} is not allowed.",
    "rule_not_now": "{what} is not allowed at this time of day.",
    "rule_week_used": "Your time for {rule} this week ({minutes} min) is used up.",
    "rule_day_used": "Your daily time for {rule} ({minutes} min) is used up.",
    "being_closed": "It is being closed.",
    "rule_warn_title": "{rule}: {n} min left",
    "rule_warn_hours": "{rule} is only allowed for about {n} more minutes (the end of its allowed hours).",
    "rule_warn_hours_one": "{rule} is only allowed for about 1 more minute (the end of its allowed hours).",
    "rule_warn_week": "You have about {n} minutes of {rule} left this week.",
    "rule_warn_week_one": "You have about 1 minute of {rule} left this week.",
    "rule_warn_day": "You have about {n} minutes of {rule} left today.",
    "rule_warn_day_one": "You have about 1 minute of {rule} left today.",
    "blocked_item": "{item} is blocked.",
    # -- focus mode ---------------------------------------------------------------------------------------
    "focus_title": "Focus mode",
    "focus_on": "Focus mode is on.",
    "focus_message": "Focus mode is on - this app is not allowed right now.",
    "focus_message_page": "Focus mode is on - this page is not allowed right now.",
    # -- breaks ---------------------------------------------------------------------------------------------
    "break_title": "Time for a short break",
    "break_message": "Look at something 20 feet (6 m) away for 20 seconds.",
    # -- asking for more time ---------------------------------------------------------------------------------
    "more_title": "More time",
    "more_no_help": "More minutes would not help: {why}.",
    "more_unavailable": "Asking for more time is not available.",
    "more_already": "You have already asked. Please wait for the answer.",
    "more_cooldown": "You asked a moment ago. You can ask again in {n} minutes.",
    "more_cooldown_one": "You asked a moment ago. You can ask again in 1 minute.",
    "more_max": "You cannot ask for more time again today.",
    "more_asked": "You asked for {minutes} more minutes. Waiting for an answer.",
    "more_granted": "You got {minutes} more minutes.",
    "more_denied": "Your request for more time was not granted.",
    "more_expired": "Nobody answered your request for more time.",
    "why_hours": "it is outside the allowed hours",
    "why_bedtime": "it is bedtime",
    "why_manual": "access is paused",
    "bonus_title": "Bonus time",
    "reward_claimed": "{reward}: +{minutes} minutes!",
    # -- codes for more time -------------------------------------------------------------------------------------
    "code_not_set_up": "Codes are not set up on this PC.",
    "code_too_many": "Too many wrong codes. Try again in {n} minutes.",
    "code_too_many_one": "Too many wrong codes. Try again in 1 minute.",
    "code_six_digits": "A code has six digits.",
    "code_wrong": "That code is not right (or no longer valid).",
    "code_used": "That code was used already. Ask for a new one.",
    # -- messages from a parent, power ------------------------------------------------------------------------------
    "message_title": "Message",
    "power_title": "Home Assistant",
    "power_shutdown": "This computer will shut down in {seconds} seconds.",
    "power_reboot": "This computer will restart in {seconds} seconds.",
    # -- the tray: the status line -------------------------------------------------------------------------------------
    "tray_no_limit": "No time limit",
    "tray_no_limit_today": "No time limit today",
    "tray_left_today": "{time} left today",
    "tray_left_week": "{time} left this week",
    "tray_paused": "Computer access paused",
    "tray_paused_until": "Computer access paused until {time}",
    "tray_bedtime": "Bedtime",
    "tray_hours": "Outside allowed hours",
    "tray_week_used": "This week's time is used up",
    "tray_day_used": "Today's time is used up",
    "tray_none_left": "No time left",
    "tray_focus": "Focus mode ({time} left)",
    # -- the tray: its menu (sent to the agent) ---------------------------------------------------------------------------
    "menu_status": "Time remaining",
    "menu_time_request": "Ask for more time",
    "menu_my_time": "My time...",
    "menu_my_activity": "My activity...",
    "menu_about": "What is recorded",
    "menu_closed": "Why was it closed?",
    "menu_quit": "Exit",
    "menu_minutes": "{n} minutes",
    "menu_minutes_one": "1 minute",
    "menu_hours": "{n} hours",
    "menu_hours_one": "1 hour",
    # -- the page for the person at the PC ---------------------------------------------------------------------------------
    "page_not_available": "The \"My time\" page is not available on this PC.",
    "page_no_limit_account": "There is no time limit for your account on this PC.",
    "page_later": "The page cannot be opened right now; try again in a minute.",
    "page_title": "My time",
    "page_on": "on",
    "page_refresh": "Refresh",
    "page_today": "Today",
    "page_more": "More time",
    "page_closed": "Closed lately",
    "page_rules": "Programs and websites with a limit",
    "page_week": "Last 7 days",
    "page_left_today": "Left today",
    "page_used_today": "Used today",
    "page_left_week": "Left this week",
    "page_bedtime": "Bedtime",
    "page_limit": "Limit today",
    "page_no_limit": "no limit",
    "page_minutes": "{m} min",
    "page_hours_minutes": "{h} h {m} min",
    "page_day_open": "open",
    "page_day_hours": "outside your hours",
    "page_day_bedtime": "bedtime",
    "page_ends_at": "If you stay on, your time is up at {time}.",
    "page_opens_at": "The PC opens for you again at {time}.",
    "page_paused_until": "Paused until {time}.",
    "page_bonus": "Includes {m} extra minutes.",
    "page_ask": "Ask for {m} minutes",
    "page_asked": "You asked for {m} minutes. Waiting for an answer.",
    "page_ask_unavailable": "Asking for more time is not available right now.",
    "page_code_hint": "Got a code from a parent? Type its six digits here.",
    "page_use_code": "Use code",
    "page_nothing_closed": "Nothing was closed.",
    "page_no_rules": "No program or website has a limit of its own.",
    "page_c_rule": "Rule",
    "page_c_what": "Applies to",
    "page_c_state": "Now",
    "page_c_used": "Used today",
    "page_c_left": "Left",
    "page_state_ok": "allowed",
    "page_state_used_up": "used up",
    "page_state_blocked": "not allowed",
    "page_state_outside_hours": "not at this time",
    "page_only_hours": "only {hours}",
    "page_per_week": "{m} left this week",
    "page_foot": "This page shows what PC Mole counts for you on this PC. It refreshes every minute; the link works for "
                 "{hours} hours - open \"My time\" from the PC Mole icon for a new one.",
    "page_open_from_icon": "Open \"My time\" from the PC Mole icon in the notification area.",
    "page_expired": "This link has expired. Open \"My time\" from the PC Mole icon again.",
    "page_unreachable": "The PC Mole service cannot be reached right now ({error}).",
    "page_failed": "That did not work ({error}).",
}

LANGUAGE_NAMES = {"en": "English", "hu": "Magyar", "de": "Deutsch", "fr": "Français", "es": "Español"}


def _languages() -> dict[str, dict[str, str]]:
    from .messages_lang import LANGUAGES

    return LANGUAGES


def languages() -> list[str]:
    """The codes ``language:`` takes."""
    return ["en", *sorted(_languages())]


def placeholders(template: str) -> set[str]:
    """The names a template fills in (``{n}`` -> n).  ``ValueError`` for one that cannot be read."""
    names = set()
    for _text, name, _spec, _conversion in string.Formatter().parse(template):
        if name is None:
            continue
        if not name or not name.isidentifier():
            raise ValueError(f"{{{name}}} is not a placeholder")   # {0}, {}, {a.b}, {a[0]}
        names.add(name)
    return names


def check_overrides(overrides: Any) -> tuple[dict[str, str], list[str]]:
    """``messages:`` of config.yaml checked: the texts that can be used, and what is wrong with
    the others (each a sentence for the log).  A text that is left out leaves the built-in one."""
    usable: dict[str, str] = {}
    problems: list[str] = []
    if overrides is None:
        return usable, problems
    if not isinstance(overrides, dict):
        return usable, ["messages must be a mapping of a text's name to the text"]
    names = sorted(EN)
    for key, text in overrides.items():
        name = str(key)
        if name not in EN:
            close = difflib.get_close_matches(name, names, n=1, cutoff=0.6)
            problems.append(f"messages: {name!r} is not the name of a text"
                            + (f" - did you mean {close[0]!r}?" if close else ""))
            continue
        if isinstance(text, (dict, list, bool)) or text is None:
            problems.append(f"messages.{name} must be text")
            continue
        text = str(text)
        base = EN[name[:-4]] if name.endswith("_one") and name[:-4] in EN else EN[name]
        try:
            extra = placeholders(text) - placeholders(base) - placeholders(EN[name])
        except ValueError as exc:
            problems.append(f"messages.{name}: {exc} (write {{{{ and }}}} for braces that are meant as such)")
            continue
        if extra:
            known = ", ".join("{" + p + "}" for p in sorted(placeholders(base))) or "none"
            problems.append(f"messages.{name}: {{{sorted(extra)[0]}}} is not known for this text (it has: {known})")
            continue
        usable[name] = text
    return usable, problems


class Messages:
    """The texts in force: ``messages:`` over the chosen language over English."""

    def __init__(self, language: str = "en", overrides: Optional[dict[str, str]] = None):
        self.language = language if language in _languages() or language == "en" else "en"
        self._layers: list[dict[str, str]] = [dict(overrides or {})]
        if self.language != "en":
            self._layers.append(_languages()[self.language])
        self._layers.append(EN)

    def template(self, key: str, one: bool = False) -> str:
        """The text of ``key`` as it stands (not filled in).  ``one``: its form for the number 1,
        where the layer that has the text has one."""
        for layer in self._layers:
            if one and key + "_one" in layer:
                return layer[key + "_one"]
            if key in layer:
                return layer[key]
        raise KeyError(key)

    def __call__(self, key: str, **fields: Any) -> str:
        one = fields.get("n") == 1
        try:
            return self.template(key, one).format(**fields)
        except (KeyError, IndexError, ValueError, AttributeError, TypeError):
            # a text of the family's own with a placeholder that cannot be filled: the built-in one
            return (EN[key + "_one"] if one and key + "_one" in EN else EN[key]).format(**fields)

    def duration(self, seconds: Optional[float]) -> str:
        """"1 h 05 min" (what ``util.human_minutes`` writes in English)."""
        if seconds is None:
            return self("unlimited")
        minutes = int(max(0.0, float(seconds)) // 60)
        hours, minutes = divmod(minutes, 60)
        return self("duration_hours", hours=hours, minutes=minutes) if hours else self("duration_minutes", minutes=minutes)

    def group(self, prefix: str) -> dict[str, str]:
        """Every text whose name starts with ``prefix``, by the rest of its name (not filled in):
        the tray menu's labels (``menu_``) and those of the "My time" page (``page_``)."""
        out: dict[str, str] = {}
        for key in EN:
            if key.startswith(prefix):
                out[key[len(prefix):]] = self.template(key[:-4], one=True) if key.endswith("_one") else self.template(key)
        return out

    def signature(self) -> tuple:
        return (self.language, tuple(sorted(self._layers[0].items())))
