"""What the parts of the orchestrator share: its constants, the small helpers and the two
records it keeps per agent and per user.  (``pcmole/core.py`` passes all of it on under
its own name.)"""
from __future__ import annotations

import logging
import re
import sys
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, Optional

from . import __version__
from .config import Config
from .logonblock import SAVED_HOURS_SETTING
from .messages import Messages
from .models import Activity, AgentReport
from .util import domain_from_url

log = logging.getLogger("pcmole.core")   # one logger for the orchestrator, whatever file a part is in

PRESENCE_ORDER = {"active": 0, "passive": 1, "idle": 2, "away": 3, "none": 4}
CONFIG_POLL_SECONDS = 10.0
MIN_TICK_PAUSE = 0.2                  # between the end of a tick and the start of the next, whatever woke the loop
NEVER = float("-inf")                 # "has not happened yet" for the monotonic timers below
MAX_QUEUED_COMMANDS = 1000            # commands and agent replies waiting for the main loop
AGENT_MESSAGE_BURST = 20              # non-report messages one agent may send ...
AGENT_MESSAGE_WINDOW = 10.0           # ... within this many seconds; the rest is dropped
MAX_NAMES_PER_DAY = 300               # distinct programs / websites recorded per user and day; more go to "other"
OTHER_NAME = "other"
MAX_STORED_NAME = 100
NOTIFY_ACK_SECONDS = 6.0              # an agent that does not acknowledge a warning this long: the service shows it
LOCK_CONFIRM_SECONDS = 10.0          # the agent gets this long to lock before a repeated request disconnects instead
LOCK_RETRY_SECONDS = 30.0            # a seat that could not be locked is not tried again sooner
UNKNOWN_SITE_CONFIRM_SECONDS = 5.0    # a web app's site unknown this long (same window) before focus mode acts on it
CLOSE_ESCALATE_SECONDS = 30.0        # a window that is still there this long after being closed gets the next, harder step
ADMIN_CHECK_SECONDS = 600.0          # how often the monitored accounts are checked for being administrators
CLOSE_REPEAT_SECONDS = 2.5           # a close is not asked again sooner (at least one agent poll more): the agent's
                                     # answer wakes the loop at once, before its next report can say the window went
AGENT_EXIT_WINDOW = 600.0             # an agent that exits more than AGENT_EXIT_LIMIT times within this is being killed
AGENT_EXIT_LIMIT = 2
SESSION_ENDING_HOLD_SECONDS = 300.0   # after an agent said its session is ending (sign-out, shutdown): no new agent is
                                      # started there, nor its end taken for tampering, for this long at most
TAMPER_REPEAT_SECONDS = 600.0         # the same reason is announced again at most this often
CLOCK_JUMP_SECONDS = 60.0             # wall clock and monotonic clock disagree by more than this: the clock was set
CLOCK_CHECK_MAX_GAP = 120.0           # ... between two ticks at most this far apart (so sleep is not flagged)
COMPONENT_RETRY_SECONDS = 60.0        # a part that could not start (agent port, API) is tried again this often
DEGRADED_AFTER_FAILURES = 3           # ticks in a row with a failed step before the service reports "degraded"
MAX_FOCUS_MINUTES = 1440
MAX_RECENT_CLOSES = 5                 # the closing decisions kept per user ("why was that closed?")
SETTING_TIME_REQUEST = "time_request"             # the request a child made that nobody answered yet
SETTING_TIME_REQUEST_LAST = "time_request_last"   # when the child last asked (for the cooldown)
SETTING_TIME_REQUEST_COUNT = "time_request_count"  # ...:<day>: how often today
SETTING_WEEKLY_SUMMARY = "weekly_summary"         # the summary of the last complete week
SETTING_TAMPER = "tamper"            # last tampering sign per user: {"reason": ..., "ts": ...}
SETTING_UTC_OFFSET = "utc_offset"     # the PC's time zone as last seen: {"offset": seconds, "zone": name}
SETTING_PINNED_ZONE = "time_zone_pinned"   # the IANA zone the clock keeps to without time_limits.time_zone
SETTING_SAVED_HOURS = SAVED_HOURS_SETTING   # logon hours an account had before we blocked it (hex)
SETTING_MODE = "mode"                 # the mode the service last ran in: parental | workplace
SETTING_WORKPLACE = "workplace"       # what counts as work and the work hours as set from Home Assistant (over config.yaml)
SETTING_USERSIM_RELAY = "usersim_relay"   # the relay to the user simulator is on until: {"until": ts, "since": ts}
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]+")


def _clean(value: Any, limit: int = 120) -> str:
    """Text from an agent as it may go into the log or the event list: one line, cut short."""
    return _CONTROL_RE.sub(" ", str(value))[:limit]


MAX_PUBLISHED_URL = 300               # what Home Assistant gets of the address in front ...
MAX_PUBLISHED_TITLE = 160             # ... and of the window title


def _public_url(url: Any) -> Optional[str]:
    """The address of the page in front as it is published to Home Assistant (and kept in
    its history): scheme, host and path - no query string or fragment (search terms,
    session ids, tokens), no user name or password - and cut short.  Rules and site
    categories still see the full address; this is only what leaves the PC."""
    if not url:
        return None
    text = str(url)
    try:
        from urllib.parse import urlsplit

        parts = urlsplit(text)
        host = parts.hostname
        if parts.scheme and host:
            port = f":{parts.port}" if parts.port else ""
            text = f"{parts.scheme}://{host}{port}{parts.path}"
        else:
            text = re.split(r"[?#]", text, maxsplit=1)[0]
    except ValueError:   # a malformed port, an odd IPv6 literal: keep only what is before any query
        text = re.split(r"[?#]", text, maxsplit=1)[0]
    return _clean(text, MAX_PUBLISHED_URL) or None


def _iso(ts: Any, tz=None) -> Optional[str]:
    """A timestamp as ISO text, or None when it is no usable moment (a stored value may be anything)."""
    try:
        return datetime.fromtimestamp(float(ts), tz).isoformat(timespec="seconds")
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def system_time_zone() -> tuple[Optional[float], str]:
    """The PC's current UTC offset in seconds and the name of its time zone.

    Asked from Windows on every call: the C runtime (and with it ``time`` /
    ``datetime``) keeps the zone the process started with."""
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            class SYSTEMTIME(ctypes.Structure):
                _fields_ = [(n, wintypes.WORD) for n in ("y", "m", "dow", "d", "h", "mi", "s", "ms")]

            class DYNAMIC_TIME_ZONE_INFORMATION(ctypes.Structure):  # noqa: N801 - Windows name
                _fields_ = [("Bias", wintypes.LONG), ("StandardName", wintypes.WCHAR * 32), ("StandardDate", SYSTEMTIME),
                            ("StandardBias", wintypes.LONG), ("DaylightName", wintypes.WCHAR * 32),
                            ("DaylightDate", SYSTEMTIME), ("DaylightBias", wintypes.LONG),
                            ("TimeZoneKeyName", wintypes.WCHAR * 128), ("DynamicDaylightTimeDisabled", wintypes.BOOLEAN)]

            info = DYNAMIC_TIME_ZONE_INFORMATION()
            kind = ctypes.windll.kernel32.GetDynamicTimeZoneInformation(ctypes.byref(info))  # type: ignore[attr-defined]
            if kind != 0xFFFFFFFF:
                bias = info.Bias + (info.DaylightBias if kind == 2 else info.StandardBias if kind == 1 else 0)
                return -bias * 60.0, info.TimeZoneKeyName or info.StandardName
        except Exception:  # noqa: BLE001 - fall back to what Python knows
            log.debug("could not ask Windows for the time zone", exc_info=True)
    offset = datetime.now().astimezone().utcoffset()
    return (offset.total_seconds() if offset is not None else None), "/".join(time.tzname)
SETTING_BLOCKED_ITEMS = "blocked_items"   # apps / websites blocked from Home Assistant (per user)
MAX_BLOCKED_ITEMS = 200
SETTING_CUSTOM_RULES = "custom_rules"     # rules made or changed from Home Assistant (per user): slug -> definition
MAX_CUSTOM_RULES = 50
# what a rule definition may contain (the keys of a rule in config.yaml)
RULE_FIELDS = ("apps", "sites", "categories", "daily_limit_minutes", "weekly_limit_minutes", "allowed_hours",
               "blocked", "warn_at_minutes", "action", "message", "icon")
PRESENCE_KINDS = ("active", "passive", "idle", "away", "locked")
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
# Workplace mode limits nobody: the commands of parental control are refused there.
PARENTAL_ACTIONS = frozenset({
    "add_minutes", "earn", "reward", "set_limit", "set_bonus", "clear_overrides", "block", "unblock", "focus",
    "focus_off", "extend_bedtime", "bedtime_extension", "rule_enabled", "rule_limit", "rule_set", "set_rule",
    "rule_remove", "remove_rule", "block_item", "unblock_item", "time_request_answer", "set_profile", "screenshot",
    "limits", "limit_enabled", "breaks", "parent_present", "pin", "pin_lock", "clear_tamper", "set_sign_in_hours"})
PARENTAL_PC_ENTITIES = frozenset({"time_limits_enabled", "parent_pin", "parent_present"})
WORKPLACE_USER_COMMANDS = frozenset({"volume", "muted", "display", "logoff", "lock", "message"})
# the PC's entities that change what counts as work and the work hours -> the set_workplace field
WORKPLACE_ENTITY_COMMANDS = {"workplace_add_work": "add", "workplace_remove_work": "remove",
                             "workplace_hours": "work_hours", "workplace_reset": "reset"}


def _workplace_refusal(what: str) -> dict[str, Any]:
    return {"ok": False, "error": f"{what} is parental control; this PC is in workplace mode"}


@dataclass
class _AgentSlot:
    handle: Any = None
    token: Optional[str] = None
    next_launch: float = NEVER        # monotonic
    backoff: float = 15.0
    connected: bool = False
    user: str = ""
    launched_at: float = NEVER        # monotonic; with last_report what the watchdog measures silence from
    last_report: float = NEVER
    exits: list = field(default_factory=list)   # monotonic times the agent exited without being asked to
    expected_exit: bool = False       # we told it to exit (new settings): the next exit is not suspicious
    was_active: bool = False          # the seat was active at the last look
    ending_since: float = NEVER       # monotonic; when the agent said Windows is ending its session (sign-out)
    ending_logon: Optional[float] = None   # the logon time of the session that was ending (a new one has another)


@dataclass
class _UserView:
    user: str
    activity: Activity = field(default_factory=Activity)
    last_activity_tick: Optional[float] = None
    # transition tracking for events
    logged_in: Optional[bool] = None
    presence: Optional[str] = None
    focus_active: Optional[bool] = None
    time_up_sent: Optional[tuple] = None     # (action, reason) already announced for this out-of-time spell
    # per seat, the window we are trying to close there: {"key", "step", "since", "failed", ...}
    closings: dict[int, dict[str, Any]] = field(default_factory=dict)
    tamper: Optional[dict[str, Any]] = None  # {"reason", "ts", "detail"}: last sign of tampering, until cleared
    tamper_announced: dict = field(default_factory=dict)   # reason -> monotonic time of the last event
    screenshot: Optional[dict[str, Any]] = None
    screenshot_data: Optional[bytes] = None     # last image, served by GET /api/users/<user>/screenshot
    last_refusal: Optional[dict[str, Any]] = None
    best_session: Optional[int] = None
    # what was closed lately and why: {"at", "what", "reason", "rule", "tab"} - the answer to
    # "why was that closed?" in the tray, on the "My time" page and in Home Assistant
    closed: deque = field(default_factory=lambda: deque(maxlen=MAX_RECENT_CLOSES))
    agent_required_at: Optional[float] = None   # monotonic: when a seat was last locked for want of an agent

    @property
    def closing(self) -> Optional[dict[str, Any]]:
        """The window being closed at the user's main seat (or at any, when not there)."""
        if not self.closings:
            return None
        return self.closings.get(self.best_session) or next(iter(self.closings.values()))


# ----------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------

_BLOCK_APP_RE = re.compile(r"^[a-z0-9][a-z0-9 ._+()-]{0,79}\.exe$")


def normalize_block_item(raw: Any) -> Optional[str]:
    """What the user typed -> ``name.exe`` (a program) or ``example.com`` (a website); None if neither.

    ``Roblox`` and ``roblox.exe`` are a program; ``youtube.com``, ``www.youtube.com`` and
    ``https://youtube.com/watch?v=...`` are the website ``youtube.com``."""
    text = str(raw or "").strip().lower()
    if not text or len(text) > 200:
        return None
    if text.endswith(".exe") or ("." not in text and "/" not in text and ":" not in text):
        name = text.replace("\\", "/").rsplit("/", 1)[-1]
        name = name if name.endswith(".exe") else name + ".exe"
        return name if _BLOCK_APP_RE.match(name) else None
    host = domain_from_url(text.lstrip("*."), "host")
    if not host or "." not in host:
        return None
    return host[4:] if host.startswith("www.") else host


def _is_app_item(item: str) -> bool:
    return item.endswith(".exe")


# The levels a notification has on the PC (the icon, and whether it is shown in a message box when
# Windows keeps toasts off the screen), and what a caller may call them.  Home Assistant's
# ``pcmole.notify`` offers "error" for its most urgent one, which is "critical" here: as an unknown
# word it was shown - and, when it could not be shown, dropped - like a mere "info".
_NOTIFY_LEVELS = {"info": "info", "warning": "warning", "critical": "critical", "error": "critical"}


def notify_level(level: Any) -> str:
    """``level`` of a ``notify`` command as one of info / warning / critical (anything else: info)."""
    return _NOTIFY_LEVELS.get(str(level or "").strip().lower(), "info")


def _int_or_none(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _front(report: AgentReport) -> tuple:
    """What a report says is in front, as far as rules and focus mode care: the program and the
    website - not the window title, which a page or a player keeps changing."""
    fg = report.foreground
    return ((fg.pid, (fg.name or "").lower()) if fg is not None else None, report.locked, report.domain,
            report.site_unknown, report.app_id)


def _redact(data: dict[str, Any]) -> dict[str, Any]:
    """A command as it may be written to the log: no token, no PIN."""
    out = {k: v for k, v in data.items() if k not in ("token", "pin")}
    if str(out.get("action", "")).lower() == "pin" or str(out.get("entity", "")) == "parent_pin":
        out.pop("value", None)
    return out


def _hhmm(minute: Optional[int]) -> Optional[str]:
    if minute is None:
        return None
    minute = int(minute) % 1440
    return f"{minute // 60:02d}:{minute % 60:02d}"


def _restart_sections(old: Config, new: Config) -> list[str]:
    """Which changed settings need a service restart to take effect."""
    changed: list[str] = []
    for section in ("storage", "logging"):
        if asdict(getattr(old, section)) != asdict(getattr(new, section)):
            changed.append(section)
    for section in ("hardware_sensors",):
        if asdict(getattr(old, section)) != asdict(getattr(new, section)):
            changed.append(section)
    # the API's tokens and allow_config_edit are applied to the running server (_apply_api_config)
    for path in ("agent.ipc_host", "agent.ipc_port", "agent.enabled", "agent.python_path", "api.host", "api.port",
                 "api.enabled", "api.advertise", "api.tls_cert", "api.tls_key", "time_limits.block_method", "device.id",
                 "device.name", "windows_update.enabled",
                 "telemetry.usb_devices", "telemetry.printers", "telemetry.gpu", "updates.enabled"):
        sec, key = path.split(".")
        if getattr(getattr(old, sec), key, None) != getattr(getattr(new, sec), key, None):
            changed.append(path)
    if old.fleet.enabled != new.fleet.enabled:
        changed.append("fleet.enabled")
    return changed


# ----------------------------------------------------------------------
# factory
# ----------------------------------------------------------------------

def agent_settings(cfg: Config) -> dict[str, Any]:
    a = cfg.activity
    return {
        "poll_seconds": cfg.agent.poll_seconds,
        "heartbeat_seconds": cfg.agent.heartbeat_seconds,
        "audio_poll_seconds": cfg.agent.audio_poll_seconds,
        "media_poll_seconds": cfg.agent.media_poll_seconds,
        "tray_icon": cfg.agent.tray_icon,
        "browsers": a.browsers,
        "url_method": a.url_method,
        "group_sites_by": a.group_sites_by,
        "audio": a.audio_keeps_active,
        "controller_input": a.controller_input,
        "now_playing": a.now_playing,
        "media_apps": a.media_apps,
        "volume_control": cfg.agent.volume_control,
        "log_level": cfg.agent.log_level,
        "device_name": cfg.device.name,
        "version": __version__,
        # the agent restarts its own sampling loop when it hangs this long (0: never)
        "poll_watchdog_seconds": getattr(cfg.agent, "poll_watchdog_seconds", 60),
        # workplace mode: the agent keeps no window title, page address or media title in its
        # reports, always shows its tray icon and shows the notice once a day
        "mode": cfg.mode,
        "workplace_notice": cfg.workplace.notice if cfg.workplace_mode else "",
        # the texts of the tray's menu in the language in force
        "labels": Messages(cfg.language, cfg.messages).group("menu_"),
    }
