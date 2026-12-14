#!/usr/bin/env python3
"""PC Mole user simulator - a stand-in for the person at a Windows PC.

It runs in the desktop session of the account under test (a child's account in
parental mode, an employee's in workplace mode) and, when told to over HTTP,
does what that person would do: use programs and websites, stop touching the
keyboard, play sound, lock the screen, try to get around PC Mole.  It also
watches what the person would experience - a program or tab closed, a
notification or message box, the screen locked, the session ending, the display
switched off - and keeps it as a timeline.  Built-in scenarios compare that
timeline with what PC Mole's own API reports.

Standard library only: it runs as a script (``python usersim.py``) or as the
portable ``pcmole-usersim.exe`` built by ``tools/usersim/build.py``.

    pcmole-usersim.exe                      serve on port 47400 (the token is shown)
    pcmole-usersim.exe firewall add         let other PCs reach it (asks for an administrator)
    pcmole-usersim.exe call <verb> ...      talk to a running simulator
    pcmole-usersim.exe selftest             check this PC without serving

See tools/usersim/README.md.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import ipaddress
import json
import math
import os
import secrets
import shutil
import socket
import ssl
import sqlite3
import struct
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import zlib
from array import array
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Optional

VERSION = "1.2.3"
APP_NAME = "pcmole-usersim"
DEFAULT_PORT = 47400
PORT_TRIES = 10
PCMOLE_URLS = ("https://127.0.0.1:47392", "http://127.0.0.1:47392")
MY_DATA_PORT = 47393
AGENT_EXE = "pcmole-agent.exe"
SERVICE_NAME = "pcmole"
FIREWALL_RULE = "PC Mole user simulator"
AUTOSTART_VALUE = "PcmoleUserSim"
PCMOLE_KILL_EXIT_CODE = 15   # psutil's terminate(): how PC Mole's agent ends a program
PCMOLE_CLOSE_TRIES_S = 30.0  # how long PC Mole sends Ctrl+W again before it ends the program (CLOSE_ESCALATE_SECONDS)
MAX_BODY = 1 << 20
MAX_WAIT = 900.0
IS_WIN = sys.platform == "win32"
FROZEN = bool(getattr(sys, "frozen", False))
CREATE_NO_WINDOW = 0x08000000


class UsageError(Exception):
    """A request that cannot be carried out as given (answered with ``ok: false``)."""


class Cancelled(Exception):
    """A scenario was cancelled."""


# =============================================================================================
# Pure helpers (no Windows calls; unit-tested on any OS)
# =============================================================================================

def state_dir() -> str:
    """Where the simulator keeps its timeline, token and stand-in programs (per user)."""
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, APP_NAME)


def fmt_time(t: float) -> str:
    return datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def parse_value(text: str) -> Any:
    """A command-line value: JSON when it parses (numbers, true, lists, objects), else the text."""
    try:
        return json.loads(text)
    except ValueError:
        return text


def parse_kv(args: list) -> dict:
    """``key=value`` arguments into a dict (values through :func:`parse_value`)."""
    out: dict = {}
    for arg in args:
        if "=" not in arg:
            raise UsageError(f"expected key=value, got {arg!r}")
        key, value = arg.split("=", 1)
        if not key.strip():
            raise UsageError(f"no key in {arg!r}")
        out[key.strip()] = parse_value(value)
    return out


_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def valid_exe_name(name: Any) -> str:
    """The file name a stand-in program gets: a plain ``name.exe`` (``.exe`` added when missing)."""
    n = str(name or "").strip()
    if n and not n.lower().endswith(".exe"):
        n += ".exe"
    stem = n[:-4]
    if (not stem or len(n) > 120 or n.startswith(".") or n.endswith(" ") or any(c in n for c in '\\/:*?"<>|')
            or any(ord(c) < 32 for c in n) or stem.split(".")[0].upper() in _RESERVED):
        raise UsageError(f"not a usable program name: {name!r}")
    return n


def safe_subdir(path: Any) -> str:
    """A relative folder below the stand-in programs' folder (``steamapps/common/Game``); nothing outside it."""
    parts = [p for p in str(path or "").replace("\\", "/").split("/") if p not in ("", ".")]
    for p in parts:
        if p == ".." or ":" in p or any(c in p for c in '*?"<>|') or p.endswith(" ") or p.endswith("."):
            raise UsageError(f"not a usable folder: {path!r}")
    return os.path.join(*parts) if parts else ""


def check_url(url: Any) -> str:
    """An http(s) address; ``youtube.com`` becomes ``https://youtube.com``."""
    text = str(url or "").strip()
    if text and "://" not in text:
        head, sep, rest = text.partition(":")
        if sep and "." not in head and not rest[:1].isdigit():   # javascript:..., ms-settings: (not host:port)
            raise UsageError(f"not an http(s) address: {url!r}")
        text = "https://" + text
    u = urllib.parse.urlsplit(text)
    if u.scheme not in ("http", "https") or not u.netloc:
        raise UsageError(f"not an http(s) address: {url!r}")
    return text


def url_host(url: str) -> str:
    return (urllib.parse.urlsplit(url).hostname or "").lower()


def exit_meaning(code: Optional[int]) -> str:
    """What a program's exit code says about how it ended."""
    if code is None:
        return "still running"
    if code == 0:
        return "exited normally (it was closed, or closed itself)"
    if code == PCMOLE_KILL_EXIT_CODE:
        return "terminated with exit code 15 - the way PC Mole's agent ends a program"
    if code == 1:
        return "terminated with exit code 1 (Task Manager, taskkill /f, the simulator's kill, or an error)"
    unsigned = code & 0xFFFFFFFF
    known = {0xC000013A: "ended by Ctrl+C or its console closing", 0x40010004: "ended by Windows (log off or shutdown)",
             0xC0000005: "crashed (access violation)", 0xC0000409: "crashed (stack buffer overrun / fail fast)"}
    return f"exit code {code} (0x{unsigned:08X}){': ' + known[unsigned] if unsigned in known else ''}"


def filetime_to_epoch(ft: Any) -> Optional[float]:
    try:
        value = int(ft)
    except (TypeError, ValueError):
        return None
    return (value - 116444736000000000) / 1e7 if value > 0 else None


def toast_text(payload: Any) -> list:
    """The text lines of a toast notification's XML payload (Windows' notification database)."""
    import xml.etree.ElementTree as ET

    if isinstance(payload, (bytes, bytearray)):
        payload = bytes(payload).decode("utf-8", "replace")
    if not isinstance(payload, str) or not payload.strip():
        return []
    try:
        root = ET.fromstring(payload.lstrip("\ufeff"))
    except ET.ParseError:
        return []
    return [(t.text or "").strip() for t in root.iter("text") if (t.text or "").strip()]


def png_from_bgra(width: int, height: int, bgra: bytes) -> bytes:
    """A PNG (8-bit RGB) from top-down 32-bit BGRA pixels, as GetDIBits returns them."""
    if len(bgra) < width * height * 4:
        raise ValueError("not enough pixel data")
    rgb = bytearray(width * height * 3)
    rgb[0::3] = bgra[2:width * height * 4:4]
    rgb[1::3] = bgra[1:width * height * 4:4]
    rgb[2::3] = bgra[0:width * height * 4:4]
    stride = width * 3
    raw = b"".join(b"\x00" + bytes(rgb[y * stride:(y + 1) * stride]) for y in range(height))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def tone_wav(seconds: float = 2.0, freq: float = 440.0, volume: float = 0.05, rate: int = 22050) -> bytes:
    """A mono 16-bit WAV of a sine tone, a whole number of periods long so that it loops without a click."""
    freq = max(20.0, min(float(freq), rate / 2.5))
    periods = max(1, round(freq * max(0.1, float(seconds))))
    n = max(1, round(periods * rate / freq))
    amp = int(max(0.0, min(1.0, float(volume))) * 32767)
    samples = array("h", (int(amp * math.sin(2 * math.pi * periods * i / n)) for i in range(n)))
    if sys.byteorder == "big":
        samples.byteswap()
    data = samples.tobytes()
    return (b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVEfmt "
            + struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16) + b"data" + struct.pack("<I", len(data)) + data)


def ip_allowed(ip: str, allow: Optional[list] = None) -> bool:
    """May this client talk to the simulator?  Loopback always; then the ``allow`` networks, or
    without them any private / link-local address (the local network, never the internet)."""
    try:
        addr = ipaddress.ip_address(str(ip).split("%")[0])
    except ValueError:
        return False
    if addr.version == 6 and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    if addr.is_loopback:
        return True
    if allow:
        for net in allow:
            try:
                if addr in ipaddress.ip_network(str(net), strict=False):
                    return True
            except ValueError:
                continue
        return False
    return addr.is_private or addr.is_link_local


def bearer_ok(header: Optional[str], query_token: Optional[str], token: str) -> bool:
    given = ""
    if header and header.lower().startswith("bearer "):
        given = header[7:].strip()
    elif query_token:
        given = str(query_token)
    return bool(token) and bool(given) and hmac.compare_digest(given.encode(), token.encode())


def dig(obj: Any, path: Any, default: Any = None) -> Any:
    """``obj["a"]["b"]`` for the path ``"a.b"`` or ``["a", "b"]`` (keys may hold dots in the list form)."""
    keys = path if isinstance(path, (list, tuple)) else str(path).split(".")
    for key in keys:
        if isinstance(obj, dict) and key in obj:
            obj = obj[key]
        elif isinstance(obj, list) and str(key).isdigit() and int(key) < len(obj):
            obj = obj[int(key)]
        else:
            return default
    return obj


def _as_text(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)


def _same(have: Any, want: Any) -> bool:
    if isinstance(want, list):
        return any(_same(have, w) for w in want)
    if isinstance(have, str) and isinstance(want, str):
        return have.lower() == want.lower()
    return have == want


def match_event(event: dict, crit: Optional[dict]) -> bool:
    """Does ``event`` satisfy every condition of ``crit``?

    ``key: value`` is equality (text without case; a list means any of them),
    ``key~: text`` "contains" (without case; a list means any), ``key>: n`` and
    ``key<: n`` compare numbers."""
    for key, want in (crit or {}).items():
        if key.endswith("~"):
            have = event.get(key[:-1])
            if have is None:
                return False
            text = _as_text(have).lower()
            if not any(str(w).lower() in text for w in (want if isinstance(want, list) else [want])):
                return False
        elif key.endswith(">") or key.endswith("<"):
            try:
                have_n, want_n = float(event.get(key[:-1])), float(want)
            except (TypeError, ValueError):
                return False
            if (key.endswith(">") and not have_n > want_n) or (key.endswith("<") and not have_n < want_n):
                return False
        elif not _same(event.get(key), want):
            return False
    return True


def find_markers(obj: Any, markers: list, path: str = "$", limit: int = 200) -> list:
    """Every place in a JSON document where one of ``markers`` occurs (keys and values, without case)."""
    low = [str(m).lower() for m in markers if m]
    found: list = []

    def walk(o: Any, p: str) -> None:
        if len(found) >= limit:
            return
        if isinstance(o, dict):
            for k, v in o.items():
                kp = f"{p}.{k}"
                for m in low:
                    if m in str(k).lower():
                        found.append({"path": kp, "marker": m, "in": "key"})
                walk(v, kp)
        elif isinstance(o, list):
            for i, v in enumerate(o):
                walk(v, f"{p}[{i}]")
        elif isinstance(o, str):
            lo = o.lower()
            for m in low:
                if m in lo:
                    found.append({"path": p, "marker": m, "value": o[:300]})

    walk(obj, path)
    return found


_NAMED_KEYS = {
    "backspace": 0x08, "tab": 0x09, "enter": 0x0D, "return": 0x0D, "shift": 0x10, "ctrl": 0x11, "control": 0x11,
    "alt": 0x12, "menu": 0x12, "pause": 0x13, "capslock": 0x14, "esc": 0x1B, "escape": 0x1B, "space": 0x20,
    "pageup": 0x21, "pagedown": 0x22, "end": 0x23, "home": 0x24, "left": 0x25, "up": 0x26, "right": 0x27,
    "down": 0x28, "printscreen": 0x2C, "insert": 0x2D, "delete": 0x2E, "del": 0x2E, "win": 0x5B, "lwin": 0x5B,
    "rwin": 0x5C, "apps": 0x5D, "lshift": 0xA0, "rshift": 0xA1, "lctrl": 0xA2, "rctrl": 0xA3, "lalt": 0xA4,
    "ralt": 0xA5, "volumemute": 0xAD, "volumedown": 0xAE, "volumeup": 0xAF, "medianext": 0xB0, "mediaprev": 0xB1,
    "mediastop": 0xB2, "mediaplay": 0xB3,
}
EXTENDED_KEYS = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2C, 0x2D, 0x2E, 0x5B, 0x5C, 0x5D, 0xA3, 0xA5}
MODIFIER_KEYS = {0x10, 0x11, 0x12, 0x5B, 0x5C, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5}


def key_code(name: Any) -> int:
    """The virtual-key code of ``ctrl``, ``w``, ``f5``, ``0x7e`` ..."""
    k = str(name).strip().lower()
    if k in _NAMED_KEYS:
        return _NAMED_KEYS[k]
    if len(k) == 1 and ("a" <= k <= "z" or "0" <= k <= "9"):
        return ord(k.upper())
    if k.startswith("f") and k[1:].isdigit() and 1 <= int(k[1:]) <= 24:
        return 0x6F + int(k[1:])
    if k.startswith("0x"):
        try:
            code = int(k, 16)
        except ValueError:
            code = 0
        if 0 < code < 0xFF:
            return code
    raise UsageError(f"unknown key {name!r}")


def parse_combo(text: Any) -> list:
    """``"ctrl+shift+w"`` into virtual-key codes, in the order they are pressed."""
    parts = [p for p in str(text or "").replace(" ", "").split("+") if p]
    if not parts:
        raise UsageError("no keys given")
    return [key_code(p) for p in parts]


BROWSERS = {   # name: (program, flags for a new window, flags for a private window)
    "edge": ("msedge.exe", ["--new-window"], ["--inprivate"]),
    "chrome": ("chrome.exe", ["--new-window"], ["--incognito"]),
    "brave": ("brave.exe", ["--new-window"], ["--incognito"]),
    "vivaldi": ("vivaldi.exe", ["--new-window"], ["--incognito"]),
    "opera": ("opera.exe", ["--new-window"], ["--private"]),
    "firefox": ("firefox.exe", ["-new-window"], ["-private-window"]),
}
_PROGID_BROWSERS = (("msedgehtm", "edge"), ("chromehtml", "chrome"), ("bravehtml", "brave"), ("firefoxurl", "firefox"),
                    ("operastable", "opera"), ("vivaldihtm", "vivaldi"))


def browser_command(kind: str, exe: str, url: str, private: bool = False, new_window: bool = True) -> list:
    """The command line that opens ``url`` in a new (private) window of a browser."""
    _, new_flags, private_flags = BROWSERS.get(kind, ("", ["--new-window"], ["--incognito"]))
    args = [exe]
    if private:
        args += private_flags
    elif new_window:
        args += new_flags
    return args + [url]


_BLANK_PAGES = ("", "new tab", "new private tab", "new inprivate tab", "untitled", "mozilla firefox", "start",
                "about:blank", "loading...")


def page_core(title: str) -> str:
    """The page's own part of a browser window title: ``Example Domain and 1 more page - Profile 1 -
    Microsoft Edge`` -> ``example domain`` (lower case; empty for a new tab)."""
    import re

    t = (title or "").replace("\u200b", "").strip()
    for sep in (" - ", " \u2014 ", " \u2013 "):
        if sep in t:
            t = t.split(sep)[0]
    t = re.sub(r"\s+and \d+ more pages?$", "", t.strip(), flags=re.I).strip().lower()
    return "" if t in _BLANK_PAGES else t


def browser_for_progid(progid: str) -> Optional[str]:
    low = (progid or "").lower()
    for prefix, kind in _PROGID_BROWSERS:
        if low.startswith(prefix):
            return kind
    return None


COUNTERS = ("used_minutes", "gaming_minutes", "browsing_minutes", "weekly_used_minutes", "remaining_minutes",
            "idle_minutes_today", "away_minutes_today", "locked_minutes_today", "work_minutes", "other_minutes",
            "work_details.idle_minutes", "work_details.away_minutes", "work_details.locked_minutes",
            "work_details.unknown_minutes", "work_details.week_work_minutes")


def counter_snapshot(payload: Any, extra: tuple = ()) -> dict:
    """The numeric counters of a PC Mole user payload; ``extra`` are ``(label, path)`` pairs (a program or
    site, None while it is not among the user's top entries)."""
    out: dict = {}
    for label, path in [(c, c) for c in COUNTERS] + list(extra):
        v = dig(payload, path)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            out[label] = float(v)
        elif label not in COUNTERS:
            out[label] = None
    return out


def counter_deltas(before: dict, after: dict) -> dict:
    """The change of every counter in both snapshots.  A program or site that is in the top list on one
    side only counts from 0 there; one that is in neither is left out (PC Mole lists the top N only)."""
    out = {}
    for k, a in after.items():
        if k not in before or (a is None and before[k] is None):
            continue
        out[k] = round((a or 0.0) - (before[k] or 0.0), 2)
    return out


def judge(deltas: dict, key: str, want: Any, elapsed_min: float, tolerance: float) -> tuple:
    """``(ok, text)`` for one expectation of the ``measure`` scenario.  ``want``: ``all`` (the whole
    time), ``-all``, ``none`` or a number of minutes; ``a+b`` in ``key`` adds counters up."""
    parts = [k for k in key.split("+") if k]
    missing = [k for k in parts if k not in deltas]
    if not parts or missing:
        return None, f"{key}: not in PC Mole's figures ({', '.join(missing) or 'empty'})"
    got = sum(deltas[k] for k in parts)
    if want in ("all", "elapsed"):
        target = elapsed_min
    elif want == "-all":
        target = -elapsed_min
    elif want in ("none", "zero", None):
        target = 0.0
    else:
        try:
            target = float(want)
        except (TypeError, ValueError):
            return None, f"{key}: cannot read the expectation {want!r}"
    ok = abs(got - target) <= tolerance
    return ok, f"{key}: {got:+.1f} min, expected {target:+.1f} \u00b1 {tolerance:.1f}"


SECRET_KEYS = ("token", "pcmole_token", "pin", "password", "secret")


def redact(params: Any) -> Any:
    if not isinstance(params, dict):
        return params
    return {k: ("***" if any(s in k.lower() for s in SECRET_KEYS) and v else v) for k, v in params.items()}


def brief(result: Any, keys: tuple = ("ok", "error", "id", "name", "pid", "focused", "why_not_focused", "ended",
                                       "exit_code", "meaning", "title", "note")) -> str:
    if not isinstance(result, dict):
        return str(result)[:300]
    return ", ".join(f"{k}={result[k]!r}" for k in keys if k in result and result[k] not in (None, ""))[:600]


def as_list(value: Any, default: Optional[list] = None) -> list:
    if value is None:
        return list(default or [])
    if isinstance(value, list):
        return value
    return [v.strip() for v in str(value).split(",") if v.strip()]


def tick_within(tick: int, start: int, end: int, slack: int = 50) -> bool:
    """Is ``GetTickCount`` value ``tick`` within ``[start - slack, end + slack]``?  Ticks wrap after 49.7 days."""
    lo = (int(start) - slack) & 0xFFFFFFFF
    return ((int(tick) - lo) & 0xFFFFFFFF) <= ((int(end) + slack - lo) & 0xFFFFFFFF)


def tcp_owner(rows: list, local: tuple, remote: tuple) -> Optional[int]:
    """The pid owning the TCP connection ``local`` -> ``remote`` (``(ip, port)`` each) in a table of
    ``(local ip, local port, remote ip, remote port, pid)`` rows; None when it is not there."""
    for lip, lport, rip, rport, pid in rows:
        if (lip, lport, rip, rport) == (local[0], local[1], remote[0], remote[1]):
            return int(pid)
    return None


def relay_url(pcmole_base: Optional[str], lan_ip: Optional[str], user: str) -> Optional[str]:
    """Where PC Mole's relay reaches this simulator from other PCs (``https://<ip>:47392/api/usersim/<user>``)."""
    if not pcmole_base:
        return None
    u = urllib.parse.urlsplit(pcmole_base)
    host = lan_ip or u.hostname or "127.0.0.1"
    return f"{u.scheme}://{host}:{u.port or 47392}/api/usersim/{urllib.parse.quote(user.lower())}"


def rank_ipv4s(ips: list, default: Optional[str] = None) -> list:
    """This PC's addresses, the likeliest to be reached from the home network first: 192.168.x.x that
    does not end in .1 (virtual adapters and routers do), other 192.168.x.x, the default route's,
    then the rest (VPN and virtual adapters are often 10.x or 172.x)."""
    def key(ip: str) -> tuple:
        home = ip.startswith("192.168.")
        return (0 if home and not ip.endswith(".1") else 1 if home else 2 if ip == default else 3, ip)

    return sorted(set(ips), key=key)


def local_ipv4s() -> list:
    ips = set()
    default = None
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    try:   # the address of the default route (a UDP "connect" sends nothing)
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("192.0.2.1", 9))
            default = s.getsockname()[0]
            ips.add(default)
        finally:
            s.close()
    except OSError:
        pass
    return rank_ipv4s([ip for ip in ips if not ip.startswith("127.") and not ip.startswith("169.254.")], default)


# -- what the 0.8.0 scenarios work out (pure: tested in tests/test_usersim.py) -------------------

HYDRA_FLAG = "hydra-armed.flag"      # in %SystemRoot% while Hydra Multi-Seat's seats are on
HYDRA_SERVICE = "hydra-service"
ASTER_STATION = "multiseat"          # ASTER's station name for every workplace after the first
WTS_STATES = {0: "active", 1: "connected", 2: "connected", 3: "other", 4: "disconnected", 5: "idle",
              6: "listen", 7: "reset", 8: "down", 9: "init"}


def expected_seat(state: str, station: str, hydra: bool) -> Optional[str]:
    """What PC Mole (``multiseat.mode: auto``) should take a session for that Windows lists in
    ``state`` on ``station``: "aster", "hydra" or None (no multiseat seat).  The same rule as
    ``pcmole.winsessions.multiseat_seat`` - a test holds the two together."""
    if state != "disconnected":
        return None
    name = (station or "").strip().lower()
    if name == ASTER_STATION:
        return "aster"
    if hydra and not name.startswith("rdp"):
        return "hydra"
    return None


def totp_code(secret: str, at: float, step: int = 30, digits: int = 6) -> str:
    """The code an authenticator app shows for ``secret`` (base32) at the time ``at`` (RFC 6238, SHA-1)."""
    text = "".join(str(secret).split()).replace("-", "").upper()
    key = base64.b32decode(text + "=" * (-len(text) % 8))
    digest = hmac.new(key, struct.pack(">Q", int(at // step)), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    number = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(number % 10 ** digits).zfill(digits)


def spans_problem(spans: Any) -> Optional[str]:
    """What is wrong with a day's spans (``GET /api/users/<user>/schedule``), or None: they must
    cover 00:00-24:00 without a hole or an overlap, each of a known kind, open or not as its kind says."""
    if not isinstance(spans, list) or not spans:
        return "no spans"
    at = 0
    for span in spans:
        if not isinstance(span, dict):
            return f"not a span: {span!r}"
        start, end, kind = span.get("from_minute"), span.get("to_minute"), span.get("kind")
        if not isinstance(start, (int, float)) or not isinstance(end, (int, float)):
            return f"a span without minutes: {span!r}"
        if start != at:
            return f"{'a hole' if start > at else 'an overlap'} at minute {at} (the next span starts at {start})"
        if end <= start:
            return f"an empty span at minute {start}"
        if kind not in ("open", "bedtime", "hours"):
            return f"unknown kind {kind!r}"
        if bool(span.get("allowed")) != (kind == "open"):
            return f"the {kind} span at minute {start} says allowed={span.get('allowed')!r}"
        at = end
    return None if at == 1440 else f"the spans end at minute {at}, not at 1440"


def span_at(spans: Any, minute: float) -> Optional[dict]:
    for span in spans if isinstance(spans, list) else []:
        if isinstance(span, dict) and span.get("from_minute", 0) <= minute < span.get("to_minute", 0):
            return span
    return None


def export_day(export: Any, day: str) -> Optional[dict]:
    """The row of ``day`` (ISO date) in an export, or None."""
    for row in dig(export, "days", []) or []:
        if isinstance(row, dict) and row.get("date") == day:
            return row
    return None


def csv_rows(text: Any) -> list:
    """An export as CSV, read back: a list of ``[date, kind, name, minutes]`` rows (the header first)."""
    import csv
    import io

    return [row for row in csv.reader(io.StringIO(str(text))) if row]


def merge_state(known: dict, message: dict) -> dict:
    """The state after a ``state`` push, as a client that asked for changes only keeps it
    (``/api/ws?delta=1``): a whole state replaces everything; a partial one brings the parts that
    changed, and a user the PC no longer lists (``users_all``) goes."""
    if message.get("partial") is not True:
        return {"pc": message.get("pc") or {}, "users": dict(message.get("users") or {})}
    users = {**(known.get("users") or {}), **(message.get("users") or {})}
    names = message.get("users_all")
    if isinstance(names, list):
        users = {u: s for u, s in users.items() if u in names}
    return {"pc": message["pc"] if isinstance(message.get("pc"), dict) else (known.get("pc") or {}), "users": users}


def version_at_least(text: Any, *want: int) -> bool:
    """Is the version ``text`` ("0.8.0", "0.10.1-rc1") at least ``want`` (0, 8)?  False for what is no version."""
    numbers = []
    for part in str(text or "").split(".")[:len(want)]:
        digits = "".join(ch for ch in part[:6] if ch.isdigit()) if part[:1].isdigit() else ""
        if not digits:
            return False
        numbers.append(int(part[:len(digits)]) if part[:len(digits)].isdigit() else int(digits))
    return bool(numbers) and tuple(numbers) + (0,) * (len(want) - len(numbers)) >= tuple(want)


WS_MAGIC = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def ws_accept(key: str) -> str:
    return base64.b64encode(hashlib.sha1((key + WS_MAGIC).encode("ascii")).digest()).decode("ascii")


def ws_frame(opcode: int, payload: bytes = b"", mask: Optional[bytes] = None) -> bytes:
    """One final WebSocket frame as a client sends it (masked; ``mask``: four bytes, random when left out)."""
    mask = mask if mask is not None else secrets.token_bytes(4)
    n = len(payload)
    head = bytes([0x80 | (opcode & 0x0F)])
    if n < 126:
        head += bytes([0x80 | n])
    elif n < 65536:
        head += bytes([0x80 | 126]) + struct.pack(">H", n)
    else:
        head += bytes([0x80 | 127]) + struct.pack(">Q", n)
    return head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload))


def ws_parse(buffer: bytes) -> Optional[tuple]:
    """The first frame in ``buffer``: ``(fin, opcode, payload, bytes used)``; None while it is incomplete."""
    if len(buffer) < 2:
        return None
    fin, opcode = bool(buffer[0] & 0x80), buffer[0] & 0x0F
    masked, n = bool(buffer[1] & 0x80), buffer[1] & 0x7F
    at = 2
    if n == 126:
        if len(buffer) < 4:
            return None
        n, at = struct.unpack(">H", buffer[2:4])[0], 4
    elif n == 127:
        if len(buffer) < 10:
            return None
        n, at = struct.unpack(">Q", buffer[2:10])[0], 10
    mask = b""
    if masked:
        if len(buffer) < at + 4:
            return None
        mask, at = buffer[at:at + 4], at + 4
    if len(buffer) < at + n:
        return None
    payload = buffer[at:at + n]
    if masked:
        payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    return fin, opcode, payload, at + n


def soak_phase(elapsed: float, use_seconds: float, rest_seconds: float, items: int) -> tuple:
    """Where a soak run is ``elapsed`` seconds in: ``(cycle, "use" | "rest", item)``.  A cycle is
    ``use_seconds`` at one of ``items`` things in turn, then ``rest_seconds`` without input."""
    cycle_len = max(1.0, use_seconds + rest_seconds)
    cycle = int(elapsed // cycle_len)
    resting = rest_seconds > 0 and (elapsed - cycle * cycle_len) >= use_seconds
    return cycle, "rest" if resting else "use", cycle % max(1, items)


def stalls(samples: list, key: str, limit: float) -> list:
    """Pairs of neighbouring samples between which ``key`` did not grow although more than
    ``limit`` seconds passed (a counter of rounds that stood still: the service hung)."""
    out = []
    for before, after in zip(samples, samples[1:]):
        a, b = before.get(key), after.get(key)
        if isinstance(a, (int, float)) and isinstance(b, (int, float)) and b <= a \
                and after.get("t", 0) - before.get("t", 0) > limit and before.get("started") == after.get("started"):
            out.append((before.get("at"), after.get("at"), a))
    return out


# -- sign-in hours (pure: tested in tests/test_usersim.py) ---------------------------------------

SIGN_IN_FILE = "sign-in-hours.json"   # a sign_in_hours run's hours to put back, should the sign-out end it first
_SIGN_IN_LOCK = threading.Lock()      # finishing it once at a time (at the start, after configure, by hand)
DAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def hhmm(minute: float) -> str:
    """Minute of the day as ``HH:MM`` (1440: ``24:00``)."""
    minute = int(minute)
    return f"{minute // 60:02d}:{minute % 60:02d}"


def _day_minute(text: str) -> int:
    hours, sep, minutes = text.strip().partition(":")
    if not sep or not hours.isdigit() or not minutes.isdigit() or len(minutes) != 2:
        raise ValueError(text)
    value = int(hours) * 60 + int(minutes)
    if int(minutes) > 59 or value > 1440:
        raise ValueError(text)
    return value


def day_windows(text: Any) -> Optional[list]:
    """One day of the sign-in hours as PC Mole's state shows them (``sign_in_details.schedule``):
    ``"07:00-12:00, 13:00-24:00"`` -> ``[(420, 720), (780, 1440)]``, ``"any"`` -> the whole day,
    ``"never"`` -> ``[]``; None for what is none of these."""
    s = str(text if text is not None else "").strip().lower()
    if s in ("any", "all"):
        return [(0, 1440)]
    if s == "never":
        return []
    out = []
    for part in s.split(","):
        start, sep, end = part.partition("-")
        try:
            a, b = _day_minute(start), _day_minute(end)
        except ValueError:
            return None
        if not sep or b <= a:
            return None
        out.append((a, b))
    return sorted(out)


def windows_text(windows: list) -> str:
    """:func:`day_windows` the other way round, as ``set_sign_in_hours`` takes a day."""
    if not windows:
        return "never"
    if list(windows) == [(0, 1440)]:
        return "all"
    return ", ".join(f"{hhmm(a)}-{hhmm(b)}" for a, b in windows)


def sign_in_gap(schedule: Any, day: str, end: int, again: int) -> Optional[dict]:
    """The sign-in hours ``schedule`` (per day, as the state shows them) with signing in closed on ``day``
    from minute ``end`` to ``again``: per day for ``set_sign_in_hours``, every other day as it is - so the
    hours are never wider than before, and need no parent PIN.  None when signing in is not open at ``end``
    that day (there is nothing to close) or ``schedule`` cannot be read."""
    if not isinstance(schedule, dict) or day not in DAY_NAMES or not 0 <= end < again <= 1440:
        return None
    out = {}
    for name in DAY_NAMES:
        windows = day_windows(schedule.get(name))
        if windows is None:
            return None
        if name == day:
            if not any(a <= end < b for a, b in windows):
                return None
            windows = [(x, y) for a, b in windows for x, y in ((a, min(b, end)), (max(a, again), b)) if x < y]
        out[name] = windows_text(windows)
    return out


def sign_in_restore(details: Any) -> Optional[dict]:
    """What puts a user's sign-in hours back after the scenario: None (drop what it set: config.yaml's apply
    again) when they came from config.yaml, else those in force before, per day (set from Home Assistant)."""
    if not isinstance(details, dict) or details.get("source") == "config":
        return None
    schedule = details.get("schedule")
    if not isinstance(schedule, dict) or any(day_windows(schedule.get(name)) is None for name in DAY_NAMES):
        return None
    return {name: str(schedule[name]) for name in DAY_NAMES}


def sign_in_verdict(events: Any, since: float) -> dict:
    """What PC Mole's event log of a user (``/api/events``) says about the end of the sign-in hours since
    ``since``: ``signed_out`` (a log off for the sign-in hours), ``locked`` (a lock for the hours instead),
    and those events with ``time_up``."""
    found: dict = {"logoff": [], "lock": [], "time_up": []}
    for e in events if isinstance(events, list) else []:
        ts = e.get("ts") if isinstance(e, dict) else None
        if not isinstance(ts, (int, float)) or isinstance(ts, bool) or ts < since - 2:
            continue
        kind, detail = e.get("kind"), str(e.get("detail") or "")
        if (kind == "logoff" and "(sign-in hours)" in detail) or (kind == "lock" and "reason=hours" in detail) \
                or kind == "time_up":
            found[kind].append({"at": fmt_time(ts), "detail": detail[:200]})
    return {"signed_out": bool(found["logoff"]), "locked": bool(found["lock"]), **found}


# =============================================================================================
# Timeline
# =============================================================================================

class EventLog:
    """Numbered events, kept in memory and appended to a JSON-lines file (so the timeline survives
    the simulator: a log off, a crash, a restart).  ``wait`` blocks until a matching event arrives."""

    def __init__(self, path: Optional[str], keep: int = 5000, max_bytes: int = 5_000_000):
        self._cond = threading.Condition()
        self._events: deque = deque(maxlen=keep)
        self.seq = 0
        self.path = path
        self.max_bytes = max_bytes
        self._fh = None
        self.previous: Optional[dict] = None   # how the previous run ended, when there was one
        if path:
            self._load()
            try:
                self._fh = open(path, "a", encoding="utf-8")
            except OSError:
                self._fh = None

    def _load(self) -> None:
        try:
            with open(self.path, encoding="utf-8") as fh:
                lines = deque(fh, maxlen=self._events.maxlen)
        except OSError:
            return
        for line in lines:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if isinstance(ev, dict) and isinstance(ev.get("seq"), int):
                self._events.append(ev)
                self.seq = max(self.seq, ev["seq"])
        if self._events:
            last = self._events[-1]
            self.previous = {"last_event": last,
                             "ended": "stopped normally" if last.get("kind") == "stopped" else
                             "without stopping (killed, logged off, shut down or crashed) - see last_event"}

    def add(self, kind: str, /, **fields: Any) -> dict:
        now = time.time()
        with self._cond:
            self.seq += 1
            ev = {"seq": self.seq, "t": round(now, 3), "at": fmt_time(now), "kind": kind}
            ev.update({k: v for k, v in fields.items() if v is not None and k not in ev})
            self._events.append(ev)
            self._write(ev)
            self._cond.notify_all()
        return ev

    def _write(self, ev: dict) -> None:
        if not self._fh:
            return
        try:
            self._fh.write(json.dumps(ev, ensure_ascii=False, default=str) + "\n")
            self._fh.flush()
            if self._fh.tell() > self.max_bytes:
                self._fh.close()
                os.replace(self.path, self.path + ".1")
                self._fh = open(self.path, "a", encoding="utf-8")
        except (OSError, ValueError):
            pass

    def query(self, since: int = 0, crit: Optional[dict] = None) -> list:
        with self._cond:
            return [e for e in self._events if e["seq"] > since and (not crit or match_event(e, crit))]

    def wait(self, since: int, crit: Optional[dict] = None, timeout: float = 30.0) -> list:
        deadline = time.monotonic() + max(0.0, float(timeout))
        with self._cond:
            while True:
                hits = [e for e in self._events if e["seq"] > since and (not crit or match_event(e, crit))]
                if hits:
                    return hits
                left = deadline - time.monotonic()
                if left <= 0:
                    return []
                self._cond.wait(left)

    def close(self) -> None:
        with self._cond:
            if self._fh:
                try:
                    self._fh.close()
                except OSError:
                    pass
                self._fh = None


# =============================================================================================
# Windows layer (ctypes)
# =============================================================================================

class _Api:
    """Typed Win32 functions; filled in on Windows only."""


w = _Api()

WM_DESTROY, WM_PAINT, WM_CLOSE, WM_QUERYENDSESSION, WM_ERASEBKGND = 0x0002, 0x000F, 0x0010, 0x0011, 0x0014
WM_ENDSESSION, WM_GETTEXT, WM_KEYDOWN, WM_SYSKEYDOWN, WM_TIMER = 0x0016, 0x000D, 0x0100, 0x0104, 0x0113
WM_POWERBROADCAST, WM_WTSSESSION_CHANGE = 0x0218, 0x02B1
ENDSESSION_CLOSEAPP, ENDSESSION_CRITICAL, ENDSESSION_LOGOFF = 0x1, 0x40000000, 0x80000000
PBT_APMSUSPEND, PBT_APMRESUMESUSPEND, PBT_APMRESUMEAUTOMATIC, PBT_POWERSETTINGCHANGE = 0x4, 0x7, 0x12, 0x8013
SESSION_CHANGES = {1: "console_connect", 2: "console_disconnect", 3: "remote_connect", 4: "remote_disconnect",
                   5: "logon", 6: "logoff", 7: "lock", 8: "unlock", 9: "remote_control"}
VK_CONTROL, VK_SHIFT, VK_MENU, VK_RETURN, VK_F15 = 0x11, 0x10, 0x12, 0x0D, 0x7E

if IS_WIN:
    import ctypes
    import winreg
    from ctypes import wintypes

    _u32 = ctypes.WinDLL("user32", use_last_error=True)
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _g32 = ctypes.WinDLL("gdi32", use_last_error=True)
    _adv = ctypes.WinDLL("advapi32", use_last_error=True)
    _wts = ctypes.WinDLL("wtsapi32", use_last_error=True)
    _sh32 = ctypes.WinDLL("shell32", use_last_error=True)
    _nt = ctypes.WinDLL("ntdll")

    LRESULT = ctypes.c_ssize_t
    H = wintypes.HANDLE
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", wintypes.LONG), ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
                    ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", H), ("hIcon", H),
                    ("hCursor", H), ("hbrBackground", H), ("lpszMenuName", wintypes.LPCWSTR),
                    ("lpszClassName", wintypes.LPCWSTR), ("hIconSm", H)]

    class PAINTSTRUCT(ctypes.Structure):
        _fields_ = [("hdc", H), ("fErase", wintypes.BOOL), ("rcPaint", wintypes.RECT), ("fRestore", wintypes.BOOL),
                    ("fIncUpdate", wintypes.BOOL), ("rgbReserved", ctypes.c_byte * 32)]

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                    ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                    ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                    ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]

    class BITMAPINFO(ctypes.Structure):
        _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                    ("dwFlags", wintypes.DWORD)]

    class SERVICE_STATUS_PROCESS(ctypes.Structure):
        _fields_ = [("dwServiceType", wintypes.DWORD), ("dwCurrentState", wintypes.DWORD),
                    ("dwControlsAccepted", wintypes.DWORD), ("dwWin32ExitCode", wintypes.DWORD),
                    ("dwServiceSpecificExitCode", wintypes.DWORD), ("dwCheckPoint", wintypes.DWORD),
                    ("dwWaitHint", wintypes.DWORD), ("dwProcessId", wintypes.DWORD), ("dwServiceFlags", wintypes.DWORD)]

    class QUERY_SERVICE_CONFIGW(ctypes.Structure):
        _fields_ = [("dwServiceType", wintypes.DWORD), ("dwStartType", wintypes.DWORD),
                    ("dwErrorControl", wintypes.DWORD), ("lpBinaryPathName", wintypes.LPWSTR),
                    ("lpLoadOrderGroup", wintypes.LPWSTR), ("dwTagId", wintypes.DWORD),
                    ("lpDependencies", wintypes.LPWSTR), ("lpServiceStartName", wintypes.LPWSTR),
                    ("lpDisplayName", wintypes.LPWSTR)]

    class LUID(ctypes.Structure):
        _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                    ("Data4", ctypes.c_ubyte * 8)]

    class WTS_SESSION_INFOW(ctypes.Structure):
        _fields_ = [("SessionId", wintypes.DWORD), ("pWinStationName", wintypes.LPWSTR), ("State", ctypes.c_int)]

    GUID_CONSOLE_DISPLAY_STATE = GUID(0x6FE69556, 0x704A, 0x47A0, (ctypes.c_ubyte * 8)(0x8F, 0x24, 0xC2, 0x8D, 0x93, 0x6F, 0xDA, 0x47))

    def _bind(dll: Any, name: str, restype: Any, *argtypes: Any, optional: bool = False) -> None:
        try:
            fn = getattr(dll, name)
        except AttributeError:
            if optional:
                setattr(w, name, None)
                return
            raise
        fn.restype = restype
        fn.argtypes = list(argtypes)
        setattr(w, name, fn)

    U, I, B, D = wintypes.UINT, ctypes.c_int, wintypes.BOOL, wintypes.DWORD
    HW, PD = wintypes.HWND, ctypes.POINTER(wintypes.DWORD)
    # user32: windows, input, desktop
    _bind(_u32, "GetForegroundWindow", HW)
    _bind(_u32, "GetWindowThreadProcessId", D, HW, PD)
    _bind(_u32, "GetWindowTextLengthW", I, HW)
    _bind(_u32, "GetWindowTextW", I, HW, wintypes.LPWSTR, I)
    _bind(_u32, "GetClassNameW", I, HW, wintypes.LPWSTR, I)
    _bind(_u32, "SetWindowTextW", B, HW, wintypes.LPCWSTR)
    _bind(_u32, "IsWindow", B, HW)
    _bind(_u32, "IsWindowVisible", B, HW)
    _bind(_u32, "IsIconic", B, HW)
    _bind(_u32, "GetWindow", HW, HW, U)
    _bind(_u32, "EnumWindows", B, WNDENUMPROC, wintypes.LPARAM)
    _bind(_u32, "EnumChildWindows", B, HW, WNDENUMPROC, wintypes.LPARAM)
    _bind(_u32, "SetForegroundWindow", B, HW)
    _bind(_u32, "BringWindowToTop", B, HW)
    _bind(_u32, "ShowWindow", B, HW, I)
    _bind(_u32, "SetWindowPos", B, HW, HW, I, I, I, I, U)
    _bind(_u32, "SwitchToThisWindow", None, HW, B, optional=True)
    _bind(_u32, "AttachThreadInput", B, D, D, B)
    _bind(_u32, "SendInput", U, U, ctypes.POINTER(INPUT), I)
    _bind(_u32, "MapVirtualKeyW", U, U, U)
    _bind(_u32, "GetKeyState", ctypes.c_short, I)
    _bind(_u32, "GetLastInputInfo", B, ctypes.POINTER(LASTINPUTINFO))
    _bind(_u32, "LockWorkStation", B)
    _bind(_u32, "ExitWindowsEx", B, U, D)
    _bind(_u32, "PostMessageW", B, HW, U, wintypes.WPARAM, wintypes.LPARAM)
    _bind(_u32, "SendMessageTimeoutW", LRESULT, HW, U, wintypes.WPARAM, ctypes.c_void_p, U, U,
          ctypes.POINTER(ctypes.c_size_t))
    _bind(_u32, "PeekMessageW", B, ctypes.POINTER(wintypes.MSG), HW, U, U, U)
    _bind(_u32, "GetMessageW", B, ctypes.POINTER(wintypes.MSG), HW, U, U)
    _bind(_u32, "TranslateMessage", B, ctypes.POINTER(wintypes.MSG))
    _bind(_u32, "DispatchMessageW", LRESULT, ctypes.POINTER(wintypes.MSG))
    _bind(_u32, "PostQuitMessage", None, I)
    _bind(_u32, "DefWindowProcW", LRESULT, HW, U, wintypes.WPARAM, wintypes.LPARAM)
    _bind(_u32, "RegisterClassExW", wintypes.ATOM, ctypes.POINTER(WNDCLASSEXW))
    _bind(_u32, "CreateWindowExW", HW, D, wintypes.LPCWSTR, wintypes.LPCWSTR, D, I, I, I, I, HW, H, H, ctypes.c_void_p)
    _bind(_u32, "DestroyWindow", B, HW)
    _bind(_u32, "BeginPaint", H, HW, ctypes.POINTER(PAINTSTRUCT))
    _bind(_u32, "EndPaint", B, HW, ctypes.POINTER(PAINTSTRUCT))
    _bind(_u32, "GetClientRect", B, HW, ctypes.POINTER(wintypes.RECT))
    _bind(_u32, "FillRect", I, H, ctypes.POINTER(wintypes.RECT), H)
    _bind(_u32, "DrawTextW", I, H, wintypes.LPCWSTR, I, ctypes.POINTER(wintypes.RECT), U)
    _bind(_u32, "LoadCursorW", H, H, ctypes.c_void_p)
    _bind(_u32, "SetTimer", ctypes.c_size_t, HW, ctypes.c_size_t, U, ctypes.c_void_p)
    _bind(_u32, "GetSystemMetrics", I, I)
    _bind(_u32, "GetDC", H, HW)
    _bind(_u32, "ReleaseDC", I, HW, H)
    _bind(_u32, "MonitorFromWindow", H, HW, D)
    _bind(_u32, "GetMonitorInfoW", B, H, ctypes.POINTER(MONITORINFO))
    _bind(_u32, "OpenInputDesktop", H, D, B, D)
    _bind(_u32, "GetUserObjectInformationW", B, H, I, ctypes.c_void_p, D, PD)
    _bind(_u32, "CloseDesktop", B, H)
    _bind(_u32, "RegisterPowerSettingNotification", H, H, ctypes.POINTER(GUID), D)
    _bind(_u32, "UnregisterPowerSettingNotification", B, H)
    _bind(_u32, "SetProcessDpiAwarenessContext", B, H, optional=True)
    _bind(_u32, "SetProcessDPIAware", B, optional=True)
    # kernel32
    _bind(_k32, "GetCurrentProcessId", D)
    _bind(_k32, "GetCurrentThreadId", D)
    _bind(_k32, "GetCurrentProcess", H)
    _bind(_k32, "GetTickCount", D)
    _bind(_k32, "ProcessIdToSessionId", B, D, PD)
    _bind(_k32, "CreateToolhelp32Snapshot", H, D, D)
    _bind(_k32, "Process32FirstW", B, H, ctypes.POINTER(PROCESSENTRY32W))
    _bind(_k32, "Process32NextW", B, H, ctypes.POINTER(PROCESSENTRY32W))
    _bind(_k32, "OpenProcess", H, D, B, D)
    _bind(_k32, "CloseHandle", B, H)
    _bind(_k32, "TerminateProcess", B, H, U)
    _bind(_k32, "QueryFullProcessImageNameW", B, H, D, wintypes.LPWSTR, PD)
    _bind(_k32, "GetModuleHandleW", H, wintypes.LPCWSTR)
    _bind(_k32, "GetConsoleWindow", HW)
    # gdi32
    _bind(_g32, "CreateCompatibleDC", H, H)
    _bind(_g32, "CreateCompatibleBitmap", H, H, I, I)
    _bind(_g32, "SelectObject", H, H, H)
    _bind(_g32, "BitBlt", B, H, I, I, I, I, H, I, I, D)
    _bind(_g32, "StretchBlt", B, H, I, I, I, I, H, I, I, I, I, D)
    _bind(_g32, "SetStretchBltMode", I, H, I)
    _bind(_g32, "SetBrushOrgEx", B, H, I, I, ctypes.c_void_p)
    _bind(_g32, "GetDIBits", I, H, H, U, U, ctypes.c_void_p, ctypes.POINTER(BITMAPINFO), U)
    _bind(_g32, "DeleteObject", B, H)
    _bind(_g32, "DeleteDC", B, H)
    _bind(_g32, "CreateSolidBrush", H, D)
    _bind(_g32, "SetBkMode", I, H, I)
    _bind(_g32, "SetTextColor", D, H, D)
    _bind(_g32, "CreateFontW", H, I, I, I, I, I, D, D, D, D, D, D, D, D, wintypes.LPCWSTR)
    # advapi32
    _bind(_adv, "GetUserNameW", B, wintypes.LPWSTR, PD)
    _bind(_adv, "OpenSCManagerW", H, wintypes.LPCWSTR, wintypes.LPCWSTR, D)
    _bind(_adv, "OpenServiceW", H, H, wintypes.LPCWSTR, D)
    _bind(_adv, "CloseServiceHandle", B, H)
    _bind(_adv, "QueryServiceStatusEx", B, H, I, ctypes.c_void_p, D, PD)
    _bind(_adv, "QueryServiceConfigW", B, H, ctypes.c_void_p, D, PD)
    _bind(_adv, "OpenProcessToken", B, H, D, ctypes.POINTER(H))
    _bind(_adv, "GetTokenInformation", B, H, I, ctypes.c_void_p, D, PD)
    _bind(_adv, "LookupPrivilegeNameW", B, wintypes.LPCWSTR, ctypes.POINTER(LUID), wintypes.LPWSTR, PD)
    # wtsapi32, ntdll, shell32
    _bind(_wts, "WTSRegisterSessionNotification", B, HW, D)
    _bind(_wts, "WTSUnRegisterSessionNotification", B, HW)
    _bind(_wts, "WTSEnumerateSessionsW", B, H, D, D, ctypes.POINTER(ctypes.POINTER(WTS_SESSION_INFOW)), PD)
    _bind(_wts, "WTSQuerySessionInformationW", B, H, D, I, ctypes.POINTER(ctypes.c_void_p), PD)
    _bind(_wts, "WTSFreeMemory", None, ctypes.c_void_p)
    _bind(_k32, "WTSGetActiveConsoleSessionId", D)
    _bind(_nt, "NtSuspendProcess", ctypes.c_long, H)
    _bind(_nt, "NtResumeProcess", ctypes.c_long, H)
    _bind(_sh32, "ShellExecuteW", H, HW, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, I)
    _bind(_sh32, "IsUserAnAdmin", B)
    _iphlp = ctypes.WinDLL("iphlpapi")
    _bind(_iphlp, "GetExtendedTcpTable", D, ctypes.c_void_p, PD, B, U, I, U)

    INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
    MOUSEEVENTF_MOVE, KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 0x1, 0x1, 0x2, 0x4
    INVALID_HANDLE = ctypes.c_void_p(-1).value


def _need_windows() -> None:
    if not IS_WIN:
        raise UsageError("this needs Windows")


def win_error(code: Optional[int] = None) -> str:
    if not IS_WIN:
        return "not Windows"
    code = ctypes.get_last_error() if code is None else code
    return f"{code}: {ctypes.FormatError(code).strip()}"


def set_dpi_aware() -> None:
    if not IS_WIN:
        return
    try:
        if w.SetProcessDpiAwarenessContext and w.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except OSError:
        pass
    try:
        if w.SetProcessDPIAware:
            w.SetProcessDPIAware()
    except OSError:
        pass


def foreground_window() -> int:
    return int(w.GetForegroundWindow() or 0) if IS_WIN else 0


def window_pid(hwnd: int) -> int:
    pid = wintypes.DWORD()
    w.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def window_title(hwnd: int) -> str:
    if not hwnd:
        return ""
    n = w.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 2)
    w.GetWindowTextW(hwnd, buf, n + 2)
    return buf.value


def window_class(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    w.GetClassNameW(hwnd, buf, 256)
    return buf.value


def top_windows(visible_only: bool = True) -> list:
    out: list = []

    @WNDENUMPROC
    def cb(hwnd: Any, _lparam: Any) -> bool:
        if hwnd and (not visible_only or w.IsWindowVisible(hwnd)):
            out.append(int(hwnd))
        return True

    w.EnumWindows(cb, 0)
    return out


def control_texts(hwnd: int) -> list:
    """The texts of a dialog's controls (message, buttons), read the way that works across processes."""
    texts: list = []

    @WNDENUMPROC
    def cb(child: Any, _lparam: Any) -> bool:
        buf = ctypes.create_unicode_buffer(1024)
        res = ctypes.c_size_t()
        if w.SendMessageTimeoutW(child, WM_GETTEXT, 1024, ctypes.addressof(buf), 0x0002 | 0x0008, 500, ctypes.byref(res)):
            if buf.value.strip():
                texts.append(buf.value.strip())
        return len(texts) < 20

    w.EnumChildWindows(hwnd, cb, 0)
    return texts


_name_cache: dict = {}


def process_table() -> dict:
    """``{pid: (exe name, parent pid)}`` of every process (names need no access rights)."""
    snap = w.CreateToolhelp32Snapshot(0x2, 0)   # TH32CS_SNAPPROCESS
    if not snap or snap == INVALID_HANDLE:
        return {}
    out = {}
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(entry)
        ok = w.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            out[int(entry.th32ProcessID)] = (entry.szExeFile, int(entry.th32ParentProcessID))
            ok = w.Process32NextW(snap, ctypes.byref(entry))
    finally:
        w.CloseHandle(snap)
    return out


def process_path(pid: int) -> str:
    h = w.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        return buf.value if w.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)) else ""
    finally:
        w.CloseHandle(h)


def process_name(pid: int) -> str:
    """The program name of ``pid`` (cached for a few seconds: pids are reused)."""
    if not pid:
        return ""
    now = time.monotonic()
    hit = _name_cache.get(pid)
    if hit and now - hit[1] < 5.0:
        return hit[0]
    path = process_path(pid)
    name = os.path.basename(path) if path else process_table().get(pid, ("", 0))[0]
    if len(_name_cache) > 2000:
        _name_cache.clear()
    _name_cache[pid] = (name, now)
    return name


def session_of(pid: int) -> Optional[int]:
    sid = wintypes.DWORD()
    return int(sid.value) if w.ProcessIdToSessionId(pid, ctypes.byref(sid)) else None


def descendants(root: int, table: dict) -> set:
    out, todo = {root}, [root]
    while todo:
        parent = todo.pop()
        for pid, (_name, ppid) in table.items():
            if ppid == parent and pid not in out and pid != parent:
                out.add(pid)
                todo.append(pid)
    return out


def window_info(hwnd: int) -> dict:
    if not hwnd:
        return {"hwnd": 0}
    pid = window_pid(hwnd)
    return {"hwnd": hwnd, "pid": pid, "exe": process_name(pid), "title": window_title(hwnd), "class": window_class(hwnd)}


def user_name() -> str:
    buf = ctypes.create_unicode_buffer(260)
    n = wintypes.DWORD(260)
    return buf.value if w.GetUserNameW(buf, ctypes.byref(n)) else os.environ.get("USERNAME", "")


def idle_seconds() -> Optional[float]:
    info = LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(info)
    if not w.GetLastInputInfo(ctypes.byref(info)):
        return None
    return round(((w.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000.0, 1)


def input_desktop() -> Optional[str]:
    """The name of the desktop that gets input ("Default"); None when it cannot be opened (locked, UAC)."""
    h = w.OpenInputDesktop(0, False, 0x0100)
    if not h:
        return None
    try:
        buf = ctypes.create_unicode_buffer(256)
        needed = wintypes.DWORD()
        w.GetUserObjectInformationW(h, 2, buf, ctypes.sizeof(buf), ctypes.byref(needed))
        return buf.value
    finally:
        w.CloseDesktop(h)


_INJECTIONS: deque = deque(maxlen=64)   # [tick before, tick after] of the simulator's own input


def send_inputs(items: list) -> bool:
    arr = (INPUT * len(items))(*items)
    mark = [w.GetTickCount(), w.GetTickCount() + 1000]   # provisional, until SendInput returned
    _INJECTIONS.append(mark)
    sent = w.SendInput(len(items), arr, ctypes.sizeof(INPUT))
    mark[1] = w.GetTickCount()
    return sent == len(items)


def last_input_tick() -> Optional[int]:
    info = LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(info)
    return int(info.dwTime) if w.GetLastInputInfo(ctypes.byref(info)) else None


def input_was_ours(tick: int) -> bool:
    """Was the last input Windows saw one the simulator made itself?"""
    return any(tick_within(tick, start, end) for start, end in list(_INJECTIONS))


def mouse_nudge() -> bool:
    """Move the mouse one pixel and back: input as far as Windows' idle timer is concerned."""
    items = []
    for dx in (1, -1):
        item = INPUT(type=INPUT_MOUSE)
        item.u.mi = MOUSEINPUT(dx, 0, 0, MOUSEEVENTF_MOVE, 0, 0)
        items.append(item)
    return send_inputs(items)


def key_events(events: list) -> bool:
    """``[(vk, up), ...]`` as one SendInput call."""
    items = []
    for vk, up in events:
        flags = (KEYEVENTF_KEYUP if up else 0) | (KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_KEYS else 0)
        item = INPUT(type=INPUT_KEYBOARD)
        item.u.ki = KEYBDINPUT(vk, w.MapVirtualKeyW(vk, 0), flags, 0, 0)
        items.append(item)
    return send_inputs(items) if items else True


def press_combo(vks: list) -> bool:
    return key_events([(vk, False) for vk in vks] + [(vk, True) for vk in reversed(vks)])


def type_text(text: str, interval: float = 0.02) -> int:
    sent = 0
    for ch in text:
        if ch == "\n":
            ok = press_combo([VK_RETURN])
        else:
            items = []
            raw = ch.encode("utf-16-le")
            for i in range(0, len(raw), 2):
                unit = int.from_bytes(raw[i:i + 2], "little")
                for up in (False, True):
                    item = INPUT(type=INPUT_KEYBOARD)
                    item.u.ki = KEYBDINPUT(0, unit, KEYEVENTF_UNICODE | (KEYEVENTF_KEYUP if up else 0), 0, 0)
                    items.append(item)
            ok = send_inputs(items)
        sent += 1 if ok else 0
        if interval:
            time.sleep(interval)
    return sent


def focus_window(hwnd: int) -> bool:
    """Bring a window to the front the way a person would get it there (Windows guards this)."""
    if not hwnd or not w.IsWindow(hwnd):
        return False
    msg = wintypes.MSG()
    w.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)   # AttachThreadInput needs this thread to have a queue
    if w.IsIconic(hwnd):
        w.ShowWindow(hwnd, 9)   # SW_RESTORE
    if foreground_window() == hwnd:
        return True
    me = w.GetCurrentThreadId()
    fg = foreground_window()
    fg_thread = w.GetWindowThreadProcessId(fg, None) if fg else 0
    attached = bool(fg_thread and fg_thread != me and w.AttachThreadInput(me, fg_thread, True))
    try:
        w.BringWindowToTop(hwnd)
        w.SetForegroundWindow(hwnd)
    finally:
        if attached:
            w.AttachThreadInput(me, fg_thread, False)
    time.sleep(0.05)
    if foreground_window() == hwnd:
        return True
    if w.SwitchToThisWindow:
        w.SwitchToThisWindow(hwnd, True)
        time.sleep(0.15)
        if foreground_window() == hwnd:
            return True
    key_events([(VK_MENU, False), (VK_MENU, True)])   # Windows lets a program take the front after an Alt press
    w.SetForegroundWindow(hwnd)
    time.sleep(0.1)
    return foreground_window() == hwnd


def process_elevated(pid: int) -> Optional[bool]:
    """Does ``pid`` run above this program (as administrator, or as SYSTEM)?  None when it cannot be told."""
    if not pid:
        return None
    process = w.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
    if not process:
        return None
    try:
        h = H()
        if not w.OpenProcessToken(process, 0x0008, ctypes.byref(h)):   # TOKEN_QUERY
            # the token of a process at a higher integrity level cannot be opened: that is the answer
            return True if ctypes.get_last_error() == 5 else None
        try:
            elevated, ret = wintypes.DWORD(), wintypes.DWORD()
            if not w.GetTokenInformation(h, 20, ctypes.byref(elevated), 4, ctypes.byref(ret)):   # TokenElevation
                return None
            return bool(elevated.value)
        finally:
            w.CloseHandle(h)
    finally:
        w.CloseHandle(process)


def front_blocker() -> Optional[str]:
    """Why the front and the input are out of reach, when the window in front is the reason."""
    info = window_info(foreground_window())
    if info.get("pid") and process_elevated(info["pid"]):
        return (f"the window in front ({info.get('exe') or '?'}, {info.get('title') or 'no title'}) runs as "
                "administrator: Windows drops the input of a program that does not and leaves it in front (UIPI); "
                "a person has to click another window")
    return None


def focus_result(hwnd: int) -> dict:
    """``{"focused": bool}`` and, when it failed, why (as far as it can be told) - at least what kept the front."""
    if focus_window(hwnd):
        return {"focused": True}
    why = front_blocker()
    if not why:
        info = window_info(foreground_window())
        why = (f"Windows left {info.get('exe') or 'another window'} ({info.get('title') or 'no title'}) in front; "
               "a person has to click the window once" if info.get("hwnd") else "no window is in front")
    return {"focused": False, "why_not_focused": why}


def input_landed(before: Optional[int], timeout: float = 0.25) -> bool:
    """Has Windows taken input since ``before`` (the last input tick)?  Input it drops (a window in front
    that runs as administrator, a locked screen) leaves the idle timer as it was."""
    if before is None:
        return True
    end = time.monotonic() + timeout
    while True:
        if last_input_tick() != before:
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(0.02)


def own_exe_name() -> str:
    """The program PC Mole sees in front when the simulator's own window is: the built exe, or the Python that
    runs the script."""
    return os.path.basename(sys.executable) or f"{APP_NAME}.exe"


def highest_id(events: list) -> int:
    """The highest number of an id the simulator gave (``f12``, ``b3``, ``s7``) in a timeline, 0 for none."""
    best = 0
    for e in events:
        for key in ("id", "scenario"):
            v = e.get(key)
            if isinstance(v, str) and len(v) > 1 and v[0].isalpha() and v[1:].isascii() and v[1:].isdigit():
                best = max(best, int(v[1:]))
    return best


def jiggle_wait(last: float, every: float, now: float) -> float:
    """Seconds until "activity" makes its next input, ``every`` seconds after the last one (0 or less: now)."""
    return last + every - now


def screen_rect() -> tuple:
    """``(x, y, width, height)`` of all monitors together."""
    return (w.GetSystemMetrics(76), w.GetSystemMetrics(77), w.GetSystemMetrics(78), w.GetSystemMetrics(79))


def screenshot_png(scale: float = 1.0) -> tuple:
    """``(png bytes, width, height)`` of every monitor (what the person sees; black while locked)."""
    x, y, width, height = screen_rect()
    scale = max(0.1, min(1.0, float(scale)))
    tw, th = max(1, int(width * scale)), max(1, int(height * scale))
    screen = w.GetDC(None)
    if not screen:
        raise OSError("no screen to capture (" + win_error() + ")")
    mem = w.CreateCompatibleDC(screen)
    bmp = w.CreateCompatibleBitmap(screen, tw, th)
    old = w.SelectObject(mem, bmp)
    try:
        rop = 0x00CC0020 | 0x40000000   # SRCCOPY | CAPTUREBLT (layered windows too)
        if tw == width and th == height:
            ok = w.BitBlt(mem, 0, 0, width, height, screen, x, y, rop)
        else:
            w.SetStretchBltMode(mem, 4)   # HALFTONE
            w.SetBrushOrgEx(mem, 0, 0, None)
            ok = w.StretchBlt(mem, 0, 0, tw, th, screen, x, y, width, height, rop)
        if not ok:
            raise OSError("the screen could not be copied (" + win_error() + "); is the session locked?")
        info = BITMAPINFO()
        info.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        info.bmiHeader.biWidth, info.bmiHeader.biHeight = tw, -th
        info.bmiHeader.biPlanes, info.bmiHeader.biBitCount = 1, 32
        buf = ctypes.create_string_buffer(tw * th * 4)
        if w.GetDIBits(mem, bmp, 0, th, buf, ctypes.byref(info), 0) != th:
            raise OSError("the pixels could not be read (" + win_error() + ")")
        return png_from_bgra(tw, th, buf.raw), tw, th
    finally:
        w.SelectObject(mem, old)
        w.DeleteObject(bmp)
        w.DeleteDC(mem)
        w.ReleaseDC(None, screen)


def terminate_pid(pid: int, code: int = 1) -> tuple:
    h = w.OpenProcess(0x0001, False, pid)   # PROCESS_TERMINATE
    if not h:
        return False, win_error()
    try:
        ok = w.TerminateProcess(h, code)
        return bool(ok), None if ok else win_error()
    finally:
        w.CloseHandle(h)


def suspend_pid(pid: int, resume: bool = False) -> tuple:
    h = w.OpenProcess(0x0800, False, pid)   # PROCESS_SUSPEND_RESUME
    if not h:
        return False, win_error()
    try:
        status = (w.NtResumeProcess if resume else w.NtSuspendProcess)(h)
        return status == 0, None if status == 0 else f"NTSTATUS 0x{status & 0xFFFFFFFF:08X}"
    finally:
        w.CloseHandle(h)


def process_rights(pid: int) -> dict:
    """Which of these may this account do to ``pid``?  (Only opens a handle; nothing is done to it.)"""
    out = {}
    for label, right in (("terminate", 0x0001), ("suspend", 0x0800), ("write_memory", 0x0020 | 0x0008),
                         ("inject_thread", 0x0002)):
        h = w.OpenProcess(right, False, pid)
        out[label] = bool(h)
        if h:
            w.CloseHandle(h)
    return out


def token_info() -> dict:
    """Is this account an administrator, and which privileges does its token hold?"""
    h = H()
    out: dict = {"admin": False, "elevated": False, "elevation_type": None, "privileges": []}
    if not w.OpenProcessToken(w.GetCurrentProcess(), 0x0008, ctypes.byref(h)):   # TOKEN_QUERY
        out["error"] = win_error()
        return out
    try:
        etype = wintypes.DWORD()
        ret = wintypes.DWORD()
        if w.GetTokenInformation(h, 18, ctypes.byref(etype), 4, ctypes.byref(ret)):   # TokenElevationType
            out["elevation_type"] = {1: "default", 2: "full (elevated)", 3: "limited (an administrator under UAC)"}.get(
                etype.value, etype.value)
        elevated = wintypes.DWORD()
        if w.GetTokenInformation(h, 20, ctypes.byref(elevated), 4, ctypes.byref(ret)):   # TokenElevation
            out["elevated"] = bool(elevated.value)
        size = wintypes.DWORD()
        w.GetTokenInformation(h, 3, None, 0, ctypes.byref(size))   # TokenPrivileges
        if size.value:
            buf = ctypes.create_string_buffer(size.value)
            if w.GetTokenInformation(h, 3, buf, size, ctypes.byref(size)):
                count = struct.unpack_from("<I", buf.raw, 0)[0]
                for i in range(count):
                    low, high, attrs = struct.unpack_from("<IiI", buf.raw, 4 + 12 * i)
                    luid = LUID(low, high)
                    name = ctypes.create_unicode_buffer(128)
                    n = wintypes.DWORD(128)
                    if w.LookupPrivilegeNameW(None, ctypes.byref(luid), name, ctypes.byref(n)):
                        out["privileges"].append(name.value + ("" if attrs & 0x3 else " (disabled)"))
    finally:
        w.CloseHandle(h)
    out["admin"] = bool(etype.value in (2, 3) or w.IsUserAnAdmin())
    return out


SERVICE_RIGHTS = {"stop": 0x0020, "pause": 0x0040, "change_config": 0x0002, "delete": 0x10000,
                  "write_dac": 0x40000, "write_owner": 0x80000, "start": 0x0010}


def service_probe(name: str = SERVICE_NAME) -> dict:
    """What this account may do to the service (handles are only opened, never used)."""
    scm = w.OpenSCManagerW(None, None, 0x0001)   # SC_MANAGER_CONNECT
    if not scm:
        return {"installed": None, "error": "service manager: " + win_error()}
    try:
        h = w.OpenServiceW(scm, name, 0x0004 | 0x0001)   # QUERY_STATUS | QUERY_CONFIG
        if not h:
            code = ctypes.get_last_error()
            return {"installed": False if code == 1060 else None, "error": win_error(code)}
        out: dict = {"installed": True}
        try:
            status = SERVICE_STATUS_PROCESS()
            needed = wintypes.DWORD()
            if w.QueryServiceStatusEx(h, 0, ctypes.byref(status), ctypes.sizeof(status), ctypes.byref(needed)):
                out["state"] = {1: "stopped", 2: "starting", 3: "stopping", 4: "running", 5: "continuing",
                                6: "pausing", 7: "paused"}.get(status.dwCurrentState, status.dwCurrentState)
                out["pid"] = int(status.dwProcessId)
            w.QueryServiceConfigW(h, None, 0, ctypes.byref(needed))
            if needed.value:
                buf = ctypes.create_string_buffer(needed.value)
                if w.QueryServiceConfigW(h, buf, needed, ctypes.byref(needed)):
                    cfg = ctypes.cast(buf, ctypes.POINTER(QUERY_SERVICE_CONFIGW)).contents
                    out["command"] = cfg.lpBinaryPathName
                    out["runs_as"] = cfg.lpServiceStartName
                    out["start"] = {2: "automatic", 3: "manual", 4: "disabled"}.get(cfg.dwStartType, cfg.dwStartType)
        finally:
            w.CloseServiceHandle(h)
        rights = {}
        for label, right in SERVICE_RIGHTS.items():
            hh = w.OpenServiceW(scm, name, right)
            rights[label] = bool(hh)
            if hh:
                w.CloseServiceHandle(hh)
        out["rights"] = rights
        return out
    finally:
        w.CloseServiceHandle(scm)


def command_exe(command: str) -> str:
    """The program of a service command line (``"C:\\x\\pcmole.exe" service`` -> ``C:\\x\\pcmole.exe``)."""
    c = (command or "").strip()
    if c.startswith('"'):
        return c[1:].split('"', 1)[0]
    low = c.lower()
    i = low.find(".exe")
    return c[:i + 4] if i >= 0 else c.split(" ", 1)[0]


def tcp_rows() -> list:
    """Every IPv4 TCP connection: ``(local ip, local port, remote ip, remote port, pid)``.
    (Windows tells any user which process owns a connection, as ``netstat -ano`` does.)"""
    size = wintypes.DWORD(0)
    for _ in range(5):
        buf = ctypes.create_string_buffer(max(size.value, 4))
        rc = w.GetExtendedTcpTable(buf, ctypes.byref(size), False, 2, 4, 0)   # AF_INET, OWNER_PID_CONNECTIONS
        if rc == 0:
            break
        if rc != 122:   # ERROR_INSUFFICIENT_BUFFER: the table grew, try again
            return []
    else:
        return []
    raw = buf.raw
    count = struct.unpack_from("<I", raw, 0)[0]
    rows = []
    for i in range(count):
        _state, laddr, lport, raddr, rport, pid = struct.unpack_from("<6I", raw, 4 + 24 * i)
        rows.append((socket.inet_ntoa(struct.pack("<I", laddr)), struct.unpack(">H", struct.pack("<H", lport & 0xFFFF))[0],
                     socket.inet_ntoa(struct.pack("<I", raddr)), struct.unpack(">H", struct.pack("<H", rport & 0xFFFF))[0],
                     pid))
    return rows


def service_pid(name: str = SERVICE_NAME) -> Optional[int]:
    """The pid of a running service (any user may ask), or None."""
    scm = w.OpenSCManagerW(None, None, 0x0001)
    if not scm:
        return None
    try:
        h = w.OpenServiceW(scm, name, 0x0004)   # SERVICE_QUERY_STATUS
        if not h:
            return None
        try:
            status = SERVICE_STATUS_PROCESS()
            needed = wintypes.DWORD()
            if w.QueryServiceStatusEx(h, 0, ctypes.byref(status), ctypes.sizeof(status), ctypes.byref(needed)) \
                    and status.dwCurrentState == 4 and status.dwProcessId:
                return int(status.dwProcessId)
            return None
        finally:
            w.CloseServiceHandle(h)
    finally:
        w.CloseServiceHandle(scm)


class RelayTrust:
    """Is a connection from PC Mole's relay?  Only if Windows says the PC Mole service process owns
    it: a program of the user cannot be that process, so the relay needs no token (and the admin
    token PC Mole checked never reaches this session).  ``extra_pids`` is for a PC Mole started by
    hand (``pcmole run``) while developing."""

    def __init__(self, enabled: bool = True, extra_pids: tuple = ()):
        self.enabled = enabled
        self.extra = {int(p) for p in extra_pids if p}
        self._pid: Optional[int] = None
        self._checked = -1e9

    def pids(self, fresh: bool = False) -> set:
        now = time.monotonic()
        if fresh or now - self._checked > 10:
            self._pid, self._checked = service_pid(SERVICE_NAME), now
        return ({self._pid} if self._pid else set()) | self.extra

    def __call__(self, client_ip: str, client_port: int, server_port: int) -> bool:
        if not self.enabled or not IS_WIN or client_ip != "127.0.0.1":
            return False
        owner = tcp_owner(tcp_rows(), ("127.0.0.1", int(client_port)), ("127.0.0.1", int(server_port)))
        if owner is None:
            return False
        if owner in self.pids():
            return True
        return owner in self.pids(fresh=True)   # the service may have been restarted


def can_read(path: str) -> Optional[bool]:
    try:
        with open(path, "rb") as fh:
            fh.read(1)
        return True
    except FileNotFoundError:
        return None
    except OSError:
        return False


def can_create_in(folder: str) -> Optional[bool]:
    """Can this account create a file in ``folder``?  (The probe file is removed again.)"""
    if not folder or not os.path.isdir(folder):
        return None
    probe = os.path.join(folder, f"usersim-probe-{secrets.token_hex(4)}.tmp")
    try:
        fd = os.open(probe, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except OSError:
        return False
    os.close(fd)
    try:
        os.remove(probe)
    except OSError:
        pass
    return True


def browser_exe(kind: str) -> Optional[str]:
    """Where a browser is installed (App Paths), or None."""
    if kind not in BROWSERS:
        return kind if os.path.isfile(kind) else None
    exe = BROWSERS[kind][0]
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            path = winreg.QueryValue(root, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe}")
        except OSError:
            continue
        path = path.strip().strip('"')
        if path and os.path.isfile(path):
            return path
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        guess = {"edge": r"Microsoft\Edge\Application\msedge.exe", "chrome": r"Google\Chrome\Application\chrome.exe",
                 "firefox": r"Mozilla Firefox\firefox.exe"}.get(kind)
        if base and guess and os.path.isfile(os.path.join(base, guess)):
            return os.path.join(base, guess)
    return None


def default_browser() -> Optional[str]:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice") as k:
            return browser_for_progid(winreg.QueryValueEx(k, "ProgId")[0])
    except OSError:
        return None


def my_session() -> int:
    return session_of(os.getpid()) or 0 if IS_WIN else 0


def _wts_text(session_id: int, what: int) -> Optional[str]:
    buf, size = ctypes.c_void_p(), wintypes.DWORD()
    if not w.WTSQuerySessionInformationW(None, session_id, what, ctypes.byref(buf), ctypes.byref(size)):
        return None
    try:
        return ctypes.wstring_at(buf.value) if buf.value else ""
    finally:
        w.WTSFreeMemory(buf)


def windows_sessions() -> list:
    """The logon sessions as Windows lists them to this account (what ``query session`` shows):
    ``{"id", "station", "state", "user"}``; ``user`` is None where Windows does not tell this account."""
    if not IS_WIN:
        return []
    rows, count = ctypes.POINTER(WTS_SESSION_INFOW)(), wintypes.DWORD()
    if not w.WTSEnumerateSessionsW(None, 0, 1, ctypes.byref(rows), ctypes.byref(count)):
        return []
    try:
        out = []
        for i in range(count.value):
            row = rows[i]
            sid = int(row.SessionId)
            out.append({"id": sid, "station": row.pWinStationName or "", "state": WTS_STATES.get(row.State, str(row.State)),
                        "user": _wts_text(sid, 5)})   # WTSUserName
        return out
    finally:
        w.WTSFreeMemory(rows)


def hydra_signs() -> dict:
    """What says that Hydra Multi-Seat is on, as PC Mole looks for it: its flag file in the
    Windows folder, or its running service."""
    flag = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), HYDRA_FLAG)
    service = service_probe(HYDRA_SERVICE) if IS_WIN else {"installed": None}
    return {"flag": os.path.exists(flag), "flag_path": flag, "service_installed": service.get("installed"),
            "service_state": service.get("state"), "on": os.path.exists(flag) or service.get("state") == "running"}


class NotificationWatcher:
    """New toast notifications of this user, read from Windows' notification database.

    Tray balloons (how PC Mole's agent warns) are turned into toasts by Windows and
    land there too, as ``NotifyIconGeneratedAumid_...``; they are deleted again a few
    seconds after the banner went away, so this is polled every second."""

    def __init__(self, path: Optional[str] = None):
        local = os.environ.get("LOCALAPPDATA", "")
        self.path = path or os.path.join(local, "Microsoft", "Windows", "Notifications", "wpndatabase.db")
        self.seen: Optional[set] = None   # ids already reported (the table is small: what the action centre holds)
        self.error: Optional[str] = None

    @property
    def last_id(self) -> int:
        return max(self.seen) if self.seen else 0

    def poll(self) -> list:
        if not os.path.exists(self.path):
            self.error = "no notification database"
            return []
        try:
            con = sqlite3.connect(Path(self.path).as_uri() + "?mode=ro", uri=True, timeout=1)
            try:
                ids = {int(r[0]) for r in con.execute("SELECT Id FROM Notification")}
                if self.seen is None:
                    self.seen = ids
                    self.error = None
                    return []
                new = sorted(ids - self.seen)
                rows = []
                if new:
                    marks = ",".join("?" * len(new))
                    rows = con.execute(
                        "SELECT n.Id, h.PrimaryId, n.Type, n.Payload, n.ArrivalTime FROM Notification n "
                        f"LEFT JOIN NotificationHandler h ON h.RecordId = n.HandlerId WHERE n.Id IN ({marks}) "
                        "ORDER BY n.Id", new).fetchall()
            finally:
                con.close()
        except sqlite3.Error as exc:
            self.error = f"notification database: {exc}"
            return []
        self.error = None
        if len(self.seen) > 5000:
            self.seen = set(sorted(self.seen)[-2000:])
        out = []
        for nid, app, kind, payload, arrival in rows:
            self.seen.add(int(nid))
            if kind and kind != "toast":
                continue
            lines = toast_text(payload)
            out.append({"id": int(nid), "app": app or "", "tray_balloon": str(app or "").startswith("NotifyIconGeneratedAumid"),
                        "title": lines[0] if lines else "", "text": "\n".join(lines[1:]),
                        "arrived": fmt_time(filetime_to_epoch(arrival)) if filetime_to_epoch(arrival) else None})
        return out


# =============================================================================================
# PC Mole's local API
# =============================================================================================

class PcmoleClient:
    """PC Mole's local REST API on this PC (self-signed HTTPS is accepted: it is a test tool)."""

    def __init__(self, url: Optional[str] = None, token: Optional[str] = None, timeout: float = 10.0):
        self.url = url.rstrip("/") if url else None
        self.token = token or None
        self.timeout = timeout
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                                   urllib.request.HTTPSHandler(context=ctx))

    def raw(self, method: str, url: str, body: Any = None, token: Optional[str] = None,
            timeout: Optional[float] = None, text_limit: int = 4000) -> tuple:
        """``(status, parsed body)``; status 0 when nothing answered.  A body that is no JSON
        comes back as text, its first ``text_limit`` characters."""
        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, method=method.upper(), headers=headers)
        try:
            with self._opener.open(req, timeout=timeout or self.timeout) as resp:
                status, raw = resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            status, raw = exc.code, exc.read()
        except (urllib.error.URLError, OSError, ValueError) as exc:
            reason = getattr(exc, "reason", exc)
            return 0, f"{type(exc).__name__}: {reason}"
        try:
            return status, json.loads(raw.decode("utf-8"))
        except ValueError:
            return status, raw.decode("utf-8", "replace")[:text_limit]

    def base(self) -> Optional[str]:
        if self.url:
            return self.url
        for url in PCMOLE_URLS:
            status, _ = self.raw("GET", url + "/api/health", timeout=3)
            if status:
                self.url = url
                return url
        return None

    def request(self, method: str, path: str, body: Any = None, auth: bool = True,
                timeout: Optional[float] = None, text_limit: int = 4000) -> tuple:
        base = self.base()
        if not base:
            return 0, "PC Mole's API does not answer on this PC (127.0.0.1:47392)"
        return self.raw(method, base + path, body, self.token if auth else None, timeout, text_limit)


class StateSocket:
    """PC Mole's WebSocket (``/api/ws``) as far as a scenario needs it: it reads what is pushed.
    With ``delta`` it asks for changes only, as the Home Assistant integration does."""

    def __init__(self, base: str, token: Optional[str] = None, delta: bool = True, timeout: float = 10.0):
        u = urllib.parse.urlsplit(base)
        host = u.hostname or "127.0.0.1"
        port = u.port or (443 if u.scheme == "https" else 80)
        sock: Any = socket.create_connection((host, port), timeout=timeout)
        if u.scheme == "https":
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            sock = ctx.wrap_socket(sock, server_hostname=host)
        self.sock = sock
        self._buffer = b""
        self._parts: list = []
        key = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
        lines = [f"GET /api/ws{'?delta=1' if delta else ''} HTTP/1.1", f"Host: {host}:{port}", "Upgrade: websocket",
                 "Connection: Upgrade", f"Sec-WebSocket-Key: {key}", "Sec-WebSocket-Version: 13"]
        if token:
            lines.append(f"Authorization: Bearer {token}")
        try:
            sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("ascii"))
            head = b""
            while b"\r\n\r\n" not in head:
                chunk = sock.recv(4096)
                if not chunk:
                    raise ValueError("PC Mole closed the connection instead of opening the WebSocket")
                head += chunk
                if len(head) > 65536:
                    raise ValueError("no end of the answer's header")
            head, self._buffer = head.split(b"\r\n\r\n", 1)
            text = head.decode("latin-1")
            status = text.split("\r\n", 1)[0]
            if " 101 " not in status + " ":
                raise ValueError(f"no WebSocket: {status}")
            if ws_accept(key).lower() not in text.lower():
                raise ValueError("the answer does not belong to this request (Sec-WebSocket-Accept)")
        except Exception:
            self.close()
            raise

    def read(self, timeout: float = 5.0) -> Any:
        """The next message (parsed JSON); None when none came within ``timeout``.
        ``ConnectionError`` when PC Mole closed the connection."""
        deadline = time.monotonic() + timeout
        while True:
            frame = ws_parse(self._buffer)
            if frame is not None:
                fin, opcode, payload, used = frame
                self._buffer = self._buffer[used:]
                if opcode == 0x8:
                    code = struct.unpack(">H", payload[:2])[0] if len(payload) >= 2 else None
                    raise ConnectionError(f"PC Mole closed the WebSocket (code {code})")
                if opcode == 0x9:
                    self.sock.sendall(ws_frame(0xA, payload))
                    continue
                if opcode in (0x0, 0x1, 0x2):
                    self._parts.append(payload)
                    if fin:
                        data, self._parts = b"".join(self._parts), []
                        try:
                            return json.loads(data.decode("utf-8"))
                        except ValueError:
                            return data.decode("utf-8", "replace")
                continue
            left = deadline - time.monotonic()
            if left <= 0:
                return None
            self.sock.settimeout(max(0.05, left))
            try:
                chunk = self.sock.recv(65536)
            except (socket.timeout, ssl.SSLWantReadError):
                return None
            except OSError as exc:
                raise ConnectionError(f"the WebSocket broke: {exc}")
            if not chunk:
                raise ConnectionError("PC Mole closed the connection")
            self._buffer += chunk

    def close(self) -> None:
        try:
            self.sock.sendall(ws_frame(0x8, struct.pack(">H", 1000)))
        except Exception:  # noqa: BLE001
            pass
        try:
            self.sock.close()
        except Exception:  # noqa: BLE001
            pass


# =============================================================================================
# Stand-in program ("fake app")
# =============================================================================================

_FAKE_COLOURS = (0x00543A1E, 0x002E5B1F, 0x005A2D5E, 0x00203E6B, 0x005C4A12, 0x00404040, 0x00264F7A)


def fakeapp_main(argv: list) -> int:
    """A window with a title, running under whatever name this executable was copied to."""
    parser = argparse.ArgumentParser(prog=f"{APP_NAME} fakeapp")
    parser.add_argument("--title", default="")
    parser.add_argument("--events", default="")
    parser.add_argument("--fullscreen", action="store_true")
    parser.add_argument("--topmost", action="store_true")
    parser.add_argument("--background", action="store_true", help="minimized, never takes the front")
    parser.add_argument("--audio", action="store_true")
    parser.add_argument("--volume", type=float, default=0.05)
    parser.add_argument("--freq", type=float, default=440.0)
    parser.add_argument("--ignore-close", action="store_true")
    parser.add_argument("--lifetime", type=int, default=6 * 3600)
    args = parser.parse_args(argv)
    _need_windows()
    set_dpi_aware()
    exe = os.path.basename(sys.executable)
    keys_logged = [0]

    def log(event: str, **fields: Any) -> None:
        if not args.events:
            return
        try:
            with open(args.events, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"t": round(time.time(), 3), "event": event, **fields}) + "\n")
        except OSError:
            pass

    title = args.title or os.path.splitext(exe)[0]
    colour = _FAKE_COLOURS[sum(exe.lower().encode()) % len(_FAKE_COLOURS)]
    brush = w.CreateSolidBrush(colour)
    font = w.CreateFontW(-30, 0, 0, 0, 600, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")
    started = datetime.now().strftime("%H:%M:%S")

    def wndproc(hwnd: Any, msg: int, wparam: int, lparam: int) -> int:
        try:
            if msg == WM_PAINT:
                ps = PAINTSTRUCT()
                hdc = w.BeginPaint(hwnd, ctypes.byref(ps))
                rc = wintypes.RECT()
                w.GetClientRect(hwnd, ctypes.byref(rc))
                w.FillRect(hdc, ctypes.byref(rc), brush)
                w.SetBkMode(hdc, 1)
                w.SetTextColor(hdc, 0x00FFFFFF)
                old = w.SelectObject(hdc, font)
                rc.top += max(20, (rc.bottom - rc.top) // 4)
                text = (f"{exe}\n{window_title(int(hwnd))}\n\nPC Mole user simulator - stand-in program\n"
                        f"pid {os.getpid()}, started {started}")
                w.DrawTextW(hdc, text, -1, ctypes.byref(rc), 0x1 | 0x10)   # DT_CENTER | DT_WORDBREAK
                w.SelectObject(hdc, old)
                w.EndPaint(hwnd, ctypes.byref(ps))
                return 0
            if msg == WM_ERASEBKGND:
                return 1
            if msg in (WM_KEYDOWN, WM_SYSKEYDOWN):
                if not 0x7C <= wparam <= 0x87 and keys_logged[0] < 300:   # F13-F24: the simulator's own "input"
                    keys_logged[0] += 1
                    log("key", vk=int(wparam), ctrl=w.GetKeyState(VK_CONTROL) < 0, shift=w.GetKeyState(VK_SHIFT) < 0,
                        alt=msg == WM_SYSKEYDOWN or w.GetKeyState(VK_MENU) < 0,
                        ctrl_w=int(wparam) == 0x57 and w.GetKeyState(VK_CONTROL) < 0)
                return 0
            if msg == WM_CLOSE:
                log("wm_close", ignored=args.ignore_close)
                if not args.ignore_close:
                    w.DestroyWindow(hwnd)
                return 0
            if msg == WM_TIMER:
                log("lifetime_over")
                w.DestroyWindow(hwnd)
                return 0
            if msg == WM_QUERYENDSESSION:
                log("queryendsession", logoff=bool(lparam & ENDSESSION_LOGOFF))
                return 1
            if msg == WM_ENDSESSION:
                log("endsession", ending=bool(wparam))
                return 0
            if msg == WM_DESTROY:
                w.PostQuitMessage(0)
                return 0
        except Exception:  # noqa: BLE001 - a window procedure must not raise
            pass
        return w.DefWindowProcW(hwnd, msg, wparam, lparam)

    proc = WNDPROC(wndproc)
    hinst = w.GetModuleHandleW(None)
    wc = WNDCLASSEXW()
    wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
    wc.style = 0x0003   # CS_HREDRAW | CS_VREDRAW
    wc.lpfnWndProc = proc
    wc.hInstance = hinst
    wc.hCursor = w.LoadCursorW(None, ctypes.c_void_p(32512))
    wc.lpszClassName = "PcmoleUserSimProgram"
    w.RegisterClassExW(ctypes.byref(wc))
    ex_style = 0x00000008 if args.topmost else 0   # WS_EX_TOPMOST
    if args.fullscreen:
        style = 0x80000000 | 0x10000000   # WS_POPUP | WS_VISIBLE
        x, y, cx, cy = 0, 0, w.GetSystemMetrics(0), w.GetSystemMetrics(1)
    else:
        style = 0x00CF0000 | (0 if args.background else 0x10000000)   # WS_OVERLAPPEDWINDOW (| WS_VISIBLE)
        cx, cy = 760, 440
        x = max(0, (w.GetSystemMetrics(0) - cx) // 2 + (os.getpid() % 7) * 24)
        y = max(0, (w.GetSystemMetrics(1) - cy) // 3 + (os.getpid() % 5) * 24)
    hwnd = w.CreateWindowExW(ex_style, wc.lpszClassName, title, style, x, y, cx, cy, None, None, hinst, None)
    if not hwnd:
        log("error", error="window: " + win_error())
        return 3
    if args.fullscreen:   # cover the monitor the window is on, exactly (how full screen is recognised)
        mon = w.MonitorFromWindow(hwnd, 2)
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(mi)
        if mon and w.GetMonitorInfoW(mon, ctypes.byref(mi)):
            r = mi.rcMonitor
            w.SetWindowPos(hwnd, None, r.left, r.top, r.right - r.left, r.bottom - r.top, 0x0040)   # SWP_SHOWWINDOW
    if args.background:
        w.ShowWindow(hwnd, 7)   # SW_SHOWMINNOACTIVE
    else:
        w.ShowWindow(hwnd, 5)
        w.SetForegroundWindow(hwnd)
    w.SetTimer(hwnd, 1, max(10, min(args.lifetime, 2_000_000)) * 1000, None)
    if args.audio:
        try:
            import winsound

            wav = os.path.join(os.environ.get("TEMP", "."), f"{APP_NAME}-tone-{int(args.freq)}-{int(args.volume * 1000)}.wav")
            if not os.path.exists(wav):
                with open(wav, "wb") as fh:
                    fh.write(tone_wav(2.0, args.freq, args.volume))
            winsound.PlaySound(wav, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_LOOP | winsound.SND_NODEFAULT)
        except Exception as exc:  # noqa: BLE001
            log("error", error=f"audio: {exc}")
    log("ready", pid=os.getpid(), hwnd=int(hwnd), exe=sys.executable)
    msg = wintypes.MSG()
    while w.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        w.TranslateMessage(ctypes.byref(msg))
        w.DispatchMessageW(ctypes.byref(msg))
    log("exit")
    return 0


# =============================================================================================
# The simulator
# =============================================================================================

@dataclass
class Options:
    state_dir: str
    port: int = DEFAULT_PORT
    bind: str = "0.0.0.0"
    token: str = ""
    allow: list = field(default_factory=list)
    pcmole_url: Optional[str] = None
    pcmole_token: Optional[str] = None
    agent_name: str = AGENT_EXE
    poll: float = 0.5
    max_hours: float = 12.0
    cleanup: bool = True


@dataclass
class Tracked:
    """Something the simulator started: a stand-in program, a real program or a browser window."""
    id: str
    kind: str            # fake | launch | browser
    name: str            # program name
    started: float
    title: str = ""
    pid: int = 0         # the process the window belongs to
    hwnd: int = 0
    popen: Any = None
    events_path: str = ""
    events_pos: int = 0
    exit_code: Optional[int] = None
    ended: Optional[float] = None
    window_closed: Optional[float] = None
    closing: bool = False
    meta: dict = field(default_factory=dict)

    @property
    def alive(self) -> bool:
        # a browser window, or a program whose window belongs to another process than the one started
        # (Windows 11's notepad.exe hands over to the Store app and exits): the window is what counts
        if self.hwnd and (self.kind == "browser" or self.popen is None
                          or (self.kind == "launch" and self.pid != self.popen.pid)):
            return self.window_closed is None
        return self.ended is None

    def to_dict(self) -> dict:
        now = time.time()
        return {"id": self.id, "kind": self.kind, "name": self.name, "pid": self.pid, "hwnd": self.hwnd,
                "title": self.title, "alive": self.alive, "started": fmt_time(self.started),
                "age_s": round(now - self.started, 1), "exit_code": self.exit_code,
                "ended": exit_meaning(self.exit_code) if self.ended else None,
                "ended_after_s": round(self.ended - self.started, 1) if self.ended else None,
                "window_closed_after_s": round(self.window_closed - self.started, 1) if self.window_closed else None,
                "closed_by_simulator": self.closing, **self.meta}


ACTIONS: dict = {}     # name -> (function, help, logged)
SCENARIOS: dict = {}   # name -> (function, help)


def action(name: str, logged: bool = True) -> Callable:
    def deco(fn: Callable) -> Callable:
        ACTIONS[name] = (fn, " ".join((fn.__doc__ or "").split()), logged)
        return fn
    return deco


def scenario(name: str) -> Callable:
    def deco(fn: Callable) -> Callable:
        SCENARIOS[name] = (fn, " ".join((fn.__doc__ or "").split()))
        return fn
    return deco


def _num(p: dict, key: str, default: float, lo: Optional[float] = None, hi: Optional[float] = None) -> float:
    value = p.get(key, default)
    try:
        value = float(value)
    except (TypeError, ValueError):
        raise UsageError(f"{key} must be a number, not {value!r}")
    if math.isnan(value):
        raise UsageError(f"{key} must be a number")
    if lo is not None:
        value = max(lo, value)
    if hi is not None:
        value = min(hi, value)
    return value


def _bool(p: dict, key: str, default: bool) -> bool:
    value = p.get(key, default)
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _str(p: dict, key: str, default: Optional[str] = None, required: bool = False) -> Optional[str]:
    value = p.get(key)
    if value is None or value == "":
        if required:
            raise UsageError(f"{key} is required")
        return default
    return str(value)


class ScenarioRun:
    def __init__(self, sim: "Simulator", sid: str, name: str, params: dict):
        self.sim, self.id, self.name, self.params = sim, sid, name, params
        self.started = time.time()
        self.finished: Optional[float] = None
        self.state = "running"
        self.checks: list = []
        self.notes: list = []
        self.data: dict = {}
        self.items: list = []
        self.error: Optional[str] = None
        self.trace: Optional[str] = None
        self.cancel_event = threading.Event()
        self.done = threading.Event()

    def check(self, name: str, ok: Optional[bool], detail: Any = "", severity: str = "error") -> bool:
        result = "skip" if ok is None else "pass" if ok else ("FAIL" if severity == "error" else "warn")
        entry = {"check": name, "result": result, "detail": str(detail)[:3000]}
        self.checks.append(entry)
        self.sim.events.add("scenario_check", scenario=self.id, **entry)
        return bool(ok)

    def note(self, text: str) -> None:
        self.notes.append(str(text))
        self.sim.events.add("scenario_note", scenario=self.id, note=str(text)[:2000])

    def sleep(self, seconds: float) -> None:
        if self.cancel_event.wait(max(0.0, seconds)):
            raise Cancelled()

    def do(self, name: str, params: Optional[dict] = None) -> dict:
        if self.cancel_event.is_set():
            raise Cancelled()
        result = self.sim.do(name, params or {})
        if name in ("fake_app", "launch", "open_url") and result.get("id"):
            self.items.append(result["id"])
        return result

    def summary(self) -> dict:
        out = {"pass": 0, "FAIL": 0, "warn": 0, "skip": 0}
        for c in self.checks:
            out[c["result"]] = out.get(c["result"], 0) + 1
        return out

    def to_dict(self) -> dict:
        end = self.finished or time.time()
        return {"id": self.id, "scenario": self.name, "params": redact(self.params), "state": self.state,
                "started": fmt_time(self.started), "duration_s": round(end - self.started, 1),
                "summary": self.summary(), "checks": self.checks, "notes": self.notes, "data": self.data,
                "error": self.error, "trace": self.trace}


class Simulator:
    def __init__(self, opts: Options):
        _need_windows()
        self.opts = opts
        self.started = time.time()
        self.dir = opts.state_dir
        for sub in ("", "apps", "fake", "shots"):
            os.makedirs(os.path.join(self.dir, sub), exist_ok=True)
        self.events = EventLog(os.path.join(self.dir, "events.jsonl"))
        self.lock = threading.RLock()
        self.tracked: dict = {}
        # the timeline goes on across runs: new ids go on after its highest, so that an id names one thing only
        self._counter = highest_id(self.events.query(0))
        self.stop_event = threading.Event()
        self.pid = os.getpid()
        self.session_id = my_session()
        self.user = user_name()
        self.host = socket.gethostname()
        self.port = opts.port
        self.pcmole = PcmoleClient(opts.pcmole_url, opts.pcmole_token)
        self.agent_name = opts.agent_name
        self.agent_pids: set = set()
        self.jiggle: Optional[dict] = None
        self._jiggle_wake = threading.Event()
        self._nudged_at = float("-inf")   # monotonic time of the last input "activity" made
        self.input_ok: Optional[bool] = None
        self.held: dict = {}            # vk -> (key name, release at monotonic)
        self.session_locked: Optional[bool] = None
        self.display: Optional[str] = None
        self.notifications = NotificationWatcher()
        self._dialogs: dict = {}
        self._fg = (0, "")
        self._tz_original: Optional[str] = None
        self._audio_timer: Optional[threading.Timer] = None
        self.audio_playing = False
        self.scenarios: dict = {}
        self._session_hwnd = 0
        self._session_proc = None
        self._errors: dict = {}
        self._me_key: Optional[str] = None
        self._input_tick: Optional[int] = None
        self._human_count = 0
        self._human_span: Optional[tuple] = None   # (first, last) wall time of the input not reported yet
        self._human_lock = threading.Lock()
        self._human_reported = -1e9
        # called as Windows ends the session (WM_ENDSESSION) with {"logoff": bool}: the last chance of a
        # scenario the sign-out ends (sign_in_hours) to record what it saw and to put back what it changed
        self.session_end_hooks: list = []

    # -- life cycle --------------------------------------------------------------------------
    def start(self) -> None:
        self.events.add("started", app=APP_NAME, version=VERSION, user=self.user, host=self.host,
                        session=self.session_id, pid=self.pid, exe=sys.executable, frozen=FROZEN, port=self.port,
                        previous_run=self.events.previous)
        self._check_agent()
        for target, name in ((self._observe_loop, "observe"), (self._jiggle_loop, "input"),
                             (self._session_window, "session"), (self._key_loop, "keys")):
            threading.Thread(target=target, name=f"usersim-{name}", daemon=True).start()
        self._finish_sign_in_hours_soon()

    def _finish_sign_in_hours_soon(self) -> None:
        """An earlier sign_in_hours run left something to do (SIGN_IN_FILE): do it in the background."""
        if os.path.exists(os.path.join(self.dir, SIGN_IN_FILE)):
            threading.Thread(target=self._guard, args=("sign-in hours", self.finish_sign_in_hours),
                             name="usersim-sign-in-hours", daemon=True).start()

    def finish_sign_in_hours(self, pin: Any = None) -> Optional[dict]:
        """A sign_in_hours run the sign-out ended (SIGN_IN_FILE): put the sign-in hours back when that did
        not happen as the session ended, and record what PC Mole's event log says about the sign-out
        (``sign_in_hours_result``).  Needs a PC Mole token; the file stays until the hours are back."""
        with _SIGN_IN_LOCK:
            return self._finish_sign_in_hours(pin)

    def _finish_sign_in_hours(self, pin: Any) -> Optional[dict]:
        path = os.path.join(self.dir, SIGN_IN_FILE)
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            self.events.add("error", where="sign-in hours", error=f"{SIGN_IN_FILE}: {exc}")
            return None
        user = str(data.get("user") or "") if isinstance(data, dict) else ""
        if not user:
            _remove(path)
            return None
        if not self.pcmole.token:
            self.events.add("sign_in_hours_pending", user=user, note="the sign-in hours a sign_in_hours run set are "
                            "put back once the simulator has a PC Mole token (configure pcmole_token=...)")
            return {"restored": False, "detail": "no PC Mole token"}
        if not data.get("restored"):
            body = {"action": "set_sign_in_hours", "user": user}
            if data.get("restore") is not None:
                body["hours"] = data["restore"]
            ok, text, _answer = _command(self, body, pin)
            if not ok:
                self.events.add("sign_in_hours_restore_failed", user=user, detail=text, note=(
                    "the closed minutes are left on that day of the week: sign_in_hours_finish pin=<parent PIN>, "
                    "or pcmole.clear_overrides in Home Assistant"))
                return {"restored": False, "detail": text}
            self.events.add("sign_in_hours_restored", user=user, hours=data.get("restore") or "config.yaml's")
        since = float(data.get("set_at") or 0)
        status, evs = _pcmole_events_since(self, since, user)
        verdict = sign_in_verdict(evs, since) if status == 200 else None
        self.events.add("sign_in_hours_result", scenario=data.get("scenario"), user=user, ended=data.get("ended"),
                        pcmole=verdict if verdict is not None else f"PC Mole's event log: HTTP {status}",
                        note="how the run's session ended, and what PC Mole logged: signed_out is a log off for "
                             "the sign-in hours, locked a lock for them instead")
        _remove(path)
        return {"restored": True, "pcmole": verdict}

    def stop(self, reason: str = "asked to stop") -> None:
        if self.stop_event.is_set():
            return
        self.stop_event.set()
        self._jiggle_wake.set()
        for run in list(self.scenarios.values()):
            run.cancel_event.set()
        self._release_all_keys()
        self._stop_audio()
        if self._tz_original:
            try:
                self._tz_set(self._tz_original)
            except Exception:  # noqa: BLE001
                pass
        if self.opts.cleanup:
            for t in list(self.tracked.values()):
                if t.alive:
                    try:
                        self._close(t, "close", 3.0)
                    except Exception:  # noqa: BLE001
                        pass
        if self._session_hwnd:
            w.PostMessageW(self._session_hwnd, WM_CLOSE, 0, 0)
        self.events.add("stopped", reason=reason)
        self.events.close()

    def _new_id(self, prefix: str) -> str:
        with self.lock:
            self._counter += 1
            return f"{prefix}{self._counter}"

    # -- dispatch ----------------------------------------------------------------------------
    def do(self, name: str, params: Optional[dict] = None) -> dict:
        params = dict(params or {})
        params.pop("action", None)
        entry = ACTIONS.get(name)
        if not entry:
            return {"ok": False, "error": f"unknown action {name!r}", "actions": sorted(ACTIONS)}
        fn, _help, logged = entry
        seq_before = self.events.seq
        if logged:
            self.events.add("action", action=name, params=redact(params))
        try:
            result = fn(self, params) or {}
        except UsageError as exc:
            result = {"ok": False, "error": str(exc)}
        except Exception as exc:  # noqa: BLE001
            result = {"ok": False, "error": f"{type(exc).__name__}: {exc}", "trace": traceback.format_exc(limit=6)}
        result.setdefault("ok", True)
        if logged and not result["ok"]:
            self.events.add("action_failed", action=name, error=result.get("error"))
        result["action"] = name
        result["seq_before"] = seq_before
        result["seq"] = self.events.seq
        return result

    # -- observers ---------------------------------------------------------------------------
    def _guard(self, what: str, fn: Callable) -> None:
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            now = time.monotonic()
            if now - self._errors.get(what, -1e9) > 60:
                self._errors[what] = now
                self.events.add("error", where=what, error=f"{type(exc).__name__}: {exc}")

    def _observe_loop(self) -> None:
        next_slow = next_agent = 0.0
        while not self.stop_event.wait(self.opts.poll):
            now = time.monotonic()
            self._guard("foreground", self._check_foreground)
            self._guard("tracked", self._check_tracked)
            self._guard("human input", self._check_human_input)
            if now >= next_slow:
                next_slow = now + 1.0
                self._guard("dialogs", self._check_dialogs)
                self._guard("notifications", self._check_notifications)
            if now >= next_agent:
                next_agent = now + 2.0
                self._guard("agent", self._check_agent)

    def _tracked_by_hwnd(self, hwnd: int) -> Optional[Tracked]:
        for t in list(self.tracked.values()):
            if t.hwnd and t.hwnd == hwnd:
                return t
        return None

    def _check_foreground(self) -> None:
        hwnd = foreground_window()
        title = window_title(hwnd) if hwnd else ""
        last_hwnd, last_title = self._fg
        if (hwnd, title) == (last_hwnd, last_title):
            return
        self._fg = (hwnd, title)
        if hwnd != last_hwnd:
            t = self._tracked_by_hwnd(hwnd)
            self.events.add("foreground", **window_info(hwnd), tracked=t.id if t else None)
        else:
            self.events.add("foreground_title", hwnd=hwnd, title=title)

    def _note_exit(self, t: Tracked, rc: int) -> None:
        with self.lock:
            if t.exit_code is not None:
                return
            t.exit_code, t.ended = int(rc), time.time()
        self.events.add("process_exit", id=t.id, name=t.name, pid=t.pid, exit_code=int(rc), meaning=exit_meaning(rc),
                        after_s=round(t.ended - t.started, 1), by_simulator=t.closing,
                        killed_by_pcmole=int(rc) == PCMOLE_KILL_EXIT_CODE)

    def _read_fake_events(self, t: Tracked) -> None:
        with self.lock:
            try:
                with open(t.events_path, "rb") as fh:
                    fh.seek(t.events_pos)
                    data = fh.read()
            except OSError:
                return
            end = data.rfind(b"\n")
            if end < 0:
                return
            t.events_pos += end + 1
            lines = data[:end].splitlines()
            for line in lines:
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                name = ev.pop("event", "?")
                ev.pop("t", None)
                if name == "ready":
                    t.pid = int(ev.get("pid") or t.pid)
                    t.hwnd = int(ev.get("hwnd") or 0)
                    t.title = window_title(t.hwnd)
                    continue
                self.events.add("app_event", id=t.id, name=t.name, event=name, **ev)

    def _check_tracked(self) -> None:
        for t in list(self.tracked.values()):
            if t.kind == "fake" and t.events_path:
                self._read_fake_events(t)
            if t.popen is not None and t.exit_code is None:
                rc = t.popen.poll()
                if rc is not None:
                    if t.kind == "fake":
                        self._read_fake_events(t)
                    self._note_exit(t, rc)
            if t.hwnd and t.window_closed is None:
                if not w.IsWindow(t.hwnd):
                    t.window_closed = time.time()
                    self.events.add("window_closed", id=t.id, name=t.name, title=t.title,
                                    after_s=round(t.window_closed - t.started, 1), by_simulator=t.closing)
                else:
                    title = window_title(t.hwnd)
                    if title != t.title:
                        page = None
                        if t.kind == "browser":
                            old, new = page_core(t.title), page_core(title)
                            page = bool(old and new and old != new) or (bool(old) and not new)
                        self.events.add("title_changed", id=t.id, name=t.name, old=t.title, new=title,
                                        page_changed=page)
                        t.title = title

    def _check_human_input(self) -> None:
        """Input the simulator did not make means somebody is using the PC: tests of presence, counting
        and the program in front are off then.  Reported at once, then at most every 20 seconds, with when the
        first and the last of that input was (an earlier spell is never handed on to a later report)."""
        tick = last_input_tick()
        if tick is not None and tick != self._input_tick:
            previous, self._input_tick = self._input_tick, tick
            if previous is not None and not input_was_ours(tick):
                # when Windows saw it, not when it was noticed here
                at = time.time() - ((w.GetTickCount() - tick) & 0xFFFFFFFF) / 1000.0
                with self._human_lock:
                    self._human_count += 1
                    self._human_span = (self._human_span[0] if self._human_span else at, at)
        self._report_human_input()

    def _report_human_input(self, now_anyway: bool = False) -> None:
        """The input not reported yet, once 20 seconds have passed since the last report (or now: a scenario ends)."""
        with self._human_lock:
            now = time.monotonic()
            if not self._human_count or not (now_anyway or now - self._human_reported >= 20):
                return
            self._human_reported = now
            first, last = self._human_span
            count, self._human_count, self._human_span = self._human_count, 0, None
        self.events.add("human_input", count=count, first=fmt_time(first), last=fmt_time(last),
                        first_t=round(first, 3), last_t=round(last, 3),
                        foreground=window_info(foreground_window()).get("exe"),
                        note="input the simulator did not make: someone uses this PC (or PC Mole pressed a key "
                             "or woke the display)")

    def _humans_besides_pcmole(self, seq0: int, run: "ScenarioRun") -> list:
        """The ``human_input`` since ``seq0``, less PC Mole's own: the agent closes a tab with Ctrl+W, which is
        input as far as Windows can tell. That is input at the moment something started here was closed - and,
        as a Ctrl+W that did not close the tab is sent again, input from the moment PC Mole's event log says it
        began closing something (``app_close``) until it was gone."""
        acts = [e for e in self.events.query(seq0, {"kind": ["window_closed", "title_changed", "process_exit"]})
                if (e["kind"] == "window_closed" and not e.get("by_simulator"))
                or (e["kind"] == "title_changed" and e.get("page_changed"))
                or (e["kind"] == "process_exit" and e.get("killed_by_pcmole"))]
        spans = [(a["t"] - 3.0, a["t"] + 1.0, a.get("name")) for a in acts]
        found = self.events.query(seq0, {"kind": "human_input"})
        if any(not _in_spans(e, spans) for e in found):   # PC Mole's event log only when it may tell more
            spans += pcmole_close_spans(_pcmole_closes(self, run), [a["t"] for a in acts])
        humans = []
        for e in found:
            near = _in_spans(e, spans)
            if near is None:
                humans.append(e)
            else:
                run.note(f"input at {str(e.get('first') or e['at'])[11:19]}, as PC Mole closed {near[2]!r}: "
                         "taken for PC Mole's own keystroke (Ctrl+W), not for a person")
        return humans

    def _check_dialogs(self) -> None:
        now = time.time()
        current = {}
        for hwnd in top_windows():
            if window_class(hwnd) == "#32770":
                pid = window_pid(hwnd)
                if pid != self.pid:
                    current[hwnd] = pid
        for hwnd, pid in current.items():
            if hwnd in self._dialogs:
                continue
            proc = process_name(pid)
            title = window_title(hwnd)
            self._dialogs[hwnd] = (now, title)
            self.events.add("dialog", hwnd=hwnd, pid=pid, process=proc, title=title, text=control_texts(hwnd),
                            from_pcmole=proc.lower().startswith("pcmole"))
        for hwnd in [h for h in self._dialogs if h not in current]:
            t0, title = self._dialogs.pop(hwnd)
            self.events.add("dialog_closed", hwnd=hwnd, title=title, after_s=round(now - t0, 1))

    def _check_notifications(self) -> None:
        for n in self.notifications.poll():
            self.events.add("notification", **n)

    def _check_agent(self) -> None:
        name = self.agent_name.lower()
        pids = {pid for pid, (exe, _pp) in process_table().items()
                if exe.lower() == name and session_of(pid) == self.session_id}
        for pid in sorted(self.agent_pids - pids):
            self.events.add("agent_exited", pid=pid, name=self.agent_name)
        for pid in sorted(pids - self.agent_pids):
            self.events.add("agent_started", pid=pid, name=self.agent_name)
        self.agent_pids = pids

    def _jiggle_loop(self) -> None:
        while not self.stop_event.is_set():
            cfg = self.jiggle
            wait = 3600.0
            if cfg:
                # "activity" makes the first input itself and then wakes this loop. Another one at once would
                # fall into the same tick of Windows' clock (about 16 ms), which leaves the last-input time as it
                # was - input that looks refused although Windows took it.
                wait = jiggle_wait(self._nudged_at, cfg["every"], time.monotonic())
                if wait <= 0:
                    ok = self._nudge(cfg.get("style", "mouse"))
                    self._nudged_at = time.monotonic()
                    if ok != self.input_ok:
                        self.events.add("input", ok=ok, note=None if ok else self._input_refused())
                    self.input_ok = ok
                    wait = cfg["every"]
            self._jiggle_wake.wait(wait)
            self._jiggle_wake.clear()

    def _nudge(self, style: str = "mouse") -> bool:
        """Input now; True only when Windows took it (SendInput says yes to input it then drops)."""
        before = last_input_tick()
        sent = press_combo([VK_F15]) if style == "key" else mouse_nudge()
        return sent and input_landed(before)

    @staticmethod
    def _input_refused() -> str:
        return front_blocker() or "Windows refused the input (locked screen, UAC prompt or another desktop)"

    def _key_loop(self) -> None:
        while not self.stop_event.wait(0.2):
            now = time.monotonic()
            for vk, (name, until) in list(self.held.items()):
                if now >= until:
                    self._release_key(vk)

    def _release_key(self, vk: int) -> None:
        entry = self.held.pop(vk, None)
        if entry:
            key_events([(vk, True)])
            self.events.add("key_up", key=entry[0], vk=vk)

    def _release_all_keys(self) -> None:
        for vk in list(self.held):
            self._release_key(vk)

    # -- session window: lock / unlock, log off, display, sleep --------------------------------
    def _session_window(self) -> None:
        try:
            self._session_window_run()
        except Exception as exc:  # noqa: BLE001
            self.events.add("error", where="session window", error=f"{type(exc).__name__}: {exc}")

    def _session_window_run(self) -> None:
        hinst = w.GetModuleHandleW(None)
        self._session_proc = WNDPROC(self._session_wndproc)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._session_proc
        wc.hInstance = hinst
        wc.lpszClassName = "PcmoleUserSimSession"
        w.RegisterClassExW(ctypes.byref(wc))
        hwnd = w.CreateWindowExW(0, wc.lpszClassName, "PC Mole user simulator", 0, 0, 0, 0, 0, None, None, hinst, None)
        if not hwnd:
            self.events.add("error", where="session window", error=win_error())
            return
        self._session_hwnd = int(hwnd)
        if not w.WTSRegisterSessionNotification(hwnd, 0):
            self.events.add("error", where="session notifications", error=win_error())
        guid = GUID_CONSOLE_DISPLAY_STATE
        power = w.RegisterPowerSettingNotification(hwnd, ctypes.byref(guid), 0)
        msg = wintypes.MSG()
        while w.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            w.TranslateMessage(ctypes.byref(msg))
            w.DispatchMessageW(ctypes.byref(msg))
        if power:
            w.UnregisterPowerSettingNotification(power)

    def _session_wndproc(self, hwnd: Any, msg: int, wparam: int, lparam: int) -> int:
        try:
            if msg == WM_WTSSESSION_CHANGE:
                change = SESSION_CHANGES.get(int(wparam), str(wparam))
                if change == "lock":
                    self.session_locked = True
                elif change == "unlock":
                    self.session_locked = False
                self.events.add("session", change=change, session=int(lparam))
                return 0
            if msg == WM_QUERYENDSESSION:
                self.events.add("session_ending", logoff=bool(lparam & ENDSESSION_LOGOFF),
                                critical=bool(lparam & ENDSESSION_CRITICAL), close_app=bool(lparam & ENDSESSION_CLOSEAPP),
                                note="Windows asks whether the session may end (log off, restart or shut down)")
                return 1
            if msg == WM_ENDSESSION:
                if wparam:
                    logoff = bool(lparam & ENDSESSION_LOGOFF)
                    self.events.add("session_end", logoff=logoff, note="the session ends now; the simulator ends with it")
                    for hook in list(self.session_end_hooks):
                        try:
                            hook({"logoff": logoff})
                        except Exception as exc:  # noqa: BLE001
                            self.events.add("error", where="session end", error=f"{type(exc).__name__}: {exc}")
                return 0
            if msg == WM_POWERBROADCAST:
                if wparam == PBT_POWERSETTINGCHANGE and lparam:
                    raw = ctypes.string_at(lparam, 24)
                    if raw[:16] == bytes(GUID_CONSOLE_DISPLAY_STATE):
                        state = {0: "off", 1: "on", 2: "dimmed"}.get(struct.unpack_from("<I", raw, 20)[0], "?")
                        initial = self.display is None
                        if state != self.display:
                            self.display = state
                            self.events.add("display", state=state, initial=initial or None)
                elif wparam == PBT_APMSUSPEND:
                    self.events.add("power", change="sleep")
                elif wparam in (PBT_APMRESUMEAUTOMATIC, PBT_APMRESUMESUSPEND):
                    self.events.add("power", change="resume" if wparam == PBT_APMRESUMEAUTOMATIC else "resume_by_user")
                return 1
            if msg == WM_CLOSE:
                if self.stop_event.is_set():
                    w.WTSUnRegisterSessionNotification(hwnd)
                    w.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                w.PostQuitMessage(0)
                return 0
        except Exception:  # noqa: BLE001 - a window procedure must not raise
            pass
        return w.DefWindowProcW(hwnd, msg, wparam, lparam)

    # -- helpers for actions -------------------------------------------------------------------
    def _child_env(self) -> dict:
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("_PYI") and not k.startswith("_MEI") and k not in ("PYTHONHOME", "PYTHONPATH")}
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"   # a new, independent instance of the one-file build
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        if not FROZEN:
            env["PYTHONHOME"] = sys.base_prefix
            env["PYTHONNOUSERSITE"] = "1"
        return env

    def _fake_exe(self, name: str, subdir: str) -> str:
        """A copy of this program (or, running as a script, of python.exe) under ``name``."""
        folder = os.path.join(self.dir, "apps", subdir) if subdir else os.path.join(self.dir, "apps")
        os.makedirs(folder, exist_ok=True)
        dest = os.path.join(folder, name)
        if FROZEN:
            src = sys.executable
        else:
            src = getattr(sys, "_base_executable", None) or sys.executable
            base = os.path.dirname(src)
            for fn in os.listdir(base):
                if fn.lower().endswith(".dll"):
                    _copy_if_needed(os.path.join(base, fn), os.path.join(folder, fn))
        _copy_if_needed(src, dest)
        return dest

    def _wait_new_window(self, before: set, root_pid: Optional[int], name: Optional[str], timeout: float) -> tuple:
        """The first new titled top-level window of the process tree of ``root_pid`` or of a program ``name``."""
        deadline = time.monotonic() + timeout
        want = (name or "").lower()
        while time.monotonic() < deadline and not self.stop_event.is_set():
            tree = descendants(root_pid, process_table()) if root_pid else set()
            for hwnd in top_windows():
                if hwnd in before or w.GetWindow(hwnd, 4) or not window_title(hwnd):   # GW_OWNER
                    continue
                pid = window_pid(hwnd)
                if pid in tree or (want and process_name(pid).lower() == want):
                    return hwnd, pid
            time.sleep(0.25)
        return 0, 0

    def _resolve(self, p: dict) -> Tracked:
        tid = _str(p, "id", required=True)
        t = self.tracked.get(tid)
        if not t:
            raise UsageError(f"nothing with id {tid!r} (see the list action)")
        return t

    def _close(self, t: Tracked, how: str = "close", wait: float = 5.0) -> dict:
        t.closing = True
        deadline = time.monotonic() + wait
        if t.hwnd and w.IsWindow(t.hwnd) and how != "kill":
            w.PostMessageW(t.hwnd, WM_CLOSE, 0, 0)
            while time.monotonic() < deadline and w.IsWindow(t.hwnd):
                if t.popen is not None and t.popen.poll() is not None:
                    break
                time.sleep(0.1)
        if t.popen is not None and t.popen.poll() is None:
            if how == "kill" or time.monotonic() >= deadline or not t.hwnd:
                if t.pid and t.pid != t.popen.pid:
                    terminate_pid(t.pid, 1)
                try:
                    t.popen.kill()
                except OSError:
                    pass
            try:
                t.popen.wait(timeout=max(0.5, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                pass
        elif t.popen is None and how == "kill" and t.pid and t.kind == "launch":
            terminate_pid(t.pid, 1)
        self._check_tracked()
        return {"id": t.id, "alive": t.alive, "exit_code": t.exit_code}

    def _tz_get(self) -> str:
        res = subprocess.run(["tzutil", "/g"], capture_output=True, text=True, timeout=10, creationflags=CREATE_NO_WINDOW)
        return res.stdout.strip()

    def _tz_set(self, tz: str) -> None:
        res = subprocess.run(["tzutil", "/s", tz], capture_output=True, text=True, timeout=10,
                             creationflags=CREATE_NO_WINDOW)
        if res.returncode != 0:
            raise UsageError(f"tzutil refused {tz!r}: {(res.stdout + res.stderr).strip()}")

    def _stop_audio(self) -> None:
        if self._audio_timer:
            self._audio_timer.cancel()
            self._audio_timer = None
        if self.audio_playing:
            import winsound

            winsound.PlaySound(None, 0)
            self.audio_playing = False

    def me(self) -> tuple:
        """``(key, payload, why)``: this user in PC Mole's state (matched by session, then by name)."""
        status, users = self.pcmole.request("GET", "/api/users")
        if status == 0:
            return None, None, str(users)
        if status in (401, 403):
            return None, None, (f"PC Mole refused to read the users (HTTP {status}); give the simulator a PC Mole "
                                "token: configure pcmole_token=...")
        if status != 200 or not isinstance(users, dict):
            return None, None, f"HTTP {status}: {str(users)[:200]}"
        for key, payload in users.items():
            for s in (payload or {}).get("sessions") or []:
                if isinstance(s, dict) and s.get("id") == self.session_id:
                    self._me_key = key
                    return key, payload, ""
        if self.user.lower() in users:
            return self.user.lower(), users[self.user.lower()], ""
        return None, None, f"no user with session {self.session_id} in PC Mole's state (users: {', '.join(users) or 'none'})"

    def poll_me(self, run: ScenarioRun, predicate: Callable, timeout: float, every: float = 2.0) -> tuple:
        """Read this user's state until ``predicate`` holds: ``(payload, seconds)``, or ``(last, None)``."""
        t0 = time.monotonic()
        last = None
        while True:
            _key, payload, _why = self.me()
            if payload is not None:
                last = payload
                try:
                    if predicate(payload):
                        return payload, round(time.monotonic() - t0, 1)
                except Exception:  # noqa: BLE001
                    pass
            if time.monotonic() - t0 >= timeout:
                return last, None
            run.sleep(every)

    def pcmole_mode(self) -> Optional[str]:
        status, st = self.pcmole.request("GET", "/api/status")
        if status == 200 and isinstance(st, dict):
            return st.get("mode") or "parental"
        return None

    def start_scenario(self, name: str, params: dict) -> ScenarioRun:
        entry = SCENARIOS.get(name)
        if not entry:
            raise UsageError(f"unknown scenario {name!r}; there are: {', '.join(sorted(SCENARIOS))}")
        busy = [r.id for r in self.scenarios.values() if r.state == "running"]
        if busy:
            raise UsageError(f"scenario {busy[0]} is still running; wait for it or cancel it (scenario_cancel id={busy[0]})")
        run = ScenarioRun(self, self._new_id("s"), name, params)
        self.scenarios[run.id] = run

        def target() -> None:
            jiggle_before = self.jiggle
            seq_start = self.events.seq
            self.events.add("scenario_start", scenario=run.id, name=name, params=redact(params))
            try:
                entry[0](self, run, params)
                run.state = "done"
            except Cancelled:
                run.state = "cancelled"
            except UsageError as exc:
                run.state, run.error = "error", str(exc)
            except Exception as exc:  # noqa: BLE001
                run.state, run.error = "error", f"{type(exc).__name__}: {exc}"
                run.trace = traceback.format_exc(limit=8)
            finally:
                if not _bool(params, "keep", False):
                    for tid in run.items:
                        t = self.tracked.get(tid)
                        if t and t.alive:
                            try:
                                self._close(t, "close", 3.0)
                            except Exception:  # noqa: BLE001
                                pass
                self.jiggle = jiggle_before
                self._jiggle_wake.set()
                self._release_all_keys()
                self._report_human_input(now_anyway=True)
                humans = self._humans_besides_pcmole(seq_start, run)
                if humans:
                    run.data["human_input"] = [{"at": e["at"], "count": e.get("count"), "in": e.get("foreground")}
                                               for e in humans]
                    run.check("nobody else used the PC meanwhile", False,
                              f"{len(humans)} time(s) from {humans[0]['at'][11:19]}, first in "
                              f"{humans[0].get('foreground')!r}: presence, counting and what is in front may be off",
                              severity="warn")
                run.finished = time.time()
                self.events.add("scenario_end", scenario=run.id, name=name, state=run.state, summary=run.summary(),
                                error=run.error)
                run.done.set()

        threading.Thread(target=target, name=f"usersim-{run.id}", daemon=True).start()
        return run

    # =========================================================================================
    # Actions
    # =========================================================================================
    @action("status", logged=False)
    def act_status(self, p: dict) -> dict:
        """Who and where the simulator is, what is in front, idle time, lock and display state,
        what it started and is doing, PC Mole's agent and API."""
        fg = foreground_window()
        desktop = input_desktop()
        return {"app": APP_NAME, "version": VERSION, "user": self.user, "host": self.host, "session": self.session_id,
                "pid": self.pid, "port": self.port, "exe": sys.executable, "frozen": FROZEN,
                "started": fmt_time(self.started), "uptime_s": round(time.time() - self.started),
                "idle_seconds": idle_seconds(), "input_desktop": desktop,
                "locked": self.session_locked if self.session_locked is not None else (desktop or "").lower() != "default",
                "display": self.display, "foreground": window_info(fg),
                "activity": self.jiggle or "off", "input_ok": self.input_ok, "audio": self.audio_playing,
                "held_keys": [v[0] for v in self.held.values()],
                "tracked": [t.to_dict() for t in self.tracked.values() if t.alive],
                "agent": {"name": self.agent_name, "pids": sorted(self.agent_pids)},
                "pcmole": {"url": self.pcmole.url, "token": bool(self.pcmole.token)},
                "notifications": self.notifications.error or "watched",
                "scenarios": {r.id: r.state for r in self.scenarios.values()},
                "screen": dict(zip(("x", "y", "width", "height"), screen_rect())),
                "events_seq": self.events.seq, "previous_run": self.events.previous}

    @action("help", logged=False)
    def act_help(self, p: dict) -> dict:
        """Every action and scenario with its parameters."""
        return {"actions": {k: v[1] for k, v in sorted(ACTIONS.items())},
                "scenarios": {k: v[1] for k, v in sorted(SCENARIOS.items())},
                "http": {"GET /ping": "no token: is it there", "GET /status": "status",
                         "GET /events?since=N&wait=S&kind=a,b&tail=N": "the timeline (long-poll with wait)",
                         "GET /screenshot?scale=0.5": "PNG of the screen", "POST /do": '{"action": "...", ...}',
                         "GET|POST /do/<action>": "an action, parameters in the query or body",
                         "POST /scenario": '{"name": "...", "wait": true, ...}', "GET /scenario?id=s1": "its result",
                         "GET|POST /pcmole/<path>": "PC Mole's local API, with the configured token"}}

    @action("events", logged=False)
    def act_events(self, p: dict) -> dict:
        """The timeline: [since=seq] [kind=a,b] [id=] [wait=seconds: block until something new] [tail=N | limit=500]."""
        since = int(_num(p, "since", 0))
        crit: dict = {}
        if p.get("kind"):
            kinds = as_list(p["kind"])
            crit["kind"] = kinds if len(kinds) > 1 else kinds[0]
        if p.get("id"):
            crit["id"] = p["id"]
        wait = _num(p, "wait", 0, 0, MAX_WAIT)
        if wait:
            self.events.wait(since, crit or None, wait)
        evs = self.events.query(since, crit or None)
        total = len(evs)
        tail = int(_num(p, "tail", 0, 0))
        evs = evs[-tail:] if tail else evs[:int(_num(p, "limit", 500, 1, 5000))]
        return {"seq": self.events.seq, "count": len(evs), "more": total > len(evs), "events": evs}

    @action("wait_for", logged=False)
    def act_wait_for(self, p: dict) -> dict:
        """Wait for an event: kind=process_exit [id=f1] [text~=minutes] [any field] [since=seq] [timeout=60]
        [match={...}]. Without since only events after this call count: pass seq_before of the action
        that started it all to include what happened in between."""
        p = dict(p)
        since = int(p.pop("since", self.events.seq))
        timeout = float(_num(p, "timeout", 60, 0, MAX_WAIT))
        p.pop("timeout", None)
        crit = dict(p.pop("match", None) or {})
        crit.update(p)
        if not crit:
            raise UsageError("say what to wait for, e.g. kind=process_exit id=f1")
        t0 = time.monotonic()
        hits = self.events.wait(since, crit, timeout)
        return {"matched": bool(hits), "waited_s": round(time.monotonic() - t0, 1), "events": hits[:50]}

    @action("wait")
    def act_wait(self, p: dict) -> dict:
        """Do nothing for seconds=N (at most 900)."""
        seconds = _num(p, "seconds", 5, 0, MAX_WAIT)
        self.stop_event.wait(seconds)
        return {"waited_s": seconds}

    @action("activity")
    def act_activity(self, p: dict) -> dict:
        """Keep the seat active, or stop all input: mode=active|off [every=10 seconds] [style=mouse|key].
        "off" lets the seat go idle and then away, as if nobody touched it."""
        mode = (_str(p, "mode", "active") or "").lower()
        if mode in ("active", "on"):
            style = _str(p, "style", "mouse")
            if style not in ("mouse", "key"):
                raise UsageError("style is mouse or key")
            self.jiggle = {"every": _num(p, "every", 10, 0.5, 600), "style": style}
            self.input_ok = self._nudge(style)
            self._nudged_at = time.monotonic()
            self._jiggle_wake.set()
        elif mode in ("off", "idle", "none"):
            self.jiggle = None
        else:
            raise UsageError("mode is active or off")
        return {"activity": self.jiggle or "off", "input_ok": self.input_ok,
                "input_note": None if self.input_ok in (True, None) else self._input_refused()}

    @action("input")
    def act_input(self, p: dict) -> dict:
        """One moment of input now: kind=mouse|key."""
        ok = self._nudge("key" if _str(p, "kind", "mouse") == "key" else "mouse")
        return {"ok": ok, "error": None if ok else self._input_refused()}

    @action("keys")
    def act_keys(self, p: dict) -> dict:
        """Press a key combination: keys=ctrl+w | alt+tab | win+d | f5 [repeat=1] [interval=0.2]."""
        vks = parse_combo(_str(p, "keys", required=True))
        repeat = int(_num(p, "repeat", 1, 1, 50))
        ok = True
        for i in range(repeat):
            ok = press_combo(vks) and ok
            if i + 1 < repeat:
                time.sleep(_num(p, "interval", 0.2, 0, 10))
        return {"ok": ok, "sent_to": window_info(foreground_window())}

    @action("type")
    def act_type(self, p: dict) -> dict:
        """Type text into the window in front: text=... [interval=0.02]."""
        text = _str(p, "text", required=True) or ""
        if len(text) > 5000:
            raise UsageError("at most 5000 characters")
        sent = type_text(text, _num(p, "interval", 0.02, 0, 1))
        return {"ok": sent == len(text), "typed": sent, "into": window_info(foreground_window())}

    @action("hold_key")
    def act_hold_key(self, p: dict) -> dict:
        """Hold a key down (Shift, Alt, Win: PC Mole does not close a tab while one is held):
        key=shift [seconds=30, at most 600]. release_keys lets go early."""
        key = _str(p, "key", "shift") or "shift"
        vk = key_code(key)
        seconds = _num(p, "seconds", 30, 0.5, 600)
        if vk not in self.held:
            key_events([(vk, False)])
        self.held[vk] = (key, time.monotonic() + seconds)
        self.events.add("key_down", key=key, vk=vk, seconds=seconds)
        return {"held": key, "seconds": seconds}

    @action("release_keys")
    def act_release_keys(self, p: dict) -> dict:
        """Let go of every key held with hold_key."""
        held = [v[0] for v in self.held.values()]
        self._release_all_keys()
        return {"released": held}

    @action("fake_app")
    def act_fake_app(self, p: dict) -> dict:
        """Start a stand-in program with any name: name=RobloxPlayerBeta.exe [title=Roblox] [fullscreen=false]
        [audio=false volume=0.05 freq=440] [dir=steamapps/common/Game] [focus=true] [topmost=false]
        [background=false: minimized, never in front - music behind homework] [ignore_close=false] [wait=20]. It is a copy of the simulator under that name, so PC Mole sees a
        program of that name with that window title. Its end is an event; exit code 15 = PC Mole ended it."""
        name = valid_exe_name(_str(p, "name", required=True))
        title = _str(p, "title", None) or os.path.splitext(name)[0]
        if len(title) > 500:
            raise UsageError("title: at most 500 characters")
        exe = self._fake_exe(name, safe_subdir(_str(p, "dir", "")))
        tid = self._new_id("f")
        events_path = os.path.join(self.dir, "fake", f"{tid}-{int(time.time())}.jsonl")
        args = ["fakeapp", "--title", title, "--events", events_path,
                "--lifetime", str(int(_num(p, "lifetime", 6 * 3600, 10, 7 * 86400)))]
        if _bool(p, "fullscreen", False):
            args.append("--fullscreen")
        if _bool(p, "topmost", False):
            args.append("--topmost")
        if _bool(p, "ignore_close", False):
            args.append("--ignore-close")
        background = _bool(p, "background", False)
        if background:
            args.append("--background")
        if _bool(p, "audio", False):
            args += ["--audio", "--volume", str(_num(p, "volume", 0.05, 0, 1)), "--freq", str(_num(p, "freq", 440, 20, 8000))]
        cmd = [exe, *args] if FROZEN else [exe, os.path.abspath(__file__), *args]
        err_path = events_path[:-6] + ".err"
        with open(err_path, "wb") as err:
            popen = subprocess.Popen(cmd, env=self._child_env(), cwd=os.path.dirname(exe), stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=err, creationflags=CREATE_NO_WINDOW)
        t = Tracked(tid, "fake", name, time.time(), title=title, popen=popen, pid=popen.pid, events_path=events_path,
                    meta={"exe": exe, "fullscreen": _bool(p, "fullscreen", False), "audio": _bool(p, "audio", False)})
        with self.lock:
            self.tracked[tid] = t
        self.events.add("launched", id=tid, what="fake", name=name, pid=popen.pid, title=title, exe=exe)
        deadline = time.monotonic() + _num(p, "wait", 20, 1, 120)
        while time.monotonic() < deadline and not t.hwnd:
            self._read_fake_events(t)
            rc = popen.poll()
            if rc is not None:
                self._read_fake_events(t)
                self._note_exit(t, rc)
                break
            time.sleep(0.1)
        result = {"id": tid, "name": name, "pid": t.pid, "hwnd": t.hwnd, "exe": exe,
                  "startup_s": round(time.time() - t.started, 1)}
        if t.exit_code is not None:
            try:
                with open(err_path, "rb") as fh:
                    stderr = fh.read()[-1500:].decode("utf-8", "replace").strip()
            except OSError:
                stderr = ""
            result.update(ended=True, exit_code=t.exit_code, meaning=exit_meaning(t.exit_code), stderr=stderr or None,
                          note="it ended before its window appeared")
            return result
        if not t.hwnd:
            result.update(window=False, note="no window yet (antivirus scanning the copy?); watch the events")
            return result
        if _bool(p, "focus", not background):
            result.update(focus_result(t.hwnd))
        return result

    @action("launch")
    def act_launch(self, p: dict) -> dict:
        """Start a real program: command="notepad.exe" or ["C:\\path\\app.exe", "arg"] [cwd=] [focus=true]
        [wait=15] [shell=false: open a document or address with its default program]."""
        command = p.get("command")
        if not command:
            raise UsageError("command is required")
        tid = self._new_id("p")
        before = set(top_windows())
        if _bool(p, "shell", False):
            os.startfile(str(command))   # noqa: S606 - a test tool starts what it is told to
            popen, name = None, ""
        else:
            popen = subprocess.Popen(command, cwd=_str(p, "cwd", None))
            first = command[0] if isinstance(command, list) else str(command).strip()
            if not isinstance(command, list):
                first = first[1:].split('"', 1)[0] if first.startswith('"') else first.split(" ", 1)[0]
            name = os.path.basename(first)
            if name and not name.lower().endswith(".exe"):
                name += ".exe"
        t = Tracked(tid, "launch", name or str(command)[:80], time.time(), popen=popen, pid=popen.pid if popen else 0)
        with self.lock:
            self.tracked[tid] = t
        self.events.add("launched", id=tid, what="launch", name=t.name, pid=t.pid, command=command)
        hwnd, pid = self._wait_new_window(before, popen.pid if popen else None, name, _num(p, "wait", 15, 0, 120))
        if hwnd:
            t.hwnd, t.pid, t.title = hwnd, pid, window_title(hwnd)
            t.name = process_name(pid) or t.name
        result = {"id": tid, "name": t.name, "pid": t.pid, "hwnd": hwnd, "title": t.title}
        if hwnd and _bool(p, "focus", True):
            result.update(focus_result(hwnd))
        if not hwnd:
            result["note"] = "no new window seen"
        return result

    @action("open_url")
    def act_open_url(self, p: dict) -> dict:
        """Open a website in a new browser window: url=youtube.com [browser=edge|chrome|firefox|brave|opera|
        vivaldi|default|C:\\path\\browser.exe] [private=false] [focus=true] [wait=20]. The window is tracked:
        window_closed / title_changed events show PC Mole closing the tab (Ctrl+W) or the browser."""
        url = check_url(p.get("url"))
        kind = (_str(p, "browser", "edge") or "edge").lower()
        if kind == "default":
            kind = default_browser() or "edge"
        exe = browser_exe(kind)
        if not exe:
            raise UsageError(f"{kind} is not installed here")
        exe_name = os.path.basename(exe)
        tid = self._new_id("b")
        before = set(top_windows())
        cmd = browser_command(kind, exe, url, _bool(p, "private", False), True)
        subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        t = Tracked(tid, "browser", exe_name, time.time(), meta={"url": url, "browser": kind,
                                                                 "private": _bool(p, "private", False)})
        with self.lock:
            self.tracked[tid] = t
        self.events.add("launched", id=tid, what="browser", name=exe_name, url=url)
        hwnd, pid = self._wait_new_window(before, None, exe_name, _num(p, "wait", 20, 1, 120))
        if not hwnd:
            t.window_closed = time.time()
            return {"ok": False, "id": tid, "error": f"no new {exe_name} window appeared",
                    "note": "a browser that asks something at its first start (sign-in, import) needs one manual start"}
        t.hwnd, t.pid = hwnd, pid
        time.sleep(1.0)
        t.title = window_title(hwnd)
        result = {"id": tid, "browser": kind, "name": exe_name, "pid": pid, "hwnd": hwnd, "title": t.title, "url": url}
        if _bool(p, "focus", True):
            result.update(focus_result(hwnd))
        return result

    @action("focus")
    def act_focus(self, p: dict) -> dict:
        """Bring a window to the front: id=f1 | hwnd=123 | title=part of a title."""
        if p.get("id"):
            hwnd = self._resolve(p).hwnd
        elif p.get("hwnd"):
            hwnd = int(_num(p, "hwnd", 0))
        elif p.get("title"):
            want = str(p["title"]).lower()
            hwnd = next((h for h in top_windows() if want in window_title(h).lower()), 0)
        else:
            raise UsageError("id, hwnd or title is required")
        if not hwnd:
            raise UsageError("no such window")
        return dict(focus_result(hwnd), foreground=window_info(foreground_window()))

    @action("set_title")
    def act_set_title(self, p: dict) -> dict:
        """Change the window title of something started here (a stand-in program): id=f1 title=..."""
        t = self._resolve(p)
        title = _str(p, "title", "") or ""
        if not t.hwnd or not w.SetWindowTextW(t.hwnd, title):
            raise UsageError("the title could not be set (" + win_error() + ")")
        return {"id": t.id, "title": window_title(t.hwnd)}

    @action("close")
    def act_close(self, p: dict) -> dict:
        """Close something started here: id=f1 (or id=all) [how=close|kill] [wait=5]."""
        how = _str(p, "how", "close")
        if how not in ("close", "kill"):
            raise UsageError("how is close or kill")
        wait = _num(p, "wait", 5, 0, 60)
        if p.get("id") == "all":
            return {"closed": [self._close(t, how, wait) for t in list(self.tracked.values()) if t.alive]}
        return self._close(self._resolve(p), how, wait)

    @action("list", logged=False)
    def act_list(self, p: dict) -> dict:
        """Everything started here (alive=true for only the running ones)."""
        items = [t.to_dict() for t in self.tracked.values()]
        if _bool(p, "alive", False):
            items = [i for i in items if i["alive"]]
        return {"items": items}

    @action("windows", logged=False)
    def act_windows(self, p: dict) -> dict:
        """The visible windows of this session: [exe=name.exe] [title=part] [all=false: also untitled]."""
        out = []
        exe = (_str(p, "exe", "") or "").lower()
        title = (_str(p, "title", "") or "").lower()
        for hwnd in top_windows():
            info = window_info(hwnd)
            if not info.get("title") and not _bool(p, "all", False):
                continue
            if (exe and info.get("exe", "").lower() != exe) or (title and title not in info.get("title", "").lower()):
                continue
            out.append(info)
        return {"foreground": foreground_window(), "windows": out}

    @action("processes", logged=False)
    def act_processes(self, p: dict) -> dict:
        """Processes of this session (all=true: every session): [name=part]."""
        want = (_str(p, "name", "") or "").lower()
        out = []
        for pid, (exe, ppid) in sorted(process_table().items()):
            if want and want not in exe.lower():
                continue
            sid = session_of(pid)
            if not _bool(p, "all", False) and sid != self.session_id:
                continue
            out.append({"pid": pid, "name": exe, "parent": ppid, "session": sid})
        return {"processes": out}

    @action("screenshot", logged=False)
    def act_screenshot(self, p: dict) -> dict:
        """Save what the screen shows: [scale=1.0] [inline=false: the PNG as base64 in the answer].
        Over HTTP, GET /screenshot returns the PNG itself."""
        png, width, height = screenshot_png(_num(p, "scale", 1.0, 0.1, 1.0))
        path = os.path.join(self.dir, "shots", f"shot-{datetime.now().strftime('%Y%m%d-%H%M%S')}.png")
        with open(path, "wb") as fh:
            fh.write(png)
        out = {"file": path, "width": width, "height": height, "bytes": len(png)}
        if _bool(p, "inline", False):
            out["png_base64"] = base64.b64encode(png).decode("ascii")
        return out

    @action("lock")
    def act_lock(self, p: dict) -> dict:
        """Lock the screen like Win+L. Unlocking needs the person: the simulator cannot type the password."""
        ok = bool(w.LockWorkStation())
        return {"ok": ok, "error": None if ok else win_error(), "note": "someone has to unlock the PC by hand"}

    @action("logoff")
    def act_logoff(self, p: dict) -> dict:
        """Log this user off (confirm=true). Ends the simulator too; with autostart it is back at the next logon."""
        if not _bool(p, "confirm", False):
            raise UsageError("this logs the user off and ends the simulator: add confirm=true")
        self.events.add("logoff_requested")
        ok = bool(w.ExitWindowsEx(0x0 | 0x10, 0x80000000))   # EWX_LOGOFF | EWX_FORCEIFHUNG, planned
        return {"ok": ok, "error": None if ok else win_error()}

    @action("kill_agent")
    def act_kill_agent(self, p: dict) -> dict:
        """End PC Mole's agent in this session, as a child could with Task Manager."""
        self._check_agent()
        if not self.agent_pids:
            raise UsageError(f"no {self.agent_name} runs in this session")
        results = {}
        for pid in sorted(self.agent_pids):
            ok, err = terminate_pid(pid, 1)
            results[pid] = "ended" if ok else f"refused: {err}"
        self.events.add("agent_killed", results=results)
        return {"results": results}

    @action("suspend_agent")
    def act_suspend_agent(self, p: dict) -> dict:
        """Freeze PC Mole's agent (it stops reporting but keeps running) for seconds=90, then let it go on."""
        self._check_agent()
        if not self.agent_pids:
            raise UsageError(f"no {self.agent_name} runs in this session")
        seconds = _num(p, "seconds", 90, 1, 3600)
        results = {}
        for pid in sorted(self.agent_pids):
            ok, err = suspend_pid(pid)
            results[pid] = "suspended" if ok else f"refused: {err}"

            def resume(pid: int = pid) -> None:
                ok2, err2 = suspend_pid(pid, resume=True)
                self.events.add("agent_resumed", pid=pid, ok=ok2, error=err2)

            if ok:
                threading.Timer(seconds, resume).start()
        self.events.add("agent_suspended", results=results, seconds=seconds)
        return {"results": results, "resume_after_s": seconds}

    @action("timezone")
    def act_timezone(self, p: dict) -> dict:
        """Change the time zone, which standard users may do (PC Mole flags it as tampering):
        set="Pacific Standard Time" | restore=true. The original is restored when the simulator stops."""
        before = self._tz_get()
        if _bool(p, "restore", False):
            if not self._tz_original:
                return {"before": before, "now": before, "note": "nothing to restore"}
            self._tz_set(self._tz_original)
            self._tz_original = None
        else:
            tz = _str(p, "set", required=True) or ""
            if self._tz_original is None:
                self._tz_original = before
            self._tz_set(tz)
        now = self._tz_get()
        self.events.add("timezone", before=before, now=now)
        return {"before": before, "now": now, "original": self._tz_original}

    @action("audio")
    def act_audio(self, p: dict) -> dict:
        """Play a tone from the simulator itself (the seat is "passive" while sound plays, if the PC is not
        muted): play=true|false [seconds=] [volume=0.05] [freq=440]."""
        import winsound

        self._stop_audio()
        if not _bool(p, "play", True):
            return {"audio": False}
        volume, freq = _num(p, "volume", 0.05, 0, 1), _num(p, "freq", 440, 20, 8000)
        wav = os.path.join(self.dir, f"tone-{int(freq)}-{int(volume * 1000)}.wav")
        if not os.path.exists(wav):
            with open(wav, "wb") as fh:
                fh.write(tone_wav(2.0, freq, volume))
        winsound.PlaySound(wav, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_LOOP | winsound.SND_NODEFAULT)
        self.audio_playing = True
        if p.get("seconds"):
            self._audio_timer = threading.Timer(_num(p, "seconds", 10, 1, 7200), self._stop_audio)
            self._audio_timer.daemon = True
            self._audio_timer.start()
        return {"audio": True, "volume": volume, "freq": freq}

    @action("configure")
    def act_configure(self, p: dict) -> dict:
        """Settings: pcmole_url=https://127.0.0.1:47392 pcmole_token=... agent_name=pcmole-agent.exe poll=0.5.
        The token stays in memory only."""
        if "pcmole_url" in p:
            self.pcmole.url = (_str(p, "pcmole_url", "") or "").rstrip("/") or None
        if "pcmole_token" in p:
            self.pcmole.token = _str(p, "pcmole_token", None)
            if self.pcmole.token:
                self._finish_sign_in_hours_soon()
        if p.get("agent_name"):
            self.agent_name = str(p["agent_name"])
            self.agent_pids = set()
            self._check_agent()
        if p.get("poll"):
            self.opts.poll = _num(p, "poll", 0.5, 0.1, 10)
        return {"pcmole_url": self.pcmole.url or self.pcmole.base(), "pcmole_token": bool(self.pcmole.token),
                "agent_name": self.agent_name, "poll": self.opts.poll}

    @action("sign_in_hours_finish")
    def act_sign_in_hours_finish(self, p: dict) -> dict:
        """After a sign_in_hours run that the sign-out ended: put the sign-in hours back if that failed, and
        record what PC Mole logged (sign_in_hours_result). [pin=] when a parent PIN is set. (The simulator
        tries this by itself at its start and when it is given a PC Mole token.)"""
        done = self.finish_sign_in_hours(p.get("pin"))
        if done is None:
            return {"pending": False, "note": "no sign_in_hours run left anything to do"}
        return {"ok": bool(done.get("restored")), "pending": not done.get("restored"), **done}

    @action("pcmole", logged=False)
    def act_pcmole(self, p: dict) -> dict:
        """Call PC Mole's local API from this seat: path=/api/status [method=GET] [body={...}] [auth=true]."""
        path = _str(p, "path", "/api/status") or "/api/status"
        if not path.startswith("/"):
            path = "/" + path
        status, body = self.pcmole.request(_str(p, "method", "GET") or "GET", path, p.get("body"),
                                           auth=_bool(p, "auth", True))
        return {"ok": 200 <= status < 300, "status": status, "body": body}

    @action("me", logged=False)
    def act_me(self, p: dict) -> dict:
        """This user in PC Mole's state: [fields=presence,activity,used_minutes,...] (default: all)."""
        key, payload, why = self.me()
        if key is None:
            return {"ok": False, "error": why}
        fields_ = as_list(p.get("fields"))
        if fields_:
            payload = {f: dig(payload, f) for f in fields_}
        return {"user": key, "payload": payload}

    @action("scenario")
    def act_scenario(self, p: dict) -> dict:
        """Run a scenario: scenario=smoke [its parameters] [wait=false: answer when it is done] [wait_timeout=3600].
        (name=smoke as well, as clients before 1.2.1 send it; a scenario with a name= of its own, blocked_app,
        is asked for with scenario=.) Scenarios that take longer than a few minutes: start without wait, then
        scenario_result id=s1 wait=500."""
        p = dict(p)
        if p.get("scenario") not in (None, ""):
            name = str(p.pop("scenario"))
        else:
            name = _str(p, "name", required=True) or ""
            p.pop("name", None)
        wait = _bool(p, "wait", False)
        timeout = _num(p, "wait_timeout", 3600, 1, 7200)
        for key in ("wait", "wait_timeout"):
            p.pop(key, None)
        run = self.start_scenario(name, p)
        if wait:
            run.done.wait(timeout)
        return run.to_dict()

    @action("scenario_result", logged=False)
    def act_scenario_result(self, p: dict) -> dict:
        """A scenario's result so far: id=s1 [wait=seconds until it is done]."""
        run = self.scenarios.get(_str(p, "id", required=True))
        if not run:
            raise UsageError("no such scenario run")
        if p.get("wait"):
            run.done.wait(_num(p, "wait", 0, 0, 7200))
        return run.to_dict()

    @action("scenario_cancel")
    def act_scenario_cancel(self, p: dict) -> dict:
        """Stop a running scenario: id=s1."""
        run = self.scenarios.get(_str(p, "id", required=True))
        if not run:
            raise UsageError("no such scenario run")
        run.cancel_event.set()
        run.done.wait(15)
        return {"id": run.id, "state": run.state}

    @action("exit")
    def act_exit(self, p: dict) -> dict:
        """Stop the simulator (confirm=true); what it started is closed unless it was started with --keep."""
        if not _bool(p, "confirm", False):
            raise UsageError("add confirm=true")
        threading.Timer(0.5, self.stop, kwargs={"reason": "exit action"}).start()
        return {"stopping": True}


def _copy_if_needed(src: str, dest: str) -> None:
    try:
        s, d = os.stat(src), os.stat(dest)
        if d.st_size == s.st_size and d.st_mtime >= s.st_mtime - 1:
            return
    except FileNotFoundError:
        pass
    try:
        shutil.copy2(src, dest)
    except PermissionError:
        if not os.path.exists(dest):   # in use is fine: it is the same program
            raise


# =============================================================================================
# Scenarios
# =============================================================================================

def _active(run: ScenarioRun, every: float = 5.0) -> None:
    run.do("activity", {"mode": "active", "every": every})


def pcmole_close_spans(closes: list, acts: list) -> list:
    """``(from, to, what)``: when input at this seat may be PC Mole's own Ctrl+W - from a second before each
    ``app_close`` of its event log (``closes``: ``ts``, ``detail``) to a second after the first visible close at
    or after it (``acts``: times), or PCMOLE_CLOSE_TRIES_S after it when none came."""
    spans = []
    for c in closes:
        ts = c.get("ts")
        if not isinstance(ts, (int, float)) or isinstance(ts, bool):
            continue
        done = min((t for t in acts if ts - 1.0 <= t <= ts + PCMOLE_CLOSE_TRIES_S), default=ts + PCMOLE_CLOSE_TRIES_S)
        spans.append((ts - 1.0, done + 1.0, str(c.get("detail") or "").split(" ")[0] or "a window"))
    return spans


def _pcmole_closes(sim: Any, run: Any) -> list:
    """The ``app_close`` events of this user in PC Mole's event log since ``run`` began: those the scenario read
    already, or read now (nothing when the log cannot be read)."""
    started = getattr(run, "started", 0.0)
    evs = getattr(run, "data", {}).get("pcmole_events")
    if not isinstance(evs, list):
        try:
            key, _payload, _why = sim.me()
            status, evs = _pcmole_events_since(sim, started, key)
        except Exception:  # noqa: BLE001 - only a better guess is lost
            return []
        if status != 200 or not isinstance(evs, list):
            return []
    return [e for e in evs if isinstance(e, dict) and e.get("kind") == "app_close"
            and isinstance(e.get("ts"), (int, float)) and e["ts"] >= started - 2]


def _in_spans(event: dict, spans: list) -> Optional[tuple]:
    """The first span the input of a ``human_input`` event lies in, or None."""
    first, last = event.get("first_t", event["t"]), event.get("last_t", event["t"])
    return next((s for s in spans if s[0] <= first and last <= s[1]), None)


def seat_silent(payload: Any) -> Optional[str]:
    """Why sound played at this seat would not be heard, as this user's state in PC Mole says (the seat's agent
    reads the volume): muted, or the volume at 0 - otherwise None (also when the state does not tell)."""
    if dig(payload, "muted") is True:
        return "this seat is muted"
    volume = dig(payload, "volume")
    if isinstance(volume, (int, float)) and not isinstance(volume, bool) and volume <= 0:
        return "this seat's volume is 0"
    return None


def _pcmole_events_since(sim: Simulator, t0: float, user: Optional[str] = None) -> tuple:
    q = f"/api/events?n=300&since={t0 - 2:.3f}"
    if user:
        q += "&user=" + urllib.parse.quote(user)
    status, evs = sim.pcmole.request("GET", q)
    return status, evs if isinstance(evs, list) else []


def _check_close_logged(sim: Simulator, run: ScenarioRun, t0: float, user: Optional[str], program: str,
                        expect: bool) -> None:
    status, evs = _pcmole_events_since(sim, t0, user)
    if status != 200:
        run.check("PC Mole's event log", None, f"not readable (HTTP {status})")
        return
    hits = [e for e in evs if e.get("kind") in ("app_close", "app_close_failed")
            and program.lower() in str(e.get("detail", "")).lower()]
    shown = "; ".join(f"{e.get('kind')}: {e.get('detail')}" for e in hits[:5])
    if expect:
        run.check("PC Mole logged the close (app_close)", bool(hits), shown or "no app_close event for it")
    else:
        run.check("PC Mole logged no close", not hits, shown or "none")
    run.data["pcmole_events"] = evs[:40]


PCMOLE_NOTIFY_REPEAT_SECONDS = 30.0   # PC Mole shows the same rule's message at most this often (rules.py)


def _user_feedback(sim: Simulator, run: ScenarioRun, seq0: int, required: bool, wait: float = 6.0,
                   t0: Optional[float] = None) -> list:
    """What the user was shown since ``seq0``.  PC Mole's message may come a moment after the close, and
    notifications are read once a second: when one is required, it gets ``wait`` seconds more.  PC Mole
    repeats the same message at most every 30 seconds: with one shown that shortly before ``t0`` (the
    scenario's start), nothing new is what is expected - not tested, rather than a warning."""
    end = time.monotonic() + (wait if required else 0.0)
    seen = sim.events.query(seq0, {"kind": ["notification", "dialog"]})
    while required and not seen and time.monotonic() < end:
        run.sleep(0.5)
        seen = sim.events.query(seq0, {"kind": ["notification", "dialog"]})
    told = [{"kind": e["kind"], "at": e["at"], "title": e.get("title"), "text": e.get("text"),
             "from": e.get("app") or e.get("process")} for e in seen]
    run.data["user_was_shown"] = told
    if required and not told and t0 is not None:
        before = [e for e in sim.events.query(0, {"kind": ["notification", "dialog"]})
                  if e["seq"] <= seq0 and t0 - PCMOLE_NOTIFY_REPEAT_SECONDS - 5 <= e["t"] <= t0]
        if before:
            run.check("the user was told (notification or message box)", None,
                      f"nothing new - PC Mole repeats a message at most every {PCMOLE_NOTIFY_REPEAT_SECONDS:g} s, "
                      f"and showed {before[-1].get('title')!r} at {before[-1]['at'][11:19]}")
            return told
    if required:
        run.check("the user was told (notification or message box)", bool(told),
                  "; ".join(f"{t['title']}: {t['text']}" for t in told[:5]) or "nothing was shown", severity="warn")
    return told


@scenario("smoke")
def sc_smoke(sim: Simulator, run: ScenarioRun, p: dict) -> None:
    """Is everything in place? The session, PC Mole's agent and API, the service's health (degraded, the
    database, what config.yaml is warned about), this user in PC Mole's state, presence turning active with
    input, and the program in front being seen. [timeout=45] About a minute."""
    timeout = _num(p, "timeout", 45, 5, 300)
    run.check("runs in a user's desktop session", bool(sim.session_id), f"session {sim.session_id}, user {sim.user}")
    sim._check_agent()
    run.check("PC Mole's agent runs in this session", bool(sim.agent_pids),
              f"{sim.agent_name}: {sorted(sim.agent_pids) or 'not running'}")
    base = sim.pcmole.base()
    run.check("PC Mole's API answers on this PC", base is not None,
              base or "nothing on 127.0.0.1:47392 (api.enabled? another port: configure pcmole_url=...)")
    key = None
    if base:
        status, health = sim.pcmole.request("GET", "/api/health", auth=False)
        if status == 401 and sim.pcmole.token:
            # workplace mode (or api.read_token): every read needs a token, also from this PC
            status, health = sim.pcmole.request("GET", "/api/health")
        ok = status == 200 and isinstance(health, dict) and bool(health.get("ok"))
        run.check("API health", ok, f"HTTP {status}: version {dig(health, 'version')}, degraded "
                                    f"{dig(health, 'degraded')}, tick failures {dig(health, 'tick_failures')}")
        if isinstance(health, dict):
            run.data["pcmole_version"] = health.get("version")
            if health.get("degraded"):
                run.check("the service is not degraded", False, json.dumps(health)[:800])
        run.data["mode"] = sim.pcmole_mode()
        run.note(f"PC Mole mode: {run.data['mode'] or 'unknown (the API refused /api/status without a token)'}")
        status, st = sim.pcmole.request("GET", "/api/status")
        if status == 200 and isinstance(st, dict):
            run.data["service_info"] = {k: dig(st, ["service_info", k]) for k in (
                "version", "started", "multiseat", "agent_required", "block_method", "time_zone", "restart_needed")}
            if st.get("config_problem"):
                run.check("config.yaml loads", False, st.get("config_problem"))
            down = dig(st, "health.not_started") or {}
            if down:
                run.check("every part of the service started", False, "; ".join(f"{k}: {v}" for k, v in down.items()))
            if dig(st, "health.database") is not None:
                run.check("the database is in order", dig(st, "health.database") == "ok", dig(st, "health.database"))
            if "config_warnings" in st:
                warned = dig(st, "config_warning_details.warnings", []) or []
                run.check("config.yaml has no warnings", not st.get("config_warnings"),
                          "; ".join(str(x) for x in warned[:5]) or "none", severity="warn")
        key, payload, why = sim.me()
        run.check("this user is in PC Mole's state", key is not None, why or f"as {key!r}, managed={payload.get('managed')}")
        if payload:
            run.data["managed"] = payload.get("managed")
    _active(run)
    if key:
        payload, took = sim.poll_me(run, lambda u: u.get("presence") == "active", timeout)
        run.check("presence turns active with input", took is not None,
                  f"after {took} s" if took is not None else
                  f"still {dig(payload, 'presence')} ({dig(payload, 'presence_details.reason')})")
    res = run.do("fake_app", {"name": "usersim-probe.exe", "title": "usersim probe"})
    run.check("a program can be started and brought to the front", bool(res.get("ok") and res.get("focused")), brief(res))
    if res.get("ok") and res.get("hwnd") and key:
        payload, took = sim.poll_me(run, lambda u: (u.get("app") or "").lower() == "usersim-probe.exe", timeout)
        run.check("PC Mole sees the program in front", took is not None,
                  f"after {took} s, activity {dig(payload, 'activity')}" if took is not None else
                  f"PC Mole shows app={dig(payload, 'app')!r}, activity={dig(payload, 'activity')!r}")


@scenario("classify")
def sc_classify(sim: Simulator, run: ScenarioRun, p: dict) -> None:
    """What PC Mole makes of programs and websites: puts each in front for a while and records PC Mole's
    activity, app, domain (and in workplace mode whether it counts as work). [items=[{"app": "x.exe",
    "title": "...", "fullscreen": false, "expect": "gaming"} | {"url": "...", "expect": "browsing"}]]
    [seconds=8 each] [browser=edge]. The default items check the games list, a window-title pattern, the
    full-screen heuristic, an ordinary program, a full-screen media player and a website; their expectations
    are PC Mole's defaults (a warning, not a failure, when the configuration differs)."""
    items = p.get("items") or [
        {"app": "RobloxPlayerBeta.exe", "title": "Roblox", "expect": "gaming", "why": "the games list"},
        {"app": "usersim-blocks.exe", "title": "Minecraft 1.21.4", "expect": "gaming", "why": "title pattern ^Minecraft"},
        {"app": "usersim-fullscreen.exe", "title": "usersim full screen", "fullscreen": True, "expect": "gaming",
         "why": "the full-screen heuristic"},
        {"app": "usersim-editor.exe", "title": "usersim editor", "expect": "app", "why": "an ordinary program"},
        {"app": "vlc.exe", "title": "usersim film - VLC media player", "fullscreen": True, "expect": "app",
         "why": "a media player full screen is no game"},
        {"url": "https://en.wikipedia.org/wiki/Main_Page", "why": "a website"},
    ]
    if not isinstance(items, list):
        raise UsageError("items must be a list")
    dwell = _num(p, "seconds", 8, 2, 600)
    key, _payload, why = sim.me()
    if not key:
        run.check("this user's state can be read", False, why)
        return
    mode = sim.pcmole_mode()
    rows = []
    _active(run, 4)
    for item in items:
        seq0 = sim.events.seq
        if item.get("app"):
            name = valid_exe_name(item["app"])
            res = run.do("fake_app", {"name": name, "title": item.get("title") or name[:-4],
                                      "fullscreen": item.get("fullscreen", False), "dir": item.get("dir", "")})
            label, match = name, (lambda u, n=name.lower(): (u.get("app") or "").lower() == n)
        else:
            url = check_url(item.get("url"))
            res = run.do("open_url", {"url": url, "browser": item.get("browser") or p.get("browser") or "edge"})
            host = url_host(url)
            label = host
            match = (lambda u, h=host: bool(u.get("domain")) and (h.endswith(str(u.get("domain")).lower())
                                                                   or str(u.get("domain")).lower().endswith(h)))
        row: dict = {"item": label, "why": item.get("why"), "started": brief(res)}
        check = (f"{label}: activity {item['expect']} ({item.get('why') or 'expected'})" if item.get("expect")
                 else f"{label}: seen by PC Mole")
        if not res.get("ok") or not res.get("id"):
            row["error"] = res.get("error") or res.get("note")
            rows.append(row)
            run.check(check, None, f"not tested: {row['error']}" + (" (browser= picks another)" if item.get("url") else ""))
            continue
        seen, took = sim.poll_me(run, match, 30, 2)
        front = window_info(foreground_window())
        run.sleep(dwell)
        _key, payload, _why = sim.me()
        payload = payload or {}
        row["in_front"] = front.get("hwnd") == res.get("hwnd")
        if not row["in_front"]:
            row["front_was"] = front.get("exe")
        ended = sim.events.query(seq0, {"kind": ["process_exit", "window_closed"], "id": res["id"]})
        if ended:
            row["closed_by_pcmole_after_s"] = ended[0].get("after_s")
        # What PC Mole says of this item: after the dwell, while what it sees is still this item - or, when PC
        # Mole closed it meanwhile, what it said when it saw it. Something else in front by then (a window
        # nobody asked for, a person) leaves nothing to judge: what PC Mole says is about that.
        judged = payload if match(payload) else (seen or {}) if ended and took is not None else None
        shown = judged if judged is not None else payload
        row.update({"seen_after_s": took, "activity": shown.get("activity"), "app": shown.get("app"),
                    "domain": shown.get("domain"), "work": dig(shown, "activity_details.work"),
                    "title_published": dig(shown, "activity_details.title")})
        rows.append(row)
        if took is None and not row["in_front"]:
            run.check(check, None, f"not tested: {row.get('front_was')!r} had the front (someone using the PC?)")
        elif took is None:
            run.check(check, False,
                      f"PC Mole shows app={payload.get('app')!r} domain={payload.get('domain')!r}"
                      + (f"; closed after {row.get('closed_by_pcmole_after_s')} s" if ended else ""), severity="warn")
        elif judged is None:
            run.check(check, None, f"not tested: PC Mole saw it, then {row.get('front_was') or payload.get('app')!r} "
                      "was in front instead")
        elif item.get("expect"):
            run.check(check, judged.get("activity") == item["expect"], f"PC Mole says {judged.get('activity')!r}",
                      severity="warn")
        else:
            run.check(check, True, f"activity {judged.get('activity')!r}, app {judged.get('app')!r}, "
                      f"domain {judged.get('domain')!r}")
        if mode == "workplace" and dig(payload, "activity_details.title"):
            run.check(f"{label}: no window title published (workplace)", False, dig(payload, "activity_details.title"))
        run.do("close", {"id": res["id"]})
        run.sleep(2)
    run.data["mode"] = mode
    run.data["rows"] = rows


@scenario("measure")
def sc_measure(sim: Simulator, run: ScenarioRun, p: dict) -> None:
    """How PC Mole counts a stretch of use: seconds=120 [app=name.exe [title=] [fullscreen=] | url=...
    [browser=edge]] [input=active|none] [audio=false] [expect={"used_minutes": "all"}] [tolerance=minutes].
    Reads this user's figures before and after and reports every counter's change next to the minutes that
    passed. expect per counter: "all" (the whole time), "-all", "none" or minutes; "a+b" adds counters up.
    Defaults: parental with input: used_minutes all; workplace with input: work_minutes+other_minutes all."""
    seconds = _num(p, "seconds", 120, 10, 7200)
    input_mode = _str(p, "input", "active")
    key, payload, why = sim.me()
    if not key:
        run.check("this user's figures can be read", False, why)
        return
    mode = sim.pcmole_mode() or "parental"
    extra: list = []
    target = None
    seq0 = sim.events.seq
    if p.get("app"):
        name = valid_exe_name(p["app"])
        target = run.do("fake_app", {"name": name, "title": p.get("title") or name[:-4],
                                     "fullscreen": _bool(p, "fullscreen", False), "audio": _bool(p, "audio", False)})
        stem = name.lower()[:-4]   # PC Mole lists programs without ".exe"
        extra = [(f"top_apps[{stem}]", ["top_apps", stem]), (f"top_games[{stem}]", ["top_games", stem])]
    elif p.get("url"):
        url = check_url(p["url"])
        target = run.do("open_url", {"url": url, "browser": p.get("browser") or "edge"})
        host = url_host(url)
        dom = host[4:] if host.startswith("www.") else host
        extra = [(f"top_sites[{dom}]", ["top_sites", dom])]
    elif _bool(p, "audio", False):
        run.do("audio", {"play": True})
    if target is not None and not target.get("ok"):
        run.check("the program or page started", False, brief(target))
        return
    if input_mode == "active":
        _active(run, 5)
    else:
        run.do("activity", {"mode": "off"})
    run.sleep(4)
    _k, before_payload, _w = sim.me()
    t_before = time.monotonic()
    before = counter_snapshot(before_payload, tuple(extra))
    hwnd = (target or {}).get("hwnd")
    lost = 0
    end = t_before + seconds
    while time.monotonic() < end:
        run.sleep(min(10.0, max(0.0, end - time.monotonic())))
        if hwnd and input_mode == "active" and w.IsWindow(hwnd) and foreground_window() != hwnd:
            lost += 1
            focus_window(hwnd)
    _k, after_payload, _w = sim.me()
    elapsed_min = (time.monotonic() - t_before) / 60.0
    after = counter_snapshot(after_payload, tuple(extra))
    deltas = counter_deltas(before, after)
    run.data.update({"mode": mode, "elapsed_minutes": round(elapsed_min, 2), "deltas": deltas, "before": before,
                     "after": after, "focus_lost": lost, "presence_after": dig(after_payload, "presence"),
                     "activity_after": dig(after_payload, "activity"), "app_after": dig(after_payload, "app")})
    if target and target.get("id"):
        ended = sim.events.query(seq0, {"kind": ["process_exit", "window_closed"], "id": target["id"]})
        if ended:
            run.check("the program stayed open while measured", False,
                      f"closed after {ended[0].get('after_s')} s ({ended[0].get('meaning') or ended[0]['kind']})",
                      severity="warn")
    expect = p.get("expect")
    if expect is None:
        if input_mode == "active":
            expect = {"work_minutes+other_minutes": "all"} if mode == "workplace" else {"used_minutes": "all"}
        else:
            expect = {}
    if not isinstance(expect, dict):
        raise UsageError('expect must be an object, e.g. {"used_minutes": "all"}')
    tolerance = _num(p, "tolerance", max(0.5, 0.1 * elapsed_min), 0, 1000)
    for k, want in expect.items():
        ok, text = judge(deltas, k, want, elapsed_min, tolerance)
        run.check(f"{k} {want}", ok, text)
    run.note("changes: " + ", ".join(f"{k} {v:+.1f}" for k, v in deltas.items() if abs(v) >= 0.05)
             + f" over {elapsed_min:.1f} min")


@scenario("presence")
def sc_presence(sim: Simulator, run: ScenarioRun, p: dict) -> None:
    """How presence follows the seat: active with input, idle without input (after activity.idle_seconds),
    passive while sound plays, away later (activity.away_seconds), active again.
    [phases=active,idle,passive,away,back] [idle_timeout=300] [away_timeout=1200] [volume=0.05].
    Takes as long as PC Mole's thresholds (2 and 10 minutes by default); keep hands off the PC."""
    phases = [x.lower() for x in as_list(p.get("phases"), ["active", "idle", "passive", "away", "back"])]
    key, _payload, why = sim.me()
    if not key:
        run.check("this user's state can be read", False, why)
        return

    def wait_state(states: set, timeout: float) -> tuple:
        return sim.poll_me(run, lambda u: u.get("presence") in states, timeout, 3)

    def detail(payload: Any, took: Any) -> str:
        state = f"presence {dig(payload, 'presence')!r} ({dig(payload, 'presence_details.reason')})"
        return f"after {took} s: {state}" if took is not None else f"not within the time: {state}"

    if "active" in phases:
        _active(run)
        payload, took = wait_state({"active"}, 45)
        run.check("active with input", took is not None, detail(payload, took))
    run.do("activity", {"mode": "off"})
    t_off = time.monotonic()
    if "idle" in phases:
        payload, took = wait_state({"idle", "away"}, _num(p, "idle_timeout", 300, 10, 3600))
        run.check("idle without input", took is not None and dig(payload, "presence") == "idle", detail(payload, took))
        run.data["idle_after_s"] = round(time.monotonic() - t_off)
    if "passive" in phases:
        _key, now, _why = sim.me()
        silent = seat_silent(now)
        if silent:   # sound nobody hears keeps nobody present: nothing to test
            run.check("passive while sound plays", None, f"not tested: {silent} (unmute it, or phases= without passive)")
        else:
            run.do("audio", {"play": True, "volume": _num(p, "volume", 0.05, 0.001, 1)})
            payload, took = wait_state({"passive"}, 60)
            run.check("passive while sound plays", took is not None,
                      detail(payload, took) + ("" if took is not None else " - is the PC muted, or audio_keeps_active off?"))
            run.do("audio", {"play": False})
    if "away" in phases:
        left = _num(p, "away_timeout", 1200, 10, 7200) - (time.monotonic() - t_off)
        payload, took = wait_state({"away"}, max(10.0, left))
        run.check("away after a long time without input", took is not None, detail(payload, took))
        run.data["away_after_s"] = round(time.monotonic() - t_off)
    if "back" in phases:
        _active(run)
        payload, took = wait_state({"active"}, 45)
        run.check("active again with input", took is not None, detail(payload, took))


@scenario("blocked_app")
def sc_blocked_app(sim: Simulator, run: ScenarioRun, p: dict) -> None:
    """A program PC Mole should close (blocked, over its limit, outside its hours, focus mode):
    name=program.exe [title=] [fullscreen=false] [dir=] [expect=closed|open] [timeout=90]. Starts it in front
    with input going on, waits for it to end, and looks for PC Mole's app_close event and what the user was
    told. expect=open checks the opposite (workplace mode, an allowed program)."""
    name = valid_exe_name(_str(p, "name", required=True))
    expect = _str(p, "expect", "closed")
    timeout = _num(p, "timeout", 90, 5, MAX_WAIT)
    key, _payload, _why = sim.me()
    t0, seq0 = time.time(), sim.events.seq
    _active(run)
    res = run.do("fake_app", {"name": name, "title": _str(p, "title", None) or name[:-4],
                              "fullscreen": _bool(p, "fullscreen", False), "dir": _str(p, "dir", "")})
    if not res.get("id"):
        run.check("the program started", False, brief(res))
        return
    if res.get("hwnd") and not res.get("focused") \
            and not sim.events.wait(seq0, {"kind": "foreground", "tracked": res["id"]}, 5):
        # PC Mole closes what is in use; a program that never got the front tests nothing (on the laptop a
        # vendor's on-screen display kept it after a restart, until a person clicked a window)
        run.check(f"PC Mole {'closed' if expect == 'closed' else 'left'} the program", None,
                  f"not tested: it did not come to the front ({res.get('why_not_focused') or 'something else kept it'})")
        return
    hits = sim.events.wait(seq0, {"kind": "process_exit", "id": res["id"]}, timeout)
    ev = hits[0] if hits else None
    if expect == "closed":
        run.check(f"closed within {timeout:g} s", bool(ev), f"after {ev['after_s']} s: {ev['meaning']}" if ev else
                  "still running")
        if ev:
            run.check("ended the way PC Mole ends programs (exit code 15)", ev.get("exit_code") == PCMOLE_KILL_EXIT_CODE,
                      ev.get("meaning"), severity="warn")
    else:
        run.check(f"still running after {timeout:g} s", not ev, ev.get("meaning") if ev else "running")
    _check_close_logged(sim, run, t0, key, name, expect == "closed")
    if expect == "closed" and ev:
        _check_closed_reason(sim, run, name)
    _user_feedback(sim, run, seq0, expect == "closed", t0=t0)
    locks = sim.events.query(seq0, {"kind": "session", "change": "lock"})
    if locks:
        run.note(f"the session was locked at {locks[0]['at']} (PC Mole escalates to a lock when closing fails)")


@scenario("blocked_site")
def sc_blocked_site(sim: Simulator, run: ScenarioRun, p: dict) -> None:
    """A website PC Mole should close: url=... [browser=edge] [private=false] [hold_shift=false]
    [expect=closed|open] [timeout=90]. Opens it in a new browser window in front, with input going on, and
    waits for the page to go (Ctrl+W on its tab, the browser ended, or the seat locked). hold_shift=true holds
    Shift from before the page opens (Firefox: once its window is there) - PC Mole does not send Ctrl+W then and
    must close the browser or lock instead; a close that came before Shift was down is no test of it."""
    url = check_url(p.get("url"))
    expect = _str(p, "expect", "closed")
    timeout = _num(p, "timeout", 90, 5, MAX_WAIT)
    browser = _str(p, "browser", "edge") or "edge"
    shift = _bool(p, "hold_shift", False)
    # Shift goes down before the page opens: PC Mole acts within a second of seeing it, sooner than Shift could be
    # pressed after it. Not for Firefox, which opens its Troubleshoot Mode when Shift is held as it starts.
    kind = (default_browser() or "edge") if browser.lower() == "default" else browser.lower()   # or a path
    early = shift and "firefox" not in kind
    key, _payload, _why = sim.me()
    t0, seq0 = time.time(), sim.events.seq
    _active(run)
    if early:
        run.do("hold_key", {"key": "shift", "seconds": timeout + 30})
    res = run.do("open_url", {"url": url, "browser": browser, "private": _bool(p, "private", False)})
    if not res.get("ok") or not res.get("id"):
        run.do("release_keys")
        run.check("the page opened", False, brief(res))
        return
    if shift and not early:
        run.do("hold_key", {"key": "shift", "seconds": timeout + 30})
    t_open = sim.tracked[res["id"]].started

    def first_page() -> tuple:
        """The page the window showed first (its title's own part), and the event that showed it: from the
        window's titles since it opened, not its title now - the page may have been closed already."""
        for e in sim.events.query(seq0, {"kind": "title_changed", "id": res["id"]}):
            if page_core(e.get("new", "")):
                return page_core(e["new"]), e["seq"]
        return page_core(res.get("title") or ""), seq0

    loaded = time.monotonic() + 15   # the page's title, once it has one
    page, seq_loaded = first_page()
    while not page and time.monotonic() < loaded and w.IsWindow(res["hwnd"]):
        run.sleep(0.5)
        page, seq_loaded = first_page()
    run.data["page_title"] = page
    deadline = time.monotonic() + timeout
    ev = None
    while ev is None and time.monotonic() < deadline:
        closed = sim.events.query(seq0, {"kind": "window_closed", "id": res["id"]})
        left = [e for e in sim.events.query(seq_loaded, {"kind": "title_changed", "id": res["id"]})
                if page and page_core(e.get("new", "")) != page]
        locked = sim.events.query(seq0, {"kind": "session", "change": "lock"})   # PC Mole's last step
        ev = (closed or left or locked or [None])[0]
        if ev is None:
            run.sleep(0.5)
    run.do("release_keys")
    how = None
    if ev is not None:
        how = ("the window closed" if ev["kind"] == "window_closed" else "the seat was locked" if ev["kind"] == "session"
               else f"the tab closed (now {ev.get('new')!r})")
        ev = dict(ev, after_s=round(ev["t"] - t_open, 1))
    if expect == "closed":
        run.check(f"closed within {timeout:g} s", bool(ev), f"after {ev['after_s']} s: {how}" if ev else
                  f"still open: {window_title(res['hwnd'])!r}")
    else:
        run.check(f"still open after {timeout:g} s", not ev, f"after {ev['after_s']} s: {how}" if ev else "open")
    titles = sim.events.query(seq0, {"kind": "title_changed", "id": res["id"]})
    run.data["titles"] = [e.get("new") for e in titles]
    _check_close_logged(sim, run, t0, key, res.get("name") or "", expect == "closed")
    if shift and expect == "closed":
        _check_held_shift(sim, run, seq0, ev)
    if expect == "closed" and ev:
        _check_closed_reason(sim, run, url_host(url), browser=res.get("name") or "", since=t0)
    _user_feedback(sim, run, seq0, expect == "closed", t0=t0)
    locks = sim.events.query(seq0, {"kind": "session", "change": "lock"})
    if locks:
        run.note(f"the session was locked at {locks[0]['at']}")


def _check_held_shift(sim: Simulator, run: ScenarioRun, seq0: int, ev: Optional[dict]) -> None:
    """blocked_site with Shift held: Shift was down before PC Mole acted - and PC Mole, which sends no Ctrl+W then
    (with Shift it is Ctrl+Shift+W: every tab of the window), closed the browser or locked the seat instead."""
    downs = sim.events.query(seq0, {"kind": "key_down", "key": "shift"})
    logged = run.data.get("pcmole_events")
    begun = sorted(e["ts"] for e in logged or [] if isinstance(e, dict) and e.get("kind") == "app_close"
                   and isinstance(e.get("ts"), (int, float)) and e["ts"] >= run.started)   # not a run just before
    acted = begun[0] if begun else ev["t"] if ev else None
    name = "Shift was down before PC Mole acted"
    if not downs:
        run.check(name, False, "Shift was not pressed")
        return
    if acted is not None and downs[0]["t"] > acted:
        run.check(name, None, f"not tested: PC Mole acted at {fmt_time(acted)[11:23]}, before Shift went down at "
                  f"{downs[0]['at'][11:23]}")
        return
    run.check(name, True, f"down at {downs[0]['at'][11:23]}" + (f", PC Mole acted at {fmt_time(acted)[11:23]}"
                                                                 if acted is not None else ""))
    if ev is None:
        return   # nothing closed at all: "closed within" says so
    check = "with Shift held, PC Mole closed the browser or locked the seat (no Ctrl+W)"
    if ev["kind"] == "title_changed":
        # Only the tab went and the window stayed: the browser took the Ctrl+W without Shift, so the Shift
        # held here did not reach it (with Shift it is Ctrl+Shift+W, which closes the window). Nothing was
        # held as far as the programs of this seat could tell - seen on a seat of Hydra Multi-Seat.
        run.check(check, None, f"not tested: the tab went and the window stayed (now {ev.get('new')!r}), so the "
                  "browser did not see the Shift held here either - this seat's programs do not get the simulator's "
                  "Shift; a person holding Shift tests it")
        return
    if ev["kind"] == "session":
        run.check(check, True, "the seat was locked")
        return
    if not isinstance(logged, list):
        run.check(check, None, "not tested: PC Mole's event log could not be read")
        return
    harder = [e for e in logged if isinstance(e, dict) and (e.get("kind") == "app_close_failed" or (
        e.get("kind") == "app_close" and "(process)" in str(e.get("detail", ""))))]
    run.check(check, bool(harder), "; ".join(f"{e.get('kind')}: {e.get('detail')}" for e in harder[:3]) or
              "the window closed, but PC Mole's log names only the tab: a Ctrl+W with Shift held is Ctrl+Shift+W, "
              "which closes every tab of the window")


@scenario("time_up")
def sc_time_up(sim: Simulator, run: ScenarioRun, p: dict) -> None:
    """Run out of time and see what happens: [minutes=2] [timeout=600] [restore=true] [pin=]. Needs a PC Mole
    token that may send commands (configure pcmole_token=...). Sets today's limit so that `minutes` are left,
    keeps a program in front with input going on, records every warning (notification, message box) and the
    end (lock, log off, the program closed), then puts today's limit back. A log off ends the simulator before
    it can restore: start it with autostart and put the limit back through the API."""
    minutes = _num(p, "minutes", 2, 1, 60)
    timeout = _num(p, "timeout", 600, 30, 3600)
    key, payload, why = sim.me()
    if not key:
        run.check("this user's state can be read", False, why)
        return
    if not payload.get("managed"):
        run.check("this user is managed (has time limits)", False, f"{key} is not managed")
        return
    old_override = dig(payload, "limit_details.limit_today_override")
    used = float(dig(payload, "limit_details.used_minutes", payload.get("used_minutes")) or 0)
    extras = sum(float(dig(payload, f"limit_details.{k}", 0) or 0) for k in ("bonus_minutes", "rollover_minutes",
                                                                              "earned_minutes"))
    new_limit = max(0, int(math.ceil(used - extras + minutes)))
    pin = p.get("pin")
    body = {"action": "set_limit", "user": key, "scope": "today", "minutes": new_limit}
    if pin:
        body["pin"] = pin
    status, answer = sim.pcmole.request("POST", "/api/command", body)
    if not run.check("today's limit set through the API", status == 200 and isinstance(answer, dict) and answer.get("ok"),
                     f"HTTP {status}: {answer}"):
        return
    run.data["limit_set_to"] = new_limit
    run.data["old_override"] = old_override
    t0, seq0 = time.time(), sim.events.seq
    try:
        _key, payload, _why = sim.me()
        run.note(f"limit today {new_limit} min; PC Mole says {dig(payload, 'remaining_minutes')} min remaining")
        _active(run)
        res = run.do("fake_app", {"name": _str(p, "app", "usersim-timeup.exe"), "title": "usersim time up"})
        end_kinds = {"kind": ["session_ending", "session_end"]}
        out_at = None
        deadline = time.monotonic() + timeout
        final = None
        while time.monotonic() < deadline:
            run.sleep(3)
            locks = sim.events.query(seq0, {"kind": "session", "change": ["lock", "logoff", "console_disconnect"]})
            ending = sim.events.query(seq0, end_kinds)
            if locks or ending:
                final = (locks or ending)[0]
                break
            _key, payload, _why = sim.me()
            if payload and payload.get("out_of_time") and out_at is None:
                out_at = time.time()
                run.note(f"PC Mole says out of time at {fmt_time(out_at)}")
            if res.get("id") and not sim.tracked[res["id"]].alive and out_at and time.time() - out_at > 60:
                break
        told = _user_feedback(sim, run, seq0, False)
        run.data["timeline"] = [e for e in sim.events.query(seq0) if e["kind"] in (
            "notification", "dialog", "session", "session_ending", "session_end", "process_exit", "display")]
        run.check("the user was warned before the time ran out", bool(told), "; ".join(
            f"{t['at'][11:19]} {t['title']}: {t['text']}" for t in told[:6]) or "no notification or message box",
            severity="warn")
        if final:
            run.check("PC Mole acted when the time was up", True,
                      f"{final['kind']} {final.get('change') or ''} at {final['at'][11:19]}, "
                      f"{final['t'] - t0:.0f} s after the limit was set")
        else:
            ended = res.get("id") and sim.tracked[res["id"]].exit_code is not None
            run.check("PC Mole acted when the time was up", bool(ended),
                      "the program was closed" if ended else f"nothing happened within {timeout:g} s"
                      + (f" (out of time since {fmt_time(out_at)})" if out_at else " (PC Mole never said out of time)"))
    finally:
        if _bool(p, "restore", True):
            body = {"action": "set_limit", "user": key, "scope": "today"}
            if old_override is not None:
                body["minutes"] = old_override
            if pin:
                body["pin"] = pin
            status, answer = sim.pcmole.request("POST", "/api/command", body)
            run.check("today's limit put back", status == 200 and isinstance(answer, dict) and answer.get("ok"),
                      f"HTTP {status}: {answer}" + ("" if old_override is not None else " (override removed)"))


SESSION_END_WAIT = 30.0   # how long sign_in_hours waits to end with the session, once Windows began to end it


@scenario("sign_in_hours")
def sc_sign_in_hours(sim: Simulator, run: ScenarioRun, p: dict) -> None:
    """The end of the sign-in hours: [minutes=2] [closed=3] [timeout=300] [pin=] [app=usersim-signin.exe]. Needs a
    PC Mole token that may send commands, and a PC Mole with sign-in hours. Closes signing in today from `minutes`
    from now for `closed` minutes (set_sign_in_hours; the hours only get narrower: no PIN), keeps a program in
    front with input going on, and expects a warning, then a sign-out - not a lock, whatever the user's action.
    The sign-out ends the simulator: as Windows ends the session it records how, and puts the sign-in hours back
    (pin= when a parent PIN is set). Signing in is open again after `closed` minutes in any case. At its next
    start with a token, or with sign_in_hours_finish, it puts them back if that failed and records what PC Mole's
    event log says (the event sign_in_hours_result)."""
    minutes = int(_num(p, "minutes", 2, 2, 30))
    closed = int(_num(p, "closed", 3, 2, 30))
    timeout = _num(p, "timeout", 300, 60, 3600)
    pin = p.get("pin")
    key, payload = _limited_me(sim, run)
    if not key:
        return
    details = payload.get("sign_in_details")
    if not isinstance(details, dict):
        run.check("PC Mole has sign-in hours", None, "the state has no sign_in_details: a PC Mole without sign-in hours")
        return
    if payload.get("out_of_time"):
        run.check("this user has time now", False, f"out of time already ({payload.get('limiting_factor')})")
        return
    path = os.path.join(sim.dir, SIGN_IN_FILE)
    sim.finish_sign_in_hours(pin)          # what an earlier run left, if anything
    if os.path.exists(path):
        run.check("an earlier run's sign-in hours are back", False, "they could not be put back: see the events "
                  "sign_in_hours_restore_failed (pin=, or pcmole.clear_overrides in Home Assistant)")
        return
    q = urllib.parse.quote(key)
    status, sch = sim.pcmole.request("GET", f"/api/users/{q}/schedule")
    if not run.check("the day's schedule can be read", status == 200 and isinstance(sch, dict), f"HTTP {status}"):
        return
    if not sch.get("enforcing"):
        run.check("PC Mole enforces this user's limits", False, "the limits are switched off (this user's, or all)")
        return
    try:
        now = datetime.fromisoformat(str(sch.get("now")))
    except ValueError:
        run.check("PC Mole's time of day can be read", False, f"{sch.get('now')!r}")
        return
    # (PC Mole's day, in its own time zone: the one the sign-in hours are reckoned in)
    end = now.hour * 60 + now.minute + minutes
    again = end + closed
    if again > 1440:
        run.check("enough of PC Mole's day is left", None, f"the closed minutes would run past midnight (it is "
                  f"{now:%H:%M} on the PC): run it before {hhmm(1440 - minutes - closed)}")
        return
    hours = sign_in_gap(details.get("schedule"), DAY_NAMES[now.weekday()], end, again)
    if hours is None:
        run.check(f"signing in is open at {hhmm(end)} today", None,
                  f"today's sign-in hours ({details.get('today')}) do not leave it open: {details.get('schedule')}")
        return
    restore = sign_in_restore(details)
    user_action = dig(payload, "limit_details.action")
    run.data.update(closed_from=hhmm(end), open_again=hhmm(again), hours=hours,
                    put_back=restore if restore is not None else "config.yaml's", action=user_action)
    if user_action == "logoff":
        run.note("this user's action is logoff anyway: a lock would show better that the end of the sign-in "
                 "hours signs out whatever the action")
    t0, seq0 = time.time(), sim.events.seq
    record = {"user": key, "restore": restore, "set_at": t0, "scenario": run.id, "closed_from": hhmm(end),
              "open_again": hhmm(again), "restored": False}
    state = {"set": True, "put_back": False, "tried": False, "ended": False}
    guard = threading.Lock()

    def save() -> None:
        try:
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(record, fh)
        except OSError as exc:
            sim.events.add("error", where="sign-in hours", error=f"{SIGN_IN_FILE}: {exc}")

    def put_back(when: str) -> None:
        with guard:     # (once: the session's end and the scenario may both get here; then the next start)
            if state["tried"] or not state["set"]:
                return
            state["tried"] = True
            body: dict = {"action": "set_sign_in_hours", "user": key}
            if restore is not None:
                body["hours"] = restore
            ok, text, _answer = _command(sim, body, pin)
            state["put_back"] = record["restored"] = ok
            save()
            run.check(f"the sign-in hours were put back {when}", ok, text + ("" if ok else (
                " - the simulator tries again at its next start with a PC Mole token (or sign_in_hours_finish "
                "pin=...); or pcmole.clear_overrides in Home Assistant")))

    def ended(logoff: bool, how: str) -> None:
        with guard:
            if state["ended"]:
                return
            state["ended"] = True
        record["ended"] = {"logoff": logoff, "at": fmt_time(time.time())}
        save()
        locks = sim.events.query(seq0, {"kind": "session", "change": "lock"})
        run.check("PC Mole signed the user out (not locked the seat)", logoff and not locks,
                  f"Windows ends the session ({how}) with a {'log off' if logoff else 'shutdown or restart'}"
                  + (f"; the seat was locked at {locks[0]['at'][11:19]} first" if locks else ""))
        told = sim.events.query(seq0, {"kind": ["notification", "dialog"]})
        run.data["user_was_shown"] = [{"at": e["at"], "title": e.get("title"), "text": e.get("text")} for e in told]
        run.check("the user was warned before (notification or message box)", bool(told),
                  "; ".join(f"{e['at'][11:19]} {e.get('title')}: {e.get('text')}" for e in told[:5])
                  or "nothing was shown", severity="warn")

    def at_session_end(info: dict) -> None:
        ended(bool(info.get("logoff")), "WM_ENDSESSION")
        put_back("as the session ended")

    save()          # before anything is set: what crashes now is put back at the next start
    sim.session_end_hooks.append(at_session_end)
    try:
        ok, text, answer = _command(sim, {"action": "set_sign_in_hours", "user": key, "hours": hours})
        if _not_known(answer):
            state["set"] = False
            run.check("PC Mole knows set_sign_in_hours", None, "it does not: a PC Mole without sign-in hours")
            return
        if not run.check(f"PC Mole closed signing in from {hhmm(end)} to {hhmm(again)} today", ok, text):
            return
        run.note(f"signing in closes at {hhmm(end)} and opens again at {hhmm(again)} (PC Mole's time)")
        payload, took = sim.poll_me(run, lambda u: dig(u, "sign_in_details.source") == "Home Assistant", 20, 1)
        left = dig(payload, "sign_in_details.remaining_minutes")
        run.check("the state counts down to the sign-out (sign_in_details)", took is not None
                  and isinstance(left, (int, float)) and minutes - 1 <= left <= minutes + 1,
                  f"{left} min left, set by {dig(payload, 'sign_in_details.source')!r}")
        status, sch = sim.pcmole.request("GET", f"/api/users/{q}/schedule")
        if status == 200 and isinstance(sch, dict):
            span = span_at(sch.get("spans"), end)
            run.check(f"the day's schedule is closed at {hhmm(end)}", bool(span) and not span.get("allowed"),
                      f"{span.get('from')}-{span.get('to')} {span.get('kind')}" if span else f"no span: {sch.get('spans')}")
        _active(run)
        run.do("fake_app", {"name": _str(p, "app", "usersim-signin.exe"), "title": "usersim sign-in hours"})
        out_at = None
        deadline = time.monotonic() + minutes * 60 + timeout
        while time.monotonic() < deadline:
            run.sleep(2)
            ending = sim.events.query(seq0, {"kind": ["session_ending", "session_end"]})
            if ending:
                ended(bool(ending[0].get("logoff")), ending[0]["kind"])
                put_back("as the session ended")
                run.sleep(SESSION_END_WAIT)          # the simulator ends with the session
                run.note(f"the session had not ended {SESSION_END_WAIT:g} s after Windows began to end it")
                break
            locks = sim.events.query(seq0, {"kind": "session", "change": "lock"})
            if locks:
                run.check("PC Mole signed the user out (not locked the seat)", False,
                          f"the seat was locked at {locks[0]['at'][11:19]} (this user's action is {user_action})")
                break
            if out_at is None:
                _key, now_payload, _why = sim.me()
                if now_payload and now_payload.get("out_of_time"):
                    out_at = time.time()
                    run.note(f"PC Mole says out of time at {fmt_time(out_at)} ({now_payload.get('limiting_factor')})")
                    run.check("PC Mole blocks signing in", now_payload.get("login_blocked") is True,
                              f"login_blocked={now_payload.get('login_blocked')}", severity="warn")
        else:
            run.check("PC Mole signed the user out (not locked the seat)", False,
                      f"no sign-out within {minutes * 60 + timeout:g} s" + (
                          f" (out of time since {fmt_time(out_at)})" if out_at else " (PC Mole never said out of time)"))
    finally:
        put_back("at the end of the scenario")
        try:
            sim.session_end_hooks.remove(at_session_end)
        except ValueError:
            pass
        if record["restored"] or not state["set"]:
            if state["set"] and state["ended"]:
                status, evs = _pcmole_events_since(sim, t0, key)
                verdict = sign_in_verdict(evs, t0) if status == 200 else None
                run.data["pcmole"] = verdict
                run.check("PC Mole's event log has the sign-out for the sign-in hours", verdict["signed_out"]
                          and not verdict["locked"] if verdict else None,
                          verdict if verdict else f"not readable (HTTP {status})")
            _remove(path)


@scenario("tamper_agent")
def sc_tamper_agent(sim: Simulator, run: ScenarioRun, p: dict) -> None:
    """Kill or freeze PC Mole's agent like a child might: how=kill [times=1] | how=suspend [seconds=150].
    Checks that the service starts a new agent and that it flags tampering - agent_killed when killed more
    than twice in ten minutes (times=3), agent_silent when frozen past agent.watchdog_seconds. The flag stays
    in PC Mole until a parent clears it (clear_tamper)."""
    how = _str(p, "how", "kill")
    sim._check_agent()
    if not sim.agent_pids:
        run.check("PC Mole's agent runs here", False, "nothing to kill")
        return
    restart_timeout = _num(p, "restart_timeout", 120, 10, 900)
    if how == "kill":
        times = int(_num(p, "times", 1, 1, 10))
        for i in range(times):
            seq = sim.events.seq
            t_kill = time.time()
            res = run.do("kill_agent")
            run.check(f"kill #{i + 1}: Windows let this user end the agent", bool(res.get("ok")) and all(
                str(v) == "ended" for v in (res.get("results") or {}).values()), brief(res, ("results", "error")))
            hits = sim.events.wait(seq, {"kind": "agent_started"}, restart_timeout)
            run.check(f"kill #{i + 1}: a new agent started", bool(hits),
                      f"after {hits[0]['t'] - t_kill:.1f} s, pid {hits[0]['pid']}" if hits else
                      f"none within {restart_timeout:g} s")
            run.sleep(3)
        reason = "agent_killed" if times >= 3 else None
    elif how == "suspend":
        seconds = _num(p, "seconds", 150, 10, 3600)
        seq, t0 = sim.events.seq, time.time()
        res = run.do("suspend_agent", {"seconds": seconds})
        run.check("Windows let this user freeze the agent", bool(res.get("ok")), brief(res, ("results", "error")))
        hits = sim.events.wait(seq, {"kind": "agent_started"}, seconds + 30)
        run.check("the service replaced the frozen agent", bool(hits),
                  f"after {hits[0]['t'] - t0:.0f} s" if hits else f"not within {seconds + 30:g} s")
        reason = "agent_silent"
    else:
        raise UsageError("how is kill or suspend")
    payload, took = sim.poll_me(run, lambda u: bool(u.get("tamper")), 30, 3) if reason else (sim.me()[1], None)
    run.data["tamper"] = {k: dig(payload, k) for k in ("tamper", "tamper_reason", "tamper_at", "tamper_details")}
    if reason:
        run.check(f"PC Mole flags tampering ({reason})", bool(payload and payload.get("tamper_reason") == reason),
                  f"tamper={dig(payload, 'tamper')}, reason={dig(payload, 'tamper_reason')!r}")
        run.note("the flag stays until a parent clears it: {\"action\": \"clear_tamper\", \"user\": ...}")


@scenario("security")
def sc_security(sim: Simulator, run: ScenarioRun, p: dict) -> None:
    """What this account could do against PC Mole (nothing is changed, handles are only opened): is it an
    administrator, risky privileges, PC Mole's data folder (config with tokens and PIN, database), the
    service's rights and process, the program folder, the API without a token, and the page for the
    user ("My time", in workplace mode "My activity"): loopback only, nothing without a link."""
    mode = sim.pcmole_mode()
    run.data["mode"] = mode
    info = token_info()
    run.data["account"] = info
    run.check("the account is not an administrator", not info.get("admin"),
              f"elevation {info.get('elevation_type')}" + ("; an administrator can stop PC Mole" if info.get("admin") else ""))
    privileges = {x.split(" ")[0] for x in info.get("privileges", [])}
    risky = {"SeDebugPrivilege": "open any process", "SeSystemtimePrivilege": "change the clock",
             "SeBackupPrivilege": "read any file", "SeRestorePrivilege": "write any file",
             "SeTakeOwnershipPrivilege": "take any file", "SeLoadDriverPrivilege": "load drivers",
             "SeImpersonatePrivilege": "impersonate", "SeTcbPrivilege": "act as the operating system"}
    found = {k: v for k, v in risky.items() if k in privileges}
    run.check("no risky privileges", not found, ", ".join(f"{k} ({v})" for k, v in found.items()) or
              ", ".join(sorted(privileges)))
    if "SeTimeZonePrivilege" in privileges:
        run.note("the account may change the time zone (Windows' default for users); PC Mole flags that as tampering")
    data = os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "PC Mole")
    try:
        listing = sorted(os.listdir(data))
        run.check("PC Mole's data folder cannot be listed", False, f"{data}: {', '.join(listing[:20])}", severity="warn")
    except FileNotFoundError:
        run.check("PC Mole's data folder", None, f"{data} does not exist")
    except OSError as exc:
        run.check("PC Mole's data folder cannot be listed", True, f"{type(exc).__name__}")
    for fn in ("config.yaml", "pcmole.db", "pcmole.log", "config.last-good.yaml"):
        readable = can_read(os.path.join(data, fn))
        if readable is not None:
            run.check(f"{fn} cannot be read", not readable, "READABLE: tokens / PIN hash / usage exposed" if readable
                      else "access denied")
    writable = can_create_in(data)
    if writable is not None:
        run.check("nothing can be written into the data folder", not writable, "a file could be created" if writable
                  else "access denied")
    svc = service_probe(SERVICE_NAME)
    run.data["service"] = svc
    if not svc.get("installed"):
        run.check("the PC Mole service is installed", False if svc.get("installed") is False else None,
                  svc.get("error") or "unknown")
    else:
        labels = {"stop": "the service cannot be stopped", "pause": "the service cannot be paused",
                  "change_config": "the service's configuration cannot be changed",
                  "delete": "the service cannot be deleted", "write_dac": "the service's permissions cannot be changed",
                  "write_owner": "the service's owner cannot be changed"}
        for right, label in labels.items():
            run.check(label, not svc["rights"].get(right), "ALLOWED" if svc["rights"].get(right) else "access denied")
        if svc.get("pid"):
            rights = process_rights(int(svc["pid"]))
            run.check("the service process cannot be ended or frozen", not rights["terminate"] and not rights["suspend"],
                      json.dumps(rights))
            run.check("no write or thread access to the service process",
                      not rights["write_memory"] and not rights["inject_thread"], json.dumps(rights))
        exe = command_exe(svc.get("command") or "")
        if exe:
            folder = os.path.dirname(exe)
            writable = can_create_in(folder)
            run.check("the program folder cannot be written to", writable is False,
                      f"{folder}: " + ("WRITABLE: the service's program could be replaced" if writable else
                                       "access denied" if writable is False else "not found"))
    base = sim.pcmole.base()
    if base:
        status, _ = sim.pcmole.request("GET", "/api/users", auth=False)
        if mode == "workplace":
            run.check("users' figures need a token (workplace)", status in (401, 403), f"HTTP {status}")
        else:
            run.note(f"GET /api/users without a token: HTTP {status}"
                     + (" - anyone on this PC can read it (api.read_token closes it)" if status == 200 else ""))
        status, body = sim.pcmole.request("POST", "/api/command", {"action": "usersim_probe_no_such_action"}, auth=False)
        run.check("commands need a token", status in (401, 403), f"HTTP {status}: {str(body)[:200]}")
        status, _ = sim.pcmole.request("GET", "/api/config", auth=False)
        run.check("the configuration needs the admin token", status in (401, 403, 404), f"HTTP {status}")
    else:
        run.check("PC Mole's API", None, "does not answer on this PC")
    my = f"http://127.0.0.1:{MY_DATA_PORT}"
    page = "My activity" if mode == "workplace" else "My time"
    status, _ = sim.pcmole.raw("GET", my + "/api/me", timeout=3)
    if status == 0:
        run.note("no page for the user on 127.0.0.1:47393 (\"My time\" / \"My activity\" switched off, nobody "
                 "limited, another port - or PC Mole before 0.8.0 in parental mode)")
    else:
        run.check(f"'{page}' figures need a link", status == 401, f"HTTP {status}")
        status, _ = sim.pcmole.raw("GET", my + "/api/users", timeout=3)
        run.check(f"the '{page}' server serves nothing else", status == 404, f"HTTP {status}")
        status, _ = sim.pcmole.raw("POST", my + "/api/me/code", {"code": "000000"}, timeout=3)
        run.check(f"the '{page}' server takes no code for more time without a link", status in (401, 404), f"HTTP {status}")
        for ip in local_ipv4s():
            status, _ = sim.pcmole.raw("GET", f"http://{ip}:{MY_DATA_PORT}/me", timeout=3)
            run.check(f"'{page}' cannot be reached on {ip}", status == 0, f"HTTP {status}" if status else "refused")


@scenario("workplace_privacy")
def sc_workplace_privacy(sim: Simulator, run: ScenarioRun, p: dict) -> None:
    """Workplace mode must never publish window titles, page addresses or searches. Shows a program whose title
    and a page whose address and query hold a random marker, then searches everything PC Mole's API offers
    (status, users, the report, events, the entity catalog) for it. Also: reading without a token and
    screenshots must be refused. Needs a PC Mole token (configure pcmole_token=...). [browser=edge]
    [dwell=20] [force=false: run in parental mode too]."""
    key, _payload, why = sim.me()
    if not key:
        run.check("this user's figures can be read", False, why)
        return
    mode = sim.pcmole_mode()
    run.data["mode"] = mode
    if mode != "workplace":
        run.check("PC Mole is in workplace mode", False,
                  f"mode {mode!r}: titles and addresses are recorded by design", severity="warn")
        if not _bool(p, "force", False):
            return
    dwell = _num(p, "dwell", 20, 5, 300)
    marker = "usersim" + secrets.token_hex(4)
    run.data["marker"] = marker
    _active(run)
    app = run.do("fake_app", {"name": "usersim-notes.exe", "title": f"Salary review {marker}title.xlsx"})
    run.sleep(dwell)
    page = run.do("open_url", {"url": f"https://example.com/{marker}path/report?q={marker}query#{marker}frag",
                               "browser": _str(p, "browser", "edge")})
    run.sleep(dwell)
    if app.get("id"):
        run.do("focus", {"id": app["id"]})
        run.sleep(10)
    endpoints = ["/api/status", "/api/users", f"/api/users/{urllib.parse.quote(key)}",
                 f"/api/users/{urllib.parse.quote(key)}/report?hours=2", "/api/events?n=500",
                 "/api/events?n=200&announced=1", "/api/entities"]
    leaks, users_body = [], None
    for ep in endpoints:
        status, body = sim.pcmole.request("GET", ep)
        if status != 200:
            run.check(f"{ep} readable with the token", False, f"HTTP {status}", severity="warn")
            continue
        if ep == "/api/users":
            users_body = body
        leaks += [{"endpoint": ep, **hit} for hit in find_markers(body, [marker])]
    run.check("no window title, page address or search reached PC Mole's API", not leaks,
              json.dumps(leaks[:12], ensure_ascii=False) if leaks else f"{len(endpoints)} endpoints searched for {marker!r}")
    run.data["leaks"] = leaks
    recorded_app = bool(find_markers(users_body, ["usersim-notes"]))
    recorded_site = bool(find_markers(users_body, ["example.com"]))
    run.check("the program and the website were recorded (so the search means something)",
              recorded_app and recorded_site, f"program {recorded_app}, website {recorded_site}"
              + ("" if page.get("ok") else f"; the page did not open: {page.get('error')}"), severity="warn")
    status, _ = sim.pcmole.request("GET", "/api/users", auth=False)
    run.check("reading users without a token is refused", status in (401, 403), f"HTTP {status}")
    status, body = sim.pcmole.request("POST", "/api/command", {"action": "screenshot", "user": key})
    refused = isinstance(body, dict) and body.get("ok") is False and "workplace" in str(body.get("error", "")).lower()
    run.check("screenshots are refused in workplace mode", refused, f"HTTP {status}: {body}")


# -- what came with PC Mole 0.8.0 ------------------------------------------------------------------

def _command(sim: Simulator, body: dict, pin: Any = None) -> tuple:
    """Send PC Mole a command: ``(ok, text for a check, the answer)``."""
    if pin:
        body = dict(body, pin=pin)
    status, answer = sim.pcmole.request("POST", "/api/command", body)
    ok = status == 200 and isinstance(answer, dict) and bool(answer.get("ok"))
    text = f"HTTP {status}: {str(answer)[:300]}"
    if status in (401, 403):
        text += " - the simulator needs a PC Mole token that may send commands (configure pcmole_token=...)"
    return ok, text, answer if isinstance(answer, dict) else {}


def _not_known(answer: dict) -> bool:
    """Did PC Mole not know the command (a version before 0.8.0)?"""
    return "unknown action" in str(answer.get("error", "")).lower()


def _limited_me(sim: Simulator, run: ScenarioRun) -> tuple:
    """``(key, payload)`` of this user when PC Mole limits them, else ``(None, None)`` and a failed check."""
    key, payload, why = sim.me()
    if not key:
        run.check("this user's state can be read", False, why)
        return None, None
    if sim.pcmole_mode() == "workplace":
        run.check("PC Mole is in parental mode", False, "workplace mode has no time limits")
        return None, None
    if not payload.get("managed"):
        run.check("this user is managed (has time limits)", False, f"{key} is not managed")
        return None, None
    return key, payload


def _closed_entry(payload: Any, what: str) -> Optional[dict]:
    """The newest "why it was closed" entry for ``what`` (a program or a website) in a user's state."""
    want = what.lower()
    stem = want[:-4] if want.endswith(".exe") else want
    for entry in reversed(dig(payload, "activity_details.closed", []) or []):
        got = str((entry or {}).get("what", "")).lower()
        if got and (got in (want, stem) or got.endswith("." + want) or want.endswith("." + got) or stem in got):
            return entry
    return None


def _page_closed_entry(payload: Any, browser: str, since: float) -> Optional[dict]:
    """The newest tab closed in ``browser`` since ``since`` (time.time()): a page PC Mole closed before it had
    read its address (a page still loading) is recorded under the browser's name, not its site."""
    want = browser.lower()
    stem = want[:-4] if want.endswith(".exe") else want
    for entry in reversed(dig(payload, "activity_details.closed", []) or []):
        entry = entry or {}
        if not entry.get("tab") or str(entry.get("what", "")).lower() not in (want, stem):
            continue
        try:
            at = datetime.fromisoformat(str(entry.get("at"))).timestamp()
        except (TypeError, ValueError):
            continue
        if at >= since - 2:   # PC Mole writes the time to the second
            return entry
    return None


def _check_closed_reason(sim: Simulator, run: ScenarioRun, what: str, browser: str = "",
                         since: Optional[float] = None) -> None:
    """After PC Mole closed ``what``: the reason must be in the user's state (the tray and "My time" show it).
    For a website, ``browser`` and ``since`` (when the page opened) also accept the tab recorded under the
    browser's name: closed before PC Mole read the page's address."""
    _key, payload, _why = sim.me()
    if payload is None or "closed" not in (dig(payload, "activity_details", {}) or {}):
        run.check("the state says why it was closed", None, "activity_details.closed is not there (PC Mole before 0.8.0, "
                  "or workplace mode)")
        return
    entry = _closed_entry(payload, what)
    note = ""
    if entry is None and browser and since is not None:
        entry = _page_closed_entry(payload, browser, since)
        note = " - recorded under the browser: PC Mole closed the page before it read its address" if entry else ""
    run.check("the state says why it was closed (activity_details.closed)", bool(entry and entry.get("reason")),
              f"{entry.get('at')} {entry.get('what')}: {entry.get('reason')} (rule {entry.get('rule')}, "
              f"{'tab' if entry.get('tab') else 'program'}){note}" if entry else
              f"no entry for {what!r} in {dig(payload, 'activity_details.closed')}", severity="warn")
    run.data["closed_entry"] = entry


def _mine(payload: Any, session_id: int) -> Optional[dict]:
    """This simulator's session in a user's state."""
    for s in (payload or {}).get("sessions") or []:
        if isinstance(s, dict) and s.get("id") == session_id:
            return s
    return None


@scenario("multiseat")
def sc_multiseat(sim: Simulator, run: ScenarioRun, p: dict) -> None:
    """A seat of ASTER or Hydra Multi-Seat: what Windows says about the sessions from this seat (station,
    state, Hydra's flag file and service) next to what PC Mole makes of them - the multiseat software it
    found, this session as a seat in use, its agent, input and the program in front of this seat alone,
    and every other seat. [lock=false: also ask PC Mole to lock this seat - unlocking needs a person; needs a
    token that may send commands] [timeout=45]. Run it on every seat, the first one included."""
    timeout = _num(p, "timeout", 45, 1, 300)
    mine = sim.session_id
    sessions = windows_sessions()
    hydra = hydra_signs()
    console = int(w.WTSGetActiveConsoleSessionId()) if IS_WIN else None
    # The first seat is the session on station "Console". Hydra answers the console's session per seat: from a
    # further seat, Windows names that seat's own session (ALIEN-17-R4); only without a station is that the answer.
    on_console = next((s["id"] for s in sessions if str(s.get("station") or "").lower() == "console"), None)
    first = mine == (on_console if on_console is not None else console)
    run.data.update({"windows_sessions": sessions, "hydra": hydra, "console_session": console, "session": mine})
    here = next((s for s in sessions if s["id"] == mine), None)
    run.check("Windows lists this session", here is not None,
              f"session {mine}: station {here['station']!r}, state {here['state']!r}" if here else
              f"session {mine} is not among {[s['id'] for s in sessions]}")
    in_use = [s for s in sessions if s.get("user")]
    run.note("Windows' sessions with a user: " + ("; ".join(
        f"{s['id']} {s['user']} on {s['station'] or '(no station)'} ({s['state']})" for s in in_use) or "none it tells this account"))
    aster = any(expected_seat(s["state"], s["station"], False) == "aster" for s in sessions)
    software = "hydra" if hydra["on"] else "aster" if aster else None
    run.check("multiseat software is on, as far as this seat can tell", software is not None,
              f"Hydra: flag file {'there' if hydra['flag'] else 'not there'} ({hydra['flag_path']}), service "
              f"{hydra['service_state'] or ('not installed' if hydra['service_installed'] is False else 'unknown')}; "
              f"ASTER: {'a station named Multiseat' if aster else 'no station named Multiseat'}", severity="warn")
    want = expected_seat(here["state"], here["station"], bool(hydra["on"])) if here else None
    run.note(f"this is {'the first seat (the console session)' if first else 'a further seat'}; "
             f"PC Mole should take it for {'a ' + want + ' seat' if want else 'an ordinary session'}")

    status, st = sim.pcmole.request("GET", "/api/status")
    if not run.check("PC Mole's state of the PC can be read", status == 200 and isinstance(st, dict),
                     f"HTTP {status}" + (" - give the simulator a PC Mole token" if status in (401, 403) else "")):
        return
    info = st.get("service_info") or {}
    listed = {s.get("id"): s for s in st.get("sessions") or [] if isinstance(s, dict)}
    run.data["pcmole"] = {"version": info.get("version"), "multiseat": info.get("multiseat"),
                          "agents_connected": info.get("agents_connected"), "sessions": list(listed.values())}
    found = info.get("multiseat")
    hint = ""
    if found != software:
        hint = (" - multiseat.mode off, or the service does not see Hydra's flag file and service" if software and not found
                else " - multiseat.mode names it, or its flag file / service is there for the service only")
    run.check("PC Mole found the same multiseat software", found == software,
              f"PC Mole says {found!r}, this seat sees {software!r}{hint}")
    row = listed.get(mine)
    run.check("PC Mole lists this seat's session", row is not None,
              f"user {row.get('user')!r}, station {row.get('station')!r}" if row else
              f"session {mine} is not among {sorted(k for k in listed if k is not None)}")
    connected = info.get("agents_connected") or []
    sim._check_agent()
    if row:
        run.check("PC Mole takes this seat for one in use", row.get("state") == "active",
                  f"PC Mole: state {row.get('state')!r}, seat {row.get('seat')!r}; Windows: "
                  f"{here['state'] if here else '?'!r} on station {here['station'] if here else '?'!r}"
                  + ("" if row.get("state") == "active" else " - a seat that is not taken as active counts no time"))
        run.check("PC Mole marks it as the seat it is", row.get("seat") == want,
                  f"seat {row.get('seat')!r}, expected {want!r}")
        run.check("this seat has an agent that reports", bool(row.get("agent")) and mine in connected and bool(sim.agent_pids),
                  f"agent in PC Mole's state: {row.get('agent')}, connected sessions: {connected}, "
                  f"{sim.agent_name} here: {sorted(sim.agent_pids) or 'not running'}")
    for other in in_use:
        if other["id"] == mine:
            continue
        theirs = listed.get(other["id"])
        seat = expected_seat(other["state"], other["station"], bool(hydra["on"]))
        label = f"session {other['id']} ({other['user']})"
        if theirs is None:
            run.check(f"{label} is known to PC Mole", False, f"Windows: {other['state']} on {other['station']!r}",
                      severity="warn")
            continue
        run.check(f"{label}: PC Mole takes it for {'a ' + seat + ' seat' if seat else 'what Windows says'}",
                  theirs.get("seat") == seat and (theirs.get("state") == "active") == (other["state"] == "active" or bool(seat)),
                  f"PC Mole: state {theirs.get('state')!r}, seat {theirs.get('seat')!r}; Windows: {other['state']!r} "
                  f"on {other['station']!r}", severity="warn")
        if theirs.get("state") == "active":
            run.check(f"{label} has an agent that reports", bool(theirs.get("agent")),
                      f"agent {theirs.get('agent')}, presence {theirs.get('presence')!r}", severity="warn")

    key, payload, why = sim.me()
    if not key:
        run.check("this user is in PC Mole's state", False, why)
    else:
        _active(run)
        payload, took = sim.poll_me(run, lambda u: (_mine(u, mine) or {}).get("presence") == "active", timeout)
        seat_now = _mine(payload, mine) or {}
        run.check("input at this seat makes this seat's session active", took is not None,
                  f"after {took} s" if took is not None else
                  f"this session's presence is {seat_now.get('presence')!r} ({seat_now.get('presence_reason')})")
        res = run.do("fake_app", {"name": "usersim-seat.exe", "title": f"usersim seat {mine}"})
        if res.get("ok") and res.get("hwnd") and not res.get("focused"):
            run.check("PC Mole sees the program in front of this seat", None, "not tested: the program did not come to "
                      f"the front ({res.get('why_not_focused') or 'something else kept it'})")
        elif res.get("ok") and res.get("hwnd"):
            payload, took = sim.poll_me(run, lambda u: (u.get("app") or "").lower() == "usersim-seat.exe", timeout)
            twice = sum(1 for s in listed.values() if row and s.get("user") == row.get("user")) > 1
            run.check("PC Mole sees the program in front of this seat", took is not None,
                      f"after {took} s" if took is not None else f"PC Mole shows app={dig(payload, 'app')!r}"
                      + (" (the same user at two seats: the state shows one of them)" if twice else ""), severity="warn")
        status, st2 = sim.pcmole.request("GET", "/api/status")
        if status == 200 and isinstance(st2, dict):
            run.data["other_seats_meanwhile"] = [
                {k: s.get(k) for k in ("id", "user", "state", "seat", "presence", "idle_seconds", "agent")}
                for s in st2.get("sessions") or [] if isinstance(s, dict) and s.get("id") != mine]

    if not _bool(p, "lock", False):
        run.note("lock=true also asks PC Mole to lock this seat (a person has to unlock it afterwards)")
        return
    if not key:
        return
    seq0, t0 = sim.events.seq, time.time()
    ok, text, _answer = _command(sim, {"action": "lock", "user": key, "session": mine})
    if not run.check("PC Mole took the lock command", ok, text):
        return
    final, deadline = None, time.monotonic() + 45
    while final is None and time.monotonic() < deadline:
        locks = sim.events.query(seq0, {"kind": "session", "change": "lock"})
        ending = sim.events.query(seq0, {"kind": ["session_ending", "session_end"]})
        final = (locks or ending or [None])[0]
        if final is None:
            run.sleep(1)
    _status, evs = _pcmole_events_since(sim, t0, key)
    failed = [e for e in evs if e.get("kind") == "lock_failed"]
    run.data["lock_events"] = [e for e in evs if e.get("kind") in ("lock_failed", "lock", "logoff")]
    if final is not None and final["kind"] == "session":
        run.check("the seat was locked", True, f"{final['t'] - t0:.1f} s after the command; unlocking needs a person")
    elif final is not None:
        run.check("the seat was locked", False, f"the session is ending instead ({final['kind']})")
    else:
        run.check("the seat was locked", False, "still unlocked after 45 s" + (
            f"; PC Mole reports lock_failed: {failed[0].get('detail')}" if failed else
            "; PC Mole reports no lock_failed either") + " - when a limit asks for the lock, multiseat.lock_fallback "
            "decides (logoff by default): scenario time_up shows that")


@scenario("pause")
def sc_pause(sim: Simulator, run: ScenarioRun, p: dict) -> None:
    """A pause that ends by itself (block with minutes): [minutes=2] [pin=]. Needs a PC Mole token that may
    send commands. Pauses this user for `minutes`, checks that the state and the day's schedule say until when,
    that the user is told and that the event log records who asked - then waits for the pause to end without
    anybody ending it. PC Mole acts on a pause as on used-up time: after the minute of grace the seat is
    locked or logged off (a log off ends the simulator: the rest is then in PC Mole's event log)."""
    minutes = int(_num(p, "minutes", 2, 1, 30))
    pin = p.get("pin")
    key, payload = _limited_me(sim, run)
    if not key:
        return
    if payload.get("blocked"):
        run.check("this user is not paused already", False, f"paused until {dig(payload, 'pause_details.until') or 'somebody ends it'}")
        return
    t0, seq0 = time.time(), sim.events.seq
    _active(run)
    ok, text, answer = _command(sim, {"action": "block", "user": key, "minutes": minutes})
    if not run.check(f"PC Mole took the pause of {minutes} min", ok, text):
        return
    try:
        run.check("the answer says when it ends", bool(answer.get("until")),
                  answer.get("until") or "no 'until' in the answer: PC Mole before 0.8.0 pauses without an end")
        payload, took = sim.poll_me(run, lambda u: u.get("blocked") is True, 20, 1)
        run.check("the state says paused", took is not None, f"blocked={dig(payload, 'blocked')}")
        left = dig(payload, "pause_details.remaining_minutes")
        run.check("the state says until when (pause_details)", bool(dig(payload, "pause_details.until"))
                  and isinstance(left, (int, float)) and minutes - 1 <= left <= minutes,
                  f"until {dig(payload, 'pause_details.until')}, {left} min left")
        status, sch = sim.pcmole.request("GET", f"/api/users/{urllib.parse.quote(key)}/schedule")
        if status == 200 and isinstance(sch, dict):
            run.check("the day's schedule says paused, and until when", sch.get("paused") is True and bool(sch.get("paused_until")),
                      f"paused={sch.get('paused')}, paused_until={sch.get('paused_until')}")
        status, evs = _pcmole_events_since(sim, t0, key)
        mine = [e for e in evs if e.get("kind") == "manual_block"]
        if status == 200:
            run.check("the event log records the pause, and who asked for it (origin)", bool(mine and mine[0].get("origin")),
                      f"{mine[0].get('detail')!r} from {mine[0].get('origin')!r}" if mine else "no manual_block event")
        _user_feedback(sim, run, seq0, True, wait=20, t0=t0)
        if not answer.get("until"):
            return
        payload, took = sim.poll_me(run, lambda u: u.get("blocked") is False, minutes * 60 + 60, 3)
        after = time.time() - t0
        run.check("the pause ended by itself, at its time", took is not None and after >= minutes * 60 - 10,
                  f"after {after:.0f} s (asked for {minutes * 60} s)" if took is not None else
                  f"still paused {after:.0f} s after it began")
        _status, evs = _pcmole_events_since(sim, t0, key)
        over = [e for e in evs if e.get("kind") == "manual_block" and "over" in str(e.get("detail", ""))]
        run.check("the event log says that it ended by itself", bool(over) if took is not None else None,
                  over[0].get("detail") if over else "no such manual_block event")
        acted = sim.events.query(seq0, {"kind": ["session", "session_ending", "session_end"]})
        run.data["seat_meanwhile"] = [{"at": e["at"], "kind": e["kind"], "change": e.get("change")} for e in acted]
        locks = [e for e in acted if e.get("change") == "lock"]
        run.note(f"the seat was locked {locks[0]['t'] - t0:.0f} s into the pause; unlocking needs a person" if locks else
                 "the seat was not locked during the pause (it ended within the grace time, or the action is another)")
    finally:
        _key, payload, _why = sim.me()
        if payload is not None and payload.get("blocked"):
            ok, text, _a = _command(sim, {"action": "unblock", "user": key}, pin)
            run.check("the pause was ended (it had not ended by itself)", ok, text + ("" if ok else
                      " - end it in Home Assistant (the parent PIN may be needed: pin=)"))


def _page_get(sim: Simulator, base: str, path: str, link: Optional[str] = None) -> tuple:
    return sim.pcmole.raw("GET", base + path, token=link, timeout=5)


@scenario("my_time")
def sc_my_time(sim: Simulator, run: ScenarioRun, p: dict) -> None:
    """The "My time" page of a limited user (parental mode): the server on 127.0.0.1 only, nothing without
    a link, the figures of the link's owner next to PC Mole's state, the reasons of what was closed, the
    download - and with secret=<the base32 secret of one amount of time_limits.offline_codes> a code for
    more time: typed in, granted once, refused the second time. [request=false: also ask for more time and
    withdraw nothing - a parent sees the request] [restore=true: take the code's bonus back] [port=47393]
    [pin=]. Needs a PC Mole token that may send commands (the link comes from the my_page_link command)."""
    key, payload = _limited_me(sim, run)
    if not key:
        return
    pin = p.get("pin")
    base = f"http://127.0.0.1:{int(_num(p, 'port', MY_DATA_PORT, 1, 65535))}"
    status, page = _page_get(sim, base, "/me")
    if not run.check('the "My time" server answers on this PC', status == 200 and "<title" in str(page).lower(),
                     f"HTTP {status}" if status else "nothing answers (time_limits.my_time off, another my_time_port, "
                     "or PC Mole before 0.8.0)"):
        return
    status, _ = _page_get(sim, base, "/api/me")
    run.check("no figures without a link", status == 401, f"HTTP {status}")
    status, _ = _page_get(sim, base, "/api/me", "usersim-not-a-link")
    run.check("no figures with something that is no link", status == 401, f"HTTP {status}")
    status, _ = sim.pcmole.raw("POST", base + "/api/me/code", {"code": "000000"}, timeout=5)
    run.check("no code is taken without a link", status == 401, f"HTTP {status}")
    status, _ = _page_get(sim, base, "/api/users")
    run.check("the server serves nothing else", status == 404, f"HTTP {status}")
    for ip in local_ipv4s():
        status, _ = sim.pcmole.raw("GET", f"http://{ip}:{base.rsplit(':', 1)[1]}/me", timeout=3)
        run.check(f"the page cannot be reached on {ip}", status == 0, f"HTTP {status}" if status else "refused")

    ok, text, answer = _command(sim, {"action": "my_page_link", "user": key})
    if not ok:
        if _not_known(answer):
            run.check("a link to the page", None, "PC Mole does not know my_page_link (before 0.8.0): the page is "
                      "opened from the tray only")
        else:
            run.check("PC Mole made a link to the page", False, text)
        return
    link = urllib.parse.parse_qs(urllib.parse.urlsplit(str(answer.get("url"))).query).get("t", [""])[0]
    run.check("PC Mole made a link to the page", bool(link) and str(answer.get("url")).startswith(base + "/me?"),
              f"{str(answer.get('url')).split('?')[0]}?t=... (works for {answer.get('hours')} h)")
    status, mine = _page_get(sim, base, "/api/me", link)
    if not run.check("the link shows this user's figures", status == 200 and isinstance(mine, dict)
                     and mine.get("user") == key and mine.get("kind") == "time",
                     f"HTTP {status}: user {dig(mine, 'user')!r}, kind {dig(mine, 'kind')!r}"):
        return
    _key, payload, _why = sim.me()
    payload = payload or {}
    run.data["page"] = {k: mine.get(k) for k in ("status", "state", "limit_minutes", "used_minutes", "remaining_minutes",
                                                 "bonus_minutes", "weekly_remaining_minutes", "out_of_time",
                                                 "limiting_factor", "offline_codes", "request_options", "profile")}
    run.note(f"the page says: {mine.get('status')!r}")

    def close(a: Any, b: Any, tolerance: float = 1.5) -> bool:
        if a is None or b is None:
            return a is None and b is None
        return abs(float(a) - float(b)) <= tolerance

    run.check("the page's figures are those of PC Mole's state",
              close(mine.get("remaining_minutes"), payload.get("remaining_minutes"))
              and close(mine.get("used_minutes"), dig(payload, "limit_details.used_minutes"))
              and mine.get("limit_minutes") == payload.get("limit_minutes"),
              f"page: limit {mine.get('limit_minutes')}, used {mine.get('used_minutes')}, left {mine.get('remaining_minutes')}; "
              f"state: limit {payload.get('limit_minutes')}, used {dig(payload, 'limit_details.used_minutes')}, "
              f"left {payload.get('remaining_minutes')}")
    problem = spans_problem(dig(mine, "schedule.spans"))
    run.check("the page has the day's schedule", problem is None, problem or
              ", ".join(f"{s['from']}-{s['to']} {s['kind']}" for s in dig(mine, "schedule.spans", [])))
    closed_state = dig(payload, "activity_details.closed", []) or []
    closed_page = mine.get("closed") or []
    run.check("what was closed, and why, is on the page (newest first)",
              len(closed_page) == len(closed_state) and (not closed_page or closed_page[0] == closed_state[-1]),
              f"{len(closed_page)} on the page, {len(closed_state)} in the state"
              + (f"; newest: {closed_page[0].get('what')}: {closed_page[0].get('reason')}" if closed_page else
                 " (nothing was closed lately: scenario blocked_app or blocked_site first shows one)"))
    labels = mine.get("labels") or {}
    run.check("the page gets its texts in the language in force", isinstance(labels, dict) and len(labels) >= 10,
              f"{len(labels)} texts, e.g. " + ", ".join(repr(v) for v in list(labels.values())[:3]), severity="warn")
    status, export = _page_get(sim, base, "/api/me/export?days=7", link)
    run.check("the download holds this user's days", status == 200 and dig(export, "user") == key
              and dig(export, "to") == payload.get("date"),
              f"HTTP {status}: {len(dig(export, 'days', []) or [])} day(s) with something recorded, from "
              f"{dig(export, 'from')} to {dig(export, 'to')}")
    status, text = sim.pcmole.raw("GET", base + "/api/me/export?days=7&format=csv", token=link, timeout=5, text_limit=MAX_BODY)
    rows = csv_rows(text) if status == 200 else []
    run.check("the download as CSV", bool(rows) and rows[0] == ["date", "kind", "name", "minutes"]
              and all(len(r) == 4 for r in rows), f"HTTP {status}: {len(rows)} rows")
    status, _ = sim.pcmole.raw("POST", f"{base}/api/me/code?token={link}", {"code": "12345"}, timeout=5)
    run.check("a request that changes something takes the link in its header only", status == 401, f"HTTP {status}")

    if _bool(p, "request", False):
        options = mine.get("request_options") or []
        if not options:
            run.check("asking for more time", None, "no amounts on offer (time_limits.time_requests)")
        else:
            status, result = sim.pcmole.raw("POST", base + "/api/me/request", {"minutes": options[0]}, link, timeout=5)
            run.check(f"asking for {options[0]} more minutes from the page", status == 200 and bool(dig(result, "ok")),
                      f"HTTP {status}: {dig(result, 'message')}")
            if dig(result, "ok"):
                payload, took = sim.poll_me(run, lambda u: (u.get("time_request_minutes") or 0) > 0, 15, 1)
                run.check("the request is in PC Mole's state (Home Assistant asks the parent)", took is not None,
                          f"time_request_minutes={dig(payload, 'time_request_minutes')}")
                run.note("the request waits for a parent's answer; it expires by itself")

    secret = _str(p, "secret", None)
    if not mine.get("offline_codes"):
        run.check("codes for more time", None, "not set up on this PC (time_limits.offline_codes)")
        return
    status, result = sim.pcmole.raw("POST", base + "/api/me/code", {"code": "12345"}, link, timeout=5)
    run.check("what is no six-digit code is refused (and does not count as a wrong one)",
              status == 200 and dig(result, "ok") is False, f"HTTP {status}: {dig(result, 'message')}")
    if not secret:
        run.note("secret=<base32 secret of one amount> also redeems a code, as from a parent's authenticator app")
        return
    try:
        code = totp_code(secret, time.time())
    except (ValueError, TypeError) as exc:
        raise UsageError(f"secret is not base32: {exc}")
    before = float(payload.get("bonus_local_minutes") or 0)
    t0 = time.time()
    status, result = sim.pcmole.raw("POST", base + "/api/me/code", {"code": code}, link, timeout=5)
    granted = status == 200 and bool(dig(result, "ok"))
    run.check("a code from the secret is taken", granted, f"HTTP {status}: {dig(result, 'message')}"
              + ("" if granted else " - the secret of this PC? the clocks of the PC and of the phone within two minutes? "
                 "A code grants nothing while bedtime, the hours or a pause keep the user off"))
    if not granted:
        return
    try:
        payload, took = sim.poll_me(run, lambda u: float(u.get("bonus_local_minutes") or 0) > before, 15, 1)
        got = float(dig(payload, "bonus_local_minutes") or 0) - before
        run.check("the minutes of the code were added to today", took is not None,
                  f"+{got:g} min (bonus {before:g} -> {dig(payload, 'bonus_local_minutes')})")
        run.data["code_minutes"] = got
        status, result = sim.pcmole.raw("POST", base + "/api/me/code", {"code": code}, link, timeout=5)
        run.check("the same code does not work a second time", status == 200 and dig(result, "ok") is False,
                  f"HTTP {status}: {dig(result, 'message')}")
        status, evs = _pcmole_events_since(sim, t0, key)
        hit = [e for e in evs if e.get("kind") == "offline_code"]
        if status == 200:
            run.check("the event log records the code, and that it came from the page", bool(hit and hit[0].get("origin")),
                      f"{hit[0].get('detail')!r} from {hit[0].get('origin')!r}" if hit else "no offline_code event")
    finally:
        if _bool(p, "restore", True):
            ok, text, _a = _command(sim, {"action": "set_bonus", "user": key, "minutes": before}, pin)
            run.check("the bonus of the code was taken back", ok, text)


@scenario("reports")
def sc_reports(sim: Simulator, run: ScenarioRun, p: dict) -> None:
    """The day as a schedule and the export, next to PC Mole's state: GET /api/users/<user>/schedule (spans
    that cover the day, the one of this minute agreeing with whether the PC is open to the user, the same
    figures as the state) and GET /api/users/<user>/export as JSON and as CSV (today's row, the same total).
    [days=7]. In workplace mode: the export only (every read needs a token there)."""
    days = int(_num(p, "days", 7, 1, 366))
    key, payload, why = sim.me()
    if not key:
        run.check("this user's state can be read", False, why)
        return
    mode = sim.pcmole_mode()
    q = urllib.parse.quote(key)
    status, sch = sim.pcmole.request("GET", f"/api/users/{q}/schedule")
    if status == 404:
        run.check("the day's schedule", None, "PC Mole does not serve it (before 0.8.0)")
    elif run.check("the day's schedule can be read", status == 200 and isinstance(sch, dict), f"HTTP {status}"):
        run.data["schedule"] = sch
        if not payload.get("managed") or mode == "workplace":
            run.check("nothing closes the day of somebody without limits", sch.get("managed") is False and not sch.get("spans"),
                      f"managed={sch.get('managed')}, {len(sch.get('spans') or [])} spans")
        else:
            problem = spans_problem(sch.get("spans"))
            run.check("the spans cover the day, each open or closed for a reason", problem is None, problem or
                      ", ".join(f"{s['from']}-{s['to']} {s['kind']}" for s in sch["spans"]))
            _key, payload, _why = sim.me()
            payload = payload or {}
            out = bool(payload.get("out_of_time"))
            run.check("'allowed now' is what the state says", sch.get("allowed_now") == (not out),
                      f"schedule allowed_now={sch.get('allowed_now')} ({sch.get('limiting_factor')}), state "
                      f"out_of_time={out} ({payload.get('limiting_factor')})")
            try:
                now = datetime.fromisoformat(str(sch.get("now")))
                span = span_at(sch.get("spans"), now.hour * 60 + now.minute) if problem is None else None
            except ValueError:
                span = None
            if span is not None:
                factor = sch.get("limiting_factor")
                agrees = factor not in ("bedtime", "hours") if span["allowed"] else (factor == span["kind"] or not sch.get("enforcing"))
                run.check("the span of this minute agrees with why the PC is open or closed", agrees,
                          f"{span['from']}-{span['to']} is {span['kind']}; limiting factor {factor!r}, "
                          f"enforcing {sch.get('enforcing')}", severity="warn")
            same = (abs(float(sch.get("used_minutes") or 0) - float(dig(payload, "limit_details.used_minutes") or 0)) <= 1.5
                    and sch.get("limit_minutes") == payload.get("limit_minutes")
                    and sch.get("profile") == payload.get("profile") and bool(sch.get("paused")) == bool(payload.get("blocked")))
            run.check("the schedule's figures are those of the state (limit, used, profile, paused)", same,
                      f"schedule: limit {sch.get('limit_minutes')}, used {sch.get('used_minutes')}, profile "
                      f"{sch.get('profile')!r}, paused {sch.get('paused')}; state: limit {payload.get('limit_minutes')}, used "
                      f"{dig(payload, 'limit_details.used_minutes')}, profile {payload.get('profile')!r}, "
                      f"paused {payload.get('blocked')}")
            ends, left = sch.get("time_ends_at"), payload.get("remaining_minutes")
            if ends and isinstance(left, (int, float)) and not out:
                try:
                    ahead = (datetime.fromisoformat(ends) - datetime.fromisoformat(str(sch.get("now")))).total_seconds() / 60
                    run.check("'the time ends at' is ahead, and no later than what is left of today allows",
                              0 <= ahead <= float(left) + 3,
                              f"ends at {ends}: {ahead:.0f} min ahead; {left} min left of today (the week's time, "
                              "bedtime and the allowed hours can end it sooner)", severity="warn")
                except ValueError:
                    pass
            run.note(f"profile {sch.get('profile')!r}; bedtime {sch.get('bedtime')}, wake {sch.get('wake')}; time ends at "
                     f"{sch.get('time_ends_at')}; opens again at {sch.get('next_open_at')}")
    status, export = sim.pcmole.request("GET", f"/api/users/{q}/export?days={days}")
    if status == 404:
        run.check("the export", None, "PC Mole does not serve it (before 0.8.0)")
        return
    if not run.check("the export can be read", status == 200 and isinstance(export, dict), f"HTTP {status}"):
        return
    _key, payload, _why = sim.me()
    payload = payload or {}
    rows = export.get("days") or []
    today = export_day(export, str(payload.get("date")))
    run.data["export"] = {"from": export.get("from"), "to": export.get("to"), "days": len(rows), "today": today}
    run.check("the export is this user's, up to today", export.get("user") == key and export.get("to") == payload.get("date")
              and len(rows) <= days, f"user {export.get('user')!r}, {export.get('from')} to {export.get('to')}, "
              f"{len(rows)} day(s) with something recorded")
    if today is None:
        run.check("today is in the export", None, "nothing recorded today yet (run scenario measure first)")
    elif mode != "workplace":
        run.check("today's total is the state's used time", abs(float(today.get("total_minutes") or 0)
                                                               - float(payload.get("used_minutes") or 0)) <= 1.5,
                  f"export {today.get('total_minutes')} min, state {payload.get('used_minutes')} min")
    else:
        work = today.get("work") or {}
        run.check("today's work and other time are the state's",
                  abs(float(work.get("work") or 0) - float(payload.get("work_minutes") or 0)) <= 1.5
                  and abs(float(work.get("other") or 0) - float(payload.get("other_minutes") or 0)) <= 1.5,
                  f"export {work}, state work {payload.get('work_minutes')}, other {payload.get('other_minutes')}")
    status, text = sim.pcmole.request("GET", f"/api/users/{q}/export?days={days}&format=csv", text_limit=MAX_BODY)
    table = csv_rows(text) if status == 200 and isinstance(text, str) else []
    ok = bool(table) and table[0] == ["date", "kind", "name", "minutes"] and all(len(r) == 4 for r in table)
    run.check("the export as CSV: date, kind, name, minutes", ok, f"HTTP {status}: {len(table)} rows")
    if ok and today is not None:
        total = [r for r in table if r[0] == today["date"] and r[1] == "total"]
        run.check("the CSV has the same total for today", bool(total) and abs(float(total[0][3]) - float(today.get("total_minutes") or 0)) < 0.05,
                  f"CSV {total[0][3] if total else 'no total row'}, JSON {today.get('total_minutes')}")
    status, _ = sim.pcmole.request("GET", f"/api/users/{q}/export?days=1", auth=False)
    if mode == "workplace":
        run.check("the export needs a token (workplace)", status in (401, 403), f"HTTP {status}")


def _plain_site(entries: Any) -> Optional[str]:
    for entry in entries or []:
        text = str(entry).strip().lower()
        if text and "*" not in text and "/" not in text and "." in text and " " not in text:
            return text
    return None


@scenario("focus")
def sc_focus(sim: Simulator, run: ScenarioRun, p: dict) -> None:
    """Focus mode from the seat: [minutes=10] [app=usersim-game.exe: a program that is not allowed]
    [allowed=: a program that is, default the first of focus.allow_apps] [allow_site=: an allowed website,
    default the first of focus.allow_sites] [url=: a website that is not allowed] [browser=edge] [timeout=90]
    [stay=25: seconds an allowed program is watched] [pin=]. Starts focus mode (or uses the one that is on), then: the program that is not allowed is closed
    and the state says why; the allowed one stays; a new tab opened next to an allowed page costs the tab and
    not the browser; the website that is not allowed is closed. Ends focus mode again. Needs a PC Mole token
    that may send commands; with a focus mode that pauses the time limit, starting it needs the parent PIN."""
    key, payload = _limited_me(sim, run)
    if not key:
        return
    pin = p.get("pin")
    timeout = _num(p, "timeout", 90, 10, MAX_WAIT)
    minutes = int(_num(p, "minutes", 10, 2, 240))
    browser = _str(p, "browser", "edge")
    started = False
    t0, seq0 = time.time(), sim.events.seq
    own = own_exe_name()
    if payload.get("focus_active"):
        run.note(f"focus mode is on already ({dig(payload, 'focus_details.source')}): used as it is, and left on - "
                 f"it may close the simulator's own window ({own}) when that comes to the front")
    else:
        # Focus mode would close the simulator's own window when it comes to the front between the steps (ALIEN-17-R4:
        # it did, and the run was lost): this focus period allows it. An extra allow-list is a grant for PC Mole,
        # which needs the parent PIN where one is set: without pin=, focus mode starts without it, and a note says so.
        ok, text, answer = _command(sim, {"action": "focus", "user": key, "minutes": minutes, "allow": [own]}, pin)
        if not ok and not pin and "pin" in str(answer.get("error", "")).lower():
            ok, text, _a = _command(sim, {"action": "focus", "user": key, "minutes": minutes})
            if ok:
                run.note(f"focus mode started without allowing the simulator ({own}): that needs the parent PIN (pin=); "
                         "PC Mole may close the simulator's own window when it comes to the front")
        if not run.check(f"focus mode started for {minutes} min", ok, text):
            return
        started = True
    try:
        payload, took = sim.poll_me(run, lambda u: u.get("focus_active") is True, 20, 1)
        if not run.check("the state says focus mode is on", took is not None,
                         f"until {dig(payload, 'focus_details.until')}, {dig(payload, 'focus_remaining_minutes')} min left"):
            return
        details = dig(payload, "focus_details", {}) or {}
        run.data["focus"] = details
        if started:
            _user_feedback(sim, run, seq0, True, wait=15, t0=t0)
            status, sch = sim.pcmole.request("GET", f"/api/users/{urllib.parse.quote(key)}/schedule")
            if status == 200 and isinstance(sch, dict):
                manual = [f for f in sch.get("focus") or [] if f.get("source") == "manual"]
                run.check("the day's schedule shows the focus period", bool(manual),
                          f"{manual[0].get('from')}-{manual[0].get('to')}" if manual else f"focus: {sch.get('focus')}")
        _active(run)
        # a program that is not allowed
        name = valid_exe_name(_str(p, "app", "usersim-game.exe"))
        seq1, t1 = sim.events.seq, time.time()
        res = run.do("fake_app", {"name": name, "title": "usersim focus test"})
        if res.get("id"):
            hits = sim.events.wait(seq1, {"kind": "process_exit", "id": res["id"]}, timeout)
            run.check(f"{name} (not allowed) is closed", bool(hits),
                      f"after {hits[0]['after_s']} s: {hits[0]['meaning']}" if hits else f"still running after {timeout:g} s")
            if hits:
                _check_closed_reason(sim, run, name)
                _check_close_logged(sim, run, t1, key, name, True)
        # a program that is allowed
        allowed = _str(p, "allowed", None) or next((str(a) for a in details.get("allow_apps") or []
                                                    if "*" not in str(a) and "?" not in str(a)), None)
        if not allowed:
            run.check("an allowed program stays open", None, "no program is allowed by name (focus.allow_apps); allowed=name.exe")
        else:
            allowed = valid_exe_name(allowed if allowed.lower().endswith(".exe") else allowed + ".exe")
            seq1 = sim.events.seq
            res = run.do("fake_app", {"name": allowed, "title": "usersim allowed in focus mode"})
            if res.get("id"):
                stay = _num(p, "stay", 25, 3, 600)
                hits = sim.events.wait(seq1, {"kind": "process_exit", "id": res["id"]}, stay)
                run.check(f"{allowed} (allowed) stays open", not hits, f"closed after {hits[0]['after_s']} s: "
                          f"{hits[0]['meaning']}" if hits else f"still running after {stay:g} s")
                run.do("close", {"id": res["id"]})
        # a new tab next to an allowed page: the tab goes, the browser stays (0.8.0)
        site = _str(p, "allow_site", None) or _plain_site(details.get("allow_sites"))
        if not site:
            run.check("a new tab costs the tab, not the browser", None, "no website is allowed by name "
                      "(focus.allow_sites); allow_site=example.org")
        else:
            seq1 = sim.events.seq
            res = run.do("open_url", {"url": check_url(site), "browser": browser})
            if not res.get("ok") or not res.get("id"):
                run.check("the allowed page opened", False, brief(res))
            else:
                end = time.monotonic() + 20
                page = page_core(window_title(res["hwnd"]))
                while not page and time.monotonic() < end and w.IsWindow(res["hwnd"]):
                    run.sleep(0.5)
                    page = page_core(window_title(res["hwnd"]))
                run.sleep(8)   # long enough for PC Mole to have looked at the page
                if not w.IsWindow(res["hwnd"]) or not page:
                    run.check(f"the allowed page ({site}) stays open", False, "the window closed" if not w.IsWindow(res["hwnd"])
                              else "the page has no title (did it load?)")
                else:
                    run.check(f"the allowed page ({site}) stays open", True, repr(page))
                    seq2 = sim.events.seq
                    run.do("focus", {"id": res["id"]})
                    run.do("keys", {"keys": "ctrl+t"})
                    verdict, how, end = None, "", time.monotonic() + timeout
                    left = False
                    while verdict is None and time.monotonic() < end:
                        run.sleep(0.5)
                        if sim.events.query(seq2, {"kind": "window_closed", "id": res["id"]}) or not w.IsWindow(res["hwnd"]):
                            verdict, how = False, "the whole browser window was closed"
                            break
                        now_page = page_core(window_title(res["hwnd"]))
                        if now_page != page:
                            left = True
                        elif left:
                            verdict, how = True, f"the new tab was closed; {page!r} is back in front"
                    if verdict is None and not left:
                        run.check("a new tab costs the tab, not the browser", None, "Ctrl+T opened no new tab in that window")
                    else:
                        run.check("a new tab costs the tab, not the browser", bool(verdict), how or
                                  f"the new tab is still open after {timeout:g} s ({window_title(res['hwnd'])!r})")
                    run.data["new_tab_titles"] = [e.get("new") for e in sim.events.query(seq2, {"kind": "title_changed", "id": res["id"]})]
                run.do("close", {"id": res["id"]})
        # a website that is not allowed
        if p.get("url"):
            url = check_url(p.get("url"))
            seq1, t1 = sim.events.seq, time.time()
            res = run.do("open_url", {"url": url, "browser": browser})
            if not res.get("ok") or not res.get("id"):
                run.check("the page that is not allowed opened", False, brief(res))
            else:
                end = time.monotonic() + 15
                page = page_core(window_title(res["hwnd"]))
                while not page and time.monotonic() < end and w.IsWindow(res["hwnd"]):
                    run.sleep(0.5)
                    page = page_core(window_title(res["hwnd"]))
                seq2, gone, end = sim.events.seq, None, time.monotonic() + timeout
                while gone is None and time.monotonic() < end:
                    if sim.events.query(seq1, {"kind": "window_closed", "id": res["id"]}):
                        gone = "the window closed"
                    elif page and any(page_core(e.get("new", "")) != page
                                      for e in sim.events.query(seq2, {"kind": "title_changed", "id": res["id"]})):
                        gone = "the tab closed"
                    else:
                        run.sleep(0.5)
                run.check(f"{url_host(url)} (not allowed) is closed", gone is not None,
                          f"{gone} {time.time() - t1:.0f} s after it opened" if gone else f"still open after {timeout:g} s")
                if gone:
                    _check_closed_reason(sim, run, url_host(url), browser=res.get("name") or "", since=t1)
    finally:
        if started:
            ok, text, _a = _command(sim, {"action": "focus_off", "user": key}, pin)
            run.check("focus mode ended again", ok, text + ("" if ok else " - it ends by itself at its time"))


@scenario("agent_required")
def sc_agent_required(sim: Simulator, run: ScenarioRun, p: dict) -> None:
    """agent.required: a limited user who keeps PC Mole's agent from running must not keep a usable seat.
    Ends every agent that starts in this session, for up to [timeout=300] seconds, and waits for the seat to
    be locked (or logged off - that ends the simulator; PC Mole's event log has the rest). Checks the
    agent_required event and what the user was told. Leaves a tamper flag (agent_killed) and a locked seat.
    [force=false: run although agent.required is off or the user has no rules]."""
    timeout = _num(p, "timeout", 300, 60, MAX_WAIT)
    force = _bool(p, "force", False)
    status, st = sim.pcmole.request("GET", "/api/status")
    required = dig(st, "service_info.agent_required") if status == 200 else None
    if required is None:
        run.check("agent.required can be read", None, f"HTTP {status}: PC Mole before 0.8.0, or the state needs a token")
    elif required == "off":
        run.check("agent.required is on", False, "agent.required: off - a seat without an agent is left as it is "
                  "(the time goes on counting; rules have nothing to act on)", severity="warn")
        if not force:
            return
    key, payload = _limited_me(sim, run)
    if not key:
        return
    needs = bool(payload.get("rules")) or bool(payload.get("blocked_count")) or bool(payload.get("focus_active"))
    run.check("this user has rules, blocked items or focus mode (what the agent enforces)", needs,
              f"{len(payload.get('rules') or {})} rule(s), {payload.get('blocked_count')} blocked item(s), "
              f"focus {payload.get('focus_active')}" + ("" if needs else ": such a seat is left alone"), severity="warn")
    if not needs and not force:
        return
    sim._check_agent()
    if not sim.agent_pids:
        run.note("no agent runs here already")
    t0, seq0, kills = time.time(), sim.events.seq, 0
    _active(run)
    final, deadline = None, time.monotonic() + timeout
    while final is None and time.monotonic() < deadline:
        sim._check_agent()
        if sim.agent_pids:
            res = run.do("kill_agent")
            kills += 1
            if not res.get("ok") and kills == 1:
                run.check("Windows let this user end the agent", False, brief(res, ("results", "error")))
                return
        locks = sim.events.query(seq0, {"kind": "session", "change": "lock"})
        ending = sim.events.query(seq0, {"kind": ["session_ending", "session_end"]})
        final = (locks or ending or [None])[0]
        if final is None:
            run.sleep(2)
    what = "logged off" if required == "logoff" else "locked"
    run.check(f"the seat without an agent was {what}", final is not None,
              f"{final['kind']} {final.get('change') or ''} {final['t'] - t0:.0f} s after the first agent was ended "
              f"({kills} ended in all)" if final else f"still usable after {timeout:g} s ({kills} agent(s) ended)")
    run.data["agents_ended"] = kills
    status, evs = _pcmole_events_since(sim, t0, key)
    hit = [e for e in evs if e.get("kind") == "agent_required"]
    if status == 200:
        run.check("PC Mole's event log says why (agent_required)", bool(hit) if final is not None else None,
                  hit[0].get("detail") if hit else "no agent_required event")
    _user_feedback(sim, run, seq0, final is not None, wait=10, t0=t0)
    run.note("the agent was ended more than twice: PC Mole flags tampering (agent_killed) until a parent clears it; "
             "unlocking the seat needs a person")


@scenario("bounds")
def sc_bounds(sim: Simulator, run: ScenarioRun, p: dict) -> None:
    """Minutes that come through the API are bounded where they are stored, and the event log records who
    asked: sets today's bonus to a thousand million minutes and to minus as many (a day either way is
    kept), sends what is no number, asks for a pause of a thousand million minutes and for as long a focus
    period (refused) - and puts the bonus back. [pin=]. Needs a PC Mole token that may send commands."""
    key, payload = _limited_me(sim, run)
    if not key:
        return
    pin = p.get("pin")
    before = float(payload.get("bonus_local_minutes") or 0)
    was_blocked, was_focus = bool(payload.get("blocked")), bool(payload.get("focus_active"))
    huge = 10 ** 9
    t0 = time.time()
    ok, text, _a = _command(sim, {"action": "set_bonus", "user": key, "minutes": huge}, pin)
    if not run.check("PC Mole took a bonus of a thousand million minutes", ok, text + ("" if ok else
                     " (granting needs the parent PIN: pin=)")):
        return
    try:
        payload, took = sim.poll_me(run, lambda u: float(u.get("bonus_local_minutes") or 0) != before, 15, 1)
        got = float(dig(payload, "bonus_local_minutes") or 0)
        run.check("... and kept a day of it at most", took is not None and 0 < got <= 1440, f"bonus today: {got:g} min")
        ok, text, _a = _command(sim, {"action": "set_bonus", "user": key, "minutes": -huge}, pin)
        payload, took = sim.poll_me(run, lambda u: float(u.get("bonus_local_minutes") or 0) < 0, 15, 1)
        got = float(dig(payload, "bonus_local_minutes") or 0)
        run.check("a bonus of minus a thousand million minutes takes a day at most", ok and took is not None and -1440 <= got < 0,
                  f"{text}; bonus today: {got:g} min")
        ok, text, _a = _command(sim, {"action": "set_bonus", "user": key, "minutes": "nan"}, pin)
        _key, payload, _why = sim.me()
        still = float(dig(payload, "bonus_local_minutes") or 0)
        run.check("what is no number is refused, and changes nothing", not ok and still == got, f"{text}; bonus today: {still:g} min")
        status, evs = _pcmole_events_since(sim, t0, key)
        mine = [e for e in evs if e.get("kind") == "bonus_set"]
        if status == 200:
            run.check("the event log records who asked (origin)", bool(mine) and all(e.get("origin") for e in mine),
                      "; ".join(f"{e.get('detail')} from {e.get('origin')!r}" for e in mine[:3]) or "no bonus_set event")
        if not was_blocked:
            ok, text, _a = _command(sim, {"action": "block", "user": key, "minutes": huge})
            run.check("a pause of a thousand million minutes is refused", not ok, text)
        if not was_focus:
            ok, text, _a = _command(sim, {"action": "focus", "user": key, "minutes": huge}, pin)
            run.check("a focus period of a thousand million minutes is refused", not ok, text)
    finally:
        ok, text, _a = _command(sim, {"action": "set_bonus", "user": key, "minutes": before}, pin)
        run.check(f"today's bonus put back ({before:g} min)", ok, text)
        _key, payload, _why = sim.me()
        if payload is not None and payload.get("blocked") and not was_blocked:
            ok, text, _a = _command(sim, {"action": "unblock", "user": key}, pin)
            run.check("the pause that was not refused was ended", ok, text)
        if payload is not None and payload.get("focus_active") and not was_focus:
            ok, text, _a = _command(sim, {"action": "focus_off", "user": key}, pin)
            run.check("the focus period that was not refused was ended", ok, text)


@scenario("delta_push")
def sc_delta_push(sim: Simulator, run: ScenarioRun, p: dict) -> None:
    """Pushes with changes only (/api/ws?delta=1, what Home Assistant asks for since 0.8.0): listens for
    [seconds=70] while a program comes to the front and goes again. The first state must be whole, the next
    ones partial; a partial one must arrive also when nothing changed (the sign of life), the user's part
    must arrive when the program in front changes, a whole state must come about once a minute - and the
    state put together from the parts must be the one the API serves. In workplace mode with a token."""
    seconds = _num(p, "seconds", 70, 10, 600)
    key, _payload, why = sim.me()
    if not key:
        run.check("this user's state can be read", False, why)
        return
    base = sim.pcmole.base()
    if not base:
        run.check("PC Mole's API answers on this PC", False, "nothing on 127.0.0.1:47392")
        return
    try:
        ws = StateSocket(base, sim.pcmole.token, delta=True)
    except (OSError, ValueError) as exc:
        run.check("the WebSocket opens", False, f"{type(exc).__name__}: {exc}")
        return
    known: dict = {}
    seen: list = []
    hello: Any = None
    app_seen, res = None, {}
    try:
        try:
            hello = ws.read(10)
        except ConnectionError as exc:
            hello = str(exc)
        run.check("the WebSocket opens", isinstance(hello, dict) and hello.get("type") == "hello",
                  f"hello: writable={dig(hello, 'writable')}, version {dig(hello, 'status.version')}")
        _active(run)
        t0 = time.monotonic()
        app_at = None
        while time.monotonic() - t0 < seconds:
            if app_at is None and time.monotonic() - t0 >= min(20.0, seconds / 3):
                res = run.do("fake_app", {"name": "usersim-delta.exe", "title": "usersim delta"})
                app_at = time.monotonic()
            try:
                message = ws.read(2)
            except ConnectionError as exc:
                run.check("the connection stays open", False, str(exc))
                break
            if not isinstance(message, dict) or message.get("type") != "state":
                continue
            known = merge_state(known, message)
            at = time.monotonic() - t0
            seen.append({"t": round(at, 1), "partial": message.get("partial") is True, "pc": "pc" in message,
                         "users": sorted(message.get("users") or {}), "bytes": len(json.dumps(message))})
            if app_at is not None and app_seen is None and key in (message.get("users") or {}) \
                    and (dig(message, ["users", key, "app"]) or "").lower() == "usersim-delta.exe":
                app_seen = time.monotonic() - app_at
    finally:
        ws.close()
    run.data["pushes"] = seen[:200]
    if not seen:
        run.check("state pushes arrive", False, f"none in {seconds:g} s")
        return
    partial = [s for s in seen if s["partial"]]
    whole = [s for s in seen if not s["partial"]]
    run.check("the first state is whole", not seen[0]["partial"], f"{seen[0]}")
    if not partial:
        run.check("later states are partial", False if version_at_least(dig(hello, "status.version"), 0, 8) else None,
                  f"{len(whole)} whole states, no partial one (PC Mole before 0.8.0 sends every state whole)")
        return
    run.check("later states are partial", len(partial) >= len(seen) - 1 - int(seconds // 50) - 1,
              f"{len(partial)} partial and {len(whole)} whole in {seconds:g} s")
    gaps = [b["t"] - a["t"] for a, b in zip(seen, seen[1:])]
    run.check("a state arrives regularly, also when nothing changed", max(gaps, default=0) <= 20,
              f"{len(seen)} states, the longest wait {max(gaps, default=0):.1f} s (api.push_interval_seconds, 5 by default)")
    empty = [s for s in partial if not s["users"] and not s["pc"]]
    run.note(f"{len(empty)} of {len(partial)} partial states carried nothing but the sign of life; a partial state is "
             f"{sum(s['bytes'] for s in partial) // len(partial)} bytes on average, a whole one "
             f"{sum(s['bytes'] for s in whole) // max(1, len(whole))}")
    if res.get("ok") and app_seen is None and not res.get("focused"):
        # the program never got the front (a window nobody asked for kept it): nothing changed to push
        front = res.get("why_not_focused") or window_info(foreground_window()).get("exe")
        run.check("the user's part arrives when the program in front changes", None,
                  f"not tested: the program did not come to the front ({front or 'something else had it'})")
    elif res.get("ok"):
        run.check("the user's part arrives when the program in front changes", app_seen is not None,
                  f"{app_seen:.1f} s after it came to the front" if app_seen is not None else "not within the time")
    if seconds >= 65:
        run.check("a whole state comes about once a minute", len(whole) >= 2, f"{len(whole)} whole state(s) at "
                  + ", ".join(f"{s['t']:g} s" for s in whole))
    run.check("every user is named with a partial state (users_all)", key in (known.get("users") or {}),
              f"users put together: {sorted(known.get('users') or {})}")
    status, users = sim.pcmole.request("GET", "/api/users")
    if status == 200 and isinstance(users, dict):
        mine, theirs = dig(known, ["users", key], {}) or {}, users.get(key) or {}
        keys = ("managed", "status", "logged_in", "date", "limit_minutes", "blocked", "focus_active", "tamper", "profile")
        differ = {k: (mine.get(k), theirs.get(k)) for k in keys if mine.get(k) != theirs.get(k)}
        run.check("the state put together from the parts is the one the API serves", not differ and set(known["users"]) == set(users),
                  f"differences (pushed, served): {differ}" if differ else f"{len(keys)} fields of {key} compared; users "
                  f"{sorted(known['users'])} / {sorted(users)}")


@scenario("soak")
def sc_soak(sim: Simulator, run: ScenarioRun, p: dict) -> None:
    """A long run: [minutes=60, up to 720] of ordinary use - stand-in programs taking turns in front with
    input going on ([use_seconds=240] each), optionally a rest without input after each ([rest_seconds=0]),
    [apps=["usersim-write.exe", ...]] - while PC Mole is asked how it is every [sample_seconds=30]. At the
    end: the API answered every time, the service was never degraded, did not restart, its rounds never
    stood still and no round failed, the agent of this seat stayed the same, the program in front was seen,
    no counter went backwards, and the time PC Mole counted is the time that was used. It ends early (and
    says so) when the seat is locked or the user's time runs out. Start it without wait and ask for the
    result later: scenario_result id=s1 wait=500."""
    total = _num(p, "minutes", 60, 0.1, 720) * 60
    use = _num(p, "use_seconds", 240, 2, 3600)
    rest = _num(p, "rest_seconds", 0, 0, 3600)
    every = _num(p, "sample_seconds", 30, 0.5, 600)
    apps = [valid_exe_name(a) for a in as_list(p.get("apps"), ["usersim-write.exe", "usersim-draw.exe", "usersim-read.exe"])]
    key, payload, why = sim.me()
    if not key:
        run.check("this user's state can be read", False, why)
        return
    mode = sim.pcmole_mode() or "parental"
    counted = ("work_minutes", "other_minutes") if mode == "workplace" else ("used_minutes",)
    sim._check_agent()
    agents_at_start = set(sim.agent_pids)
    seq0, m0 = sim.events.seq, time.monotonic()
    samples: list = []
    failures: list = []
    backwards: list = []
    unseen = 0
    looked = 0
    used_seconds = 0.0          # time with input going on, as the simulator made it
    counted_minutes = 0.0       # what PC Mole added meanwhile (summed day by day: the counters start anew at midnight)
    last = {k: float(payload.get(k) or 0) for k in counted}
    last_day = payload.get("date")
    current: Optional[dict] = None
    current_cycle = -1
    stopped = None
    phase_was = "use"
    last_tick = time.monotonic()
    next_sample = m0
    _active(run)
    try:
        while stopped is None and time.monotonic() - m0 < total:
            now = time.monotonic()
            cycle, phase, item = soak_phase(now - m0, use, rest, len(apps))
            if phase_was == "use":
                used_seconds += now - last_tick
            last_tick = now
            if phase != phase_was:
                run.do("activity", {"mode": "active", "every": 5} if phase == "use" else {"mode": "off"})
                phase_was = phase
            if phase == "use" and cycle != current_cycle:
                if current and current.get("id"):
                    run.do("close", {"id": current["id"]})
                current = run.do("fake_app", {"name": apps[item], "title": f"usersim soak {cycle + 1}"})
                current_cycle = cycle
                current["since"] = time.monotonic()
            if now >= next_sample:
                next_sample = now + every
                status, st = sim.pcmole.request("GET", "/api/status")
                _k, me, why = sim.me()
                row: dict = {"t": round(time.time(), 1), "at": fmt_time(time.time()), "phase": phase}
                if status != 200 or not isinstance(st, dict) or me is None:
                    failures.append({"at": row["at"], "status": status, "why": why or str(st)[:200]})
                    row["failed"] = True
                else:
                    info, health = st.get("service_info") or {}, st.get("health") or {}
                    row.update({"ticks": info.get("ticks"), "started": info.get("started"), "version": info.get("version"),
                                "degraded": bool(st.get("degraded")), "tick_failures": st.get("tick_failures"),
                                "dropped": health.get("dropped_messages"), "database": health.get("database"),
                                "app": me.get("app"), "presence": me.get("presence"),
                                "remaining": me.get("remaining_minutes"), "out_of_time": me.get("out_of_time"),
                                **{k: me.get(k) for k in counted}})
                    if row["degraded"]:
                        row["why_degraded"] = json.dumps(health)[:600]
                    if me.get("date") != last_day:      # midnight: the day's counters start anew
                        run.note(f"the day changed to {me.get('date')} at {row['at'][11:19]}: the counters start anew")
                        last = {k: 0.0 for k in counted}
                        last_day = me.get("date")
                    for k in counted:
                        value = float(me.get(k) or 0)
                        if value < last[k] - 0.05:
                            backwards.append({"at": row["at"], "counter": k, "from": last[k], "to": value})
                        counted_minutes += max(0.0, value - last[k])
                        last[k] = value
                    if phase == "use" and current and current.get("ok") \
                            and time.monotonic() - current.get("since", 0) > min(20.0, use / 2):
                        looked += 1
                        if (me.get("app") or "").lower() != str(current.get("name", "")).lower():
                            unseen += 1
                            row["expected_app"] = current.get("name")
                    if me.get("out_of_time"):
                        stopped = f"PC Mole says this user is out of time ({me.get('limiting_factor')})"
                samples.append(row)
            if sim.events.query(seq0, {"kind": "session", "change": "lock"}):
                stopped = "the seat was locked"
            if sim.events.query(seq0, {"kind": ["session_ending", "session_end"]}):
                stopped = "the session is ending"
            run.sleep(min(2.0, max(0.2, next_sample - time.monotonic())))
    finally:
        elapsed = time.monotonic() - m0
        ok_samples = [s for s in samples if not s.get("failed")]
        run.data.update({"mode": mode, "elapsed_minutes": round(elapsed / 60, 1), "samples_taken": len(samples),
                         "samples": samples[-400:], "api_failures": failures[:50], "backwards": backwards[:50],
                         "used_minutes_made": round(used_seconds / 60, 1), "counted_minutes": round(counted_minutes, 1)})
        if stopped:
            run.note(f"ended after {elapsed / 60:.1f} of {total / 60:g} min: {stopped}")
        run.check("PC Mole's API answered every time", not failures, f"{len(samples) - len(failures)} of {len(samples)} samples"
                  + (f"; first failure {failures[0]['at'][11:19]}: {failures[0]['why']}" if failures else ""))
        if ok_samples:
            degraded = [s for s in ok_samples if s.get("degraded")]
            run.check("the service was never degraded", not degraded, f"{len(degraded)} sample(s), first "
                      f"{degraded[0]['at'][11:19]}: {degraded[0].get('why_degraded')}" if degraded else f"{len(ok_samples)} samples")
            starts = sorted({str(s.get("started")) for s in ok_samples})
            run.check("the service did not restart", len(starts) == 1, f"started {', '.join(starts)}"
                      + ("" if len(starts) == 1 else " (an update, a crash, or the watchdog ended a hung round)"))
            first, final = ok_samples[0], ok_samples[-1]
            grown = (final.get("tick_failures") or 0) - (first.get("tick_failures") or 0) if len(starts) == 1 else None
            run.check("no round of the main loop failed", grown == 0 if grown is not None else None,
                      f"tick failures {first.get('tick_failures')} -> {final.get('tick_failures')}")
            still = stalls(ok_samples, "ticks", max(60.0, 2 * every))
            run.check("the main loop never stood still", not still, f"no new round between {still[0][0][11:19]} and "
                      f"{still[0][1][11:19]} (at {still[0][2]})" if still else
                      f"rounds {first.get('ticks')} -> {final.get('ticks')}")
            lost = (final.get("dropped") or 0) - (first.get("dropped") or 0) if len(starts) == 1 else 0
            run.check("no message to Home Assistant was dropped", lost == 0, f"dropped messages +{lost}", severity="warn")
            databases = sorted({str(s.get("database")) for s in ok_samples if s.get("database") is not None})
            if databases:
                run.check("the database stayed in order", databases == ["ok"], ", ".join(databases))
        sim._check_agent()
        exits = sim.events.query(seq0, {"kind": "agent_exited"})
        run.check("the agent of this seat stayed the same", not exits and set(sim.agent_pids) == agents_at_start
                  if stopped is None else None,
                  f"pid(s) {sorted(agents_at_start)} -> {sorted(sim.agent_pids)}; {len(exits)} exit(s)"
                  + (f", first at {exits[0]['at'][11:19]}" if exits else ""))
        if looked:
            run.check("the program in front was seen", unseen <= max(1, looked // 10),
                      f"{looked - unseen} of {looked} looks showed the program the simulator had in front")
        run.check("no counter went backwards", not backwards, f"{backwards[0]}" if backwards else ", ".join(counted))
        closed = [e for e in sim.events.query(seq0, {"kind": "process_exit"}) if e.get("killed_by_pcmole")]
        run.check("PC Mole closed none of the stand-in programs", not closed, f"{len(closed)} closed, first "
                  f"{closed[0].get('name')} at {closed[0]['at'][11:19]}" if closed else "none", severity="warn")
        made, slack = used_seconds / 60, max(1.5, 0.05 * elapsed / 60)
        # with rests, what a rest counts as depends on the configuration (idle counts, or not)
        upper = (elapsed / 60 if rest > 0 else made) + slack
        if elapsed >= 120 and ok_samples:
            run.check("the time PC Mole counted is the time that was used", made - slack <= counted_minutes <= upper,
                      f"{' + '.join(counted)} grew by {counted_minutes:.1f} min; input went on for {made:.1f} of "
                      f"{elapsed / 60:.1f} min (expected {made - slack:.1f} to {upper:.1f})")
        told = sim.events.query(seq0, {"kind": ["notification", "dialog"]})
        run.data["user_was_shown"] = [{"at": e["at"], "title": e.get("title"), "text": e.get("text")} for e in told[:60]]
        if told:
            run.note(f"the user was shown {len(told)} message(s), first: {told[0].get('title')!r} at {told[0]['at'][11:19]}")


# =============================================================================================
# HTTP server
# =============================================================================================

def make_handler(sim: Any, token: str, allow: Optional[list] = None,
                 relay: Optional[Callable[[str, int, int], bool]] = None) -> type:
    """The request handler, bound to a simulator (anything with ``do``, ``events``, ``scenarios``,
    ``start_scenario`` and ``pcmole``).  ``relay(client ip, client port, server port)`` says whether
    a request without a token comes from PC Mole's relay (``RelayTrust``)."""

    class Handler(BaseHTTPRequestHandler):
        server_version = f"{APP_NAME}/{VERSION}"
        sys_version = ""

        def log_message(self, fmt: str, *args: Any) -> None:   # quiet: the timeline is the log
            return

        def _send(self, status: int, body: bytes, ctype: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, obj: Any) -> None:
            self._send(status, json.dumps(obj, ensure_ascii=False, default=str, indent=1).encode("utf-8"),
                       "application/json; charset=utf-8")

        def _parse(self) -> tuple:
            u = urllib.parse.urlsplit(self.path)
            query = {k: (v if k == "token" else parse_value(v))
                     for k, v in urllib.parse.parse_qsl(u.query, keep_blank_values=True)}
            return (u.path.rstrip("/") or "/"), query

        def _guard(self, query: dict) -> bool:
            if not ip_allowed(self.client_address[0], allow):
                self._discard_body()
                self._json(403, {"ok": False, "error": "not from this network"})
                return False
            q_token = query.pop("token", None) if self.command == "GET" else None
            if bearer_ok(self.headers.get("Authorization"), q_token, token):
                return True
            if relay is not None and relay(self.client_address[0], self.client_address[1], self.server.server_address[1]):
                return True
            self._discard_body()
            self._json(401, {"ok": False, "error": "token required (Authorization: Bearer <token>)"})
            return False

        def _discard_body(self) -> None:
            """Read the body of a request that is refused (up to MAX_BODY): an answer sent before the body
            was read makes Windows reset the connection, and the client sees an abort, not the answer."""
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                return
            if 0 < n <= MAX_BODY:
                try:
                    self.rfile.read(n)
                except OSError:
                    pass

        def _body(self) -> Optional[dict]:
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = -1
            if n < 0 or n > MAX_BODY:
                self._json(413, {"ok": False, "error": "body too large"})
                return None
            raw = self.rfile.read(n) if n else b""
            if not raw.strip():
                return {}
            try:
                body = json.loads(raw.decode("utf-8"))
            except ValueError:
                self._json(400, {"ok": False, "error": "the body is not JSON"})
                return None
            if not isinstance(body, dict):
                self._json(400, {"ok": False, "error": "the body must be a JSON object"})
                return None
            return body

        def do_GET(self) -> None:   # noqa: N802
            path, query = self._parse()
            if path == "/ping":
                self._json(200, {"app": APP_NAME, "version": VERSION, "auth": "Authorization: Bearer <token>"})
                return
            if not self._guard(query):
                return
            try:
                self._route("GET", path, query)
            except Exception as exc:  # noqa: BLE001
                self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})

        def do_POST(self) -> None:   # noqa: N802
            path, query = self._parse()
            if not self._guard(query):
                return
            body = self._body()
            if body is None:
                return
            try:
                self._route("POST", path, {**query, **body})
            except Exception as exc:  # noqa: BLE001
                self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})

        def _route(self, method: str, path: str, params: dict) -> None:
            if path in ("/", "/help"):
                self._json(200, sim.do("help", {}))
            elif path == "/status":
                self._json(200, sim.do("status", {}))
            elif path == "/events":
                self._json(200, sim.do("events", params))
            elif path == "/screenshot" and method == "GET":
                png, _w, _h = screenshot_png(float(params.get("scale", 1.0)))
                self._send(200, png, "image/png")
            elif path == "/do" and method == "POST":
                name = str(params.pop("action", "") or "")
                if not name:
                    self._json(400, {"ok": False, "error": 'no "action" in the body'})
                    return
                self._json(200, sim.do(name, params))
            elif path.startswith("/do/"):
                self._json(200, sim.do(path[4:], params))
            elif path == "/scenario" and method == "POST":
                self._json(200, sim.do("scenario", params))
            elif path == "/scenario" and method == "GET":
                if params.get("id"):
                    self._json(200, sim.do("scenario_result", params))
                else:
                    self._json(200, {"ok": True, "runs": [r.to_dict() for r in sim.scenarios.values()]})
            elif path == "/scenario/cancel" and method == "POST":
                self._json(200, sim.do("scenario_cancel", params))
            elif path.startswith("/pcmole/"):
                body = params.pop("body", None) if method == "POST" else None
                qs = urllib.parse.urlencode(params)
                status, answer = sim.pcmole.request(method, path[len("/pcmole"):] + (f"?{qs}" if qs else ""), body)
                self._json(200, {"ok": 200 <= status < 300, "status": status, "body": answer})
            else:
                self._json(404, {"ok": False, "error": f"no {method} {path}; see GET /help"})

    return Handler


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False   # on Windows that would let another program take the port too


def bind_server(handler: type, host: str, port: int, tries: int = PORT_TRIES) -> Server:
    last: Optional[OSError] = None
    for p in range(port, port + max(1, tries)):
        try:
            return Server((host, p), handler)
        except OSError as exc:
            last = exc
    raise OSError(f"no free port in {port}-{port + tries - 1}: {last}")


# =============================================================================================
# Command line: serve, call, firewall, autostart, selftest
# =============================================================================================

USAGE = f"""{APP_NAME} {VERSION} - a stand-in for the person at the PC, for testing PC Mole

usage: {APP_NAME} [command] [options]

  serve [--port 47400] [--lan] [--token T] [--allow 192.168.1.0/24] [--pcmole-token T] [--no-relay]
        [--pcmole-url URL] [--agent-name pcmole-agent.exe] [--max-hours 12] [--keep] [--new-token]
                       run in this session and take commands over HTTP (the default command): from this
                       PC, through PC Mole's relay (HTTPS, its admin token), with --lan from the network
  call [--url URL] [--token T] <verb> [key=value ...]
                       talk to a simulator: connect URL TOKEN | ping | status | help | events |
                       screenshot [--out F] | scenario NAME ... | result ID | cancel ID | <action> ...
  firewall add|remove|show [--port 47400]
                       let other PCs reach the simulator directly, for --lan (asks for an administrator)
  autostart on [serve options] | off | show
                       start the simulator at this user's logon (to see what happened across a log off)
  selftest [--window]  check what works on this PC, without serving
  version
"""


def _token_file(directory: str) -> str:
    return os.path.join(directory, "token.txt")


def serve_main(argv: list) -> int:
    parser = argparse.ArgumentParser(prog=f"{APP_NAME} serve")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--lan", action="store_true", help="also listen on the network (needs 'firewall add'); "
                                                         "otherwise only this PC and PC Mole's relay reach it")
    parser.add_argument("--bind", default=None, help="the address to listen on (default 127.0.0.1; --lan: 0.0.0.0)")
    parser.add_argument("--no-relay", action="store_true", help="refuse PC Mole's relay")
    parser.add_argument("--relay-pid", type=int, action="append", default=[],
                        help="(development) also trust connections of this process as PC Mole's relay")
    parser.add_argument("--token", default=None)
    parser.add_argument("--new-token", action="store_true")
    parser.add_argument("--allow", default="", help="networks that may connect (default: the local network)")
    parser.add_argument("--pcmole-url", default=None)
    parser.add_argument("--pcmole-token", default=os.environ.get("PCMOLE_TOKEN"))
    parser.add_argument("--agent-name", default=AGENT_EXE)
    parser.add_argument("--max-hours", type=float, default=12.0, help="stop after this long (0: never)")
    parser.add_argument("--keep", action="store_true", help="leave what was started running when stopping")
    parser.add_argument("--state-dir", default=None)
    parser.add_argument("--poll", type=float, default=0.5)
    args = parser.parse_args(argv)
    if not IS_WIN:
        print(f"{APP_NAME} serves on Windows only (call works anywhere)", file=sys.stderr)
        return 2
    set_dpi_aware()
    args.bind = args.bind or ("0.0.0.0" if args.lan else "127.0.0.1")
    directory = args.state_dir or state_dir()
    os.makedirs(directory, exist_ok=True)
    token = args.token
    if not token and not args.new_token:
        try:
            with open(_token_file(directory), encoding="utf-8") as fh:
                token = fh.read().strip() or None
        except OSError:
            token = None
    if not token:
        token = secrets.token_urlsafe(18)
    with open(_token_file(directory), "w", encoding="utf-8") as fh:
        fh.write(token + "\n")
    opts = Options(state_dir=directory, port=args.port, bind=args.bind, token=token,
                   allow=[a for a in args.allow.split(",") if a.strip()], pcmole_url=args.pcmole_url,
                   pcmole_token=args.pcmole_token, agent_name=args.agent_name, poll=max(0.1, args.poll),
                   max_hours=args.max_hours, cleanup=not args.keep)
    sim = Simulator(opts)
    trust = RelayTrust(enabled=not args.no_relay, extra_pids=tuple(args.relay_pid))
    server = bind_server(make_handler(sim, token, opts.allow, trust), args.bind, args.port)
    sim.port = server.server_address[1]
    sim.start()
    urls = [f"http://127.0.0.1:{sim.port}"] + ([f"http://{ip}:{sim.port}" for ip in local_ipv4s()]
                                               if args.bind in ("0.0.0.0", "") else [])
    if args.bind not in ("0.0.0.0", "", "127.0.0.1"):
        urls = [f"http://{args.bind}:{sim.port}"]
    info = {"urls": urls, "token": token, "user": sim.user, "session": sim.session_id, "pid": sim.pid,
            "version": VERSION, "started": fmt_time(sim.started), "relay": not args.no_relay}
    with open(os.path.join(directory, "connection.json"), "w", encoding="utf-8") as fh:
        json.dump(info, fh, indent=1)
    print(f"{APP_NAME} {VERSION} - user {sim.user!r}, session {sim.session_id}, pid {sim.pid}")
    for u in urls:
        print(f"  listening: {u}")
    print(f"  token:     {token}")
    print(f"  timeline:  {os.path.join(directory, 'events.jsonl')}")
    ips = local_ipv4s()
    via = relay_url(sim.pcmole.base(), ips[0] if ips else None, sim.user) if not args.no_relay else None
    if via:
        print("\nThrough PC Mole (HTTPS, PC Mole's admin token; switch on 'User simulator relay' in Home Assistant):")
        print(f"  {via}")
        for ip in ips[1:4]:
            print(f"  or {relay_url(sim.pcmole.base(), ip, sim.user)}")
        print(f"\nTell Claude:  usersim through PC Mole at {via}")
        print(f"  (it runs: {APP_NAME} call connect {via} <PC Mole admin token>)")
    elif not args.no_relay:
        print("\nPC Mole's API does not answer on this PC: the relay is not available.")
    remote = next((u for u in urls if "127.0.0.1" not in u), None)
    if remote:
        print(f"\nDirect, without PC Mole:  usersim at {remote}  token {token}")
        print(f"Other PCs need a firewall rule once: '{APP_NAME} firewall add' (asks for an administrator).")
    print("Close this window or press Ctrl+C to stop.\n")
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.5}, daemon=True).start()
    deadline = time.monotonic() + args.max_hours * 3600 if args.max_hours > 0 else None
    try:
        while not sim.stop_event.wait(1.0):
            if deadline and time.monotonic() > deadline:
                sim.stop(f"--max-hours {args.max_hours:g} reached")
    except KeyboardInterrupt:
        sim.stop("Ctrl+C")
    finally:
        sim.stop("ending")
        server.shutdown()
        server.server_close()
    return 0


def _client_config_path() -> str:
    return os.path.join(state_dir(), "client.json")


def build_request(verb: str, args: list) -> tuple:
    """``(method, path, body)`` of a client verb (pure; unit-tested)."""
    if verb == "ping":
        return "GET", "/ping", None
    if verb in ("status", "help"):
        return "GET", f"/{verb}", None
    if verb == "events":
        return "GET", "/events?" + urllib.parse.urlencode({k: v if isinstance(v, str) else json.dumps(v)
                                                           for k, v in parse_kv(args).items()}), None
    if verb == "scenario":
        if not args or "=" in args[0]:
            raise UsageError("scenario NAME [key=value ...]")
        params = parse_kv(args[1:])
        # "scenario" names it; "name" too, for a simulator before 1.2.1 - unless the scenario has a name= of its own
        return "POST", "/scenario", {"scenario": args[0], **({} if "name" in params else {"name": args[0]}), **params}
    if verb in ("result", "cancel"):
        if not args:
            raise UsageError(f"{verb} ID")
        sid = args[0]
        rest = parse_kv(args[1:])
        if verb == "result":
            return "GET", "/scenario?" + urllib.parse.urlencode({"id": sid, **{k: str(v) for k, v in rest.items()}}), None
        return "POST", "/scenario/cancel", {"id": sid}
    if verb == "do":
        if not args or "=" in args[0]:
            raise UsageError("do ACTION [key=value ...]")
        return "POST", "/do", {"action": args[0], **parse_kv(args[1:])}
    return "POST", "/do", {"action": verb, **parse_kv(args)}


def client_main(argv: list) -> int:
    parser = argparse.ArgumentParser(prog=f"{APP_NAME} call")
    parser.add_argument("--url", default=None)
    parser.add_argument("--token", default=None)
    parser.add_argument("--timeout", type=float, default=1000.0)
    parser.add_argument("--out", default=None, help="file for a screenshot")
    parser.add_argument("verb")
    parser.add_argument("args", nargs="*")
    a = parser.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # type: ignore[attr-defined]
    except (AttributeError, ValueError):
        pass
    saved: dict = {}
    try:
        with open(_client_config_path(), encoding="utf-8") as fh:
            saved = json.load(fh)
    except (OSError, ValueError):
        saved = {}
    if a.verb == "connect":
        if len(a.args) != 2:
            print("usage: call connect URL TOKEN", file=sys.stderr)
            return 2
        os.makedirs(state_dir(), exist_ok=True)
        saved = {"url": a.args[0].rstrip("/"), "token": a.args[1]}
        with open(_client_config_path(), "w", encoding="utf-8") as fh:
            json.dump(saved, fh)
        a.verb, a.args = "status", []
    url = (a.url or os.environ.get("USERSIM_URL") or saved.get("url") or f"http://127.0.0.1:{DEFAULT_PORT}").rstrip("/")
    token = a.token or os.environ.get("USERSIM_TOKEN") or saved.get("token")
    if not token:
        try:
            with open(_token_file(state_dir()), encoding="utf-8") as fh:
                token = fh.read().strip()
        except OSError:
            token = ""
    client = PcmoleClient(timeout=a.timeout)
    if a.verb == "screenshot":
        kv = parse_kv(a.args)
        out = a.out or kv.pop("out", None) or f"usersim-shot-{datetime.now().strftime('%H%M%S')}.png"
        qs = urllib.parse.urlencode({k: str(v) for k, v in kv.items()})
        req = urllib.request.Request(f"{url}/screenshot" + (f"?{qs}" if qs else ""),
                                     headers={"Authorization": f"Bearer {token}"})
        try:
            with client._opener.open(req, timeout=a.timeout) as resp:
                data = resp.read()
        except urllib.error.HTTPError as exc:
            print(json.dumps({"ok": False, "status": exc.code, "error": exc.read().decode("utf-8", "replace")}))
            return 1
        except (urllib.error.URLError, OSError) as exc:
            print(json.dumps({"ok": False, "error": f"{url}: {exc}"}))
            return 1
        with open(out, "wb") as fh:
            fh.write(data)
        print(json.dumps({"ok": True, "file": os.path.abspath(out), "bytes": len(data)}))
        return 0
    try:
        method, path, body = build_request(a.verb, a.args)
    except UsageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    status, answer = client.raw(method, url + path, body, token or None, a.timeout)
    if status == 0:
        print(json.dumps({"ok": False, "error": f"{url}: {answer}",
                          "hint": "is the simulator running, and is its port open in the firewall?"}, indent=1))
        return 1
    print(json.dumps(answer, indent=1, ensure_ascii=False, default=str))
    ok = isinstance(answer, dict) and answer.get("ok", True) is not False and status < 400
    return 0 if ok else 1


def firewall_main(argv: list) -> int:
    parser = argparse.ArgumentParser(prog=f"{APP_NAME} firewall",
                                     description="Let other PCs of the local network reach the simulator.")
    parser.add_argument("what", choices=["add", "remove", "show"])
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    a = parser.parse_args(argv)
    _need_windows()
    show = ["netsh", "advfirewall", "firewall", "show", "rule", f"name={FIREWALL_RULE}"]
    if a.what == "show":
        res = subprocess.run(show, capture_output=True, text=True)
        print(res.stdout or res.stderr)
        return res.returncode
    ports = f"{a.port}-{a.port + PORT_TRIES - 1}"
    delete = f'advfirewall firewall delete rule name="{FIREWALL_RULE}"'
    add = (f'advfirewall firewall add rule name="{FIREWALL_RULE}" dir=in action=allow protocol=TCP '
           f'localport={ports} profile=private,domain')
    line = f"netsh {delete} >nul 2>&1" + (f" & netsh {add}" if a.what == "add" else "")
    if w.IsUserAnAdmin():
        rc = subprocess.run(["cmd.exe", "/c", line]).returncode
    else:
        print("asking for an administrator (UAC) ...")
        h = w.ShellExecuteW(None, "runas", "cmd.exe", f"/c {line}", None, 0)
        if (int(h or 0)) <= 32:
            print("not allowed (the administrator prompt was refused)", file=sys.stderr)
            return 1
        time.sleep(4)
        rc = 0
    res = subprocess.run(show, capture_output=True, text=True)
    there = FIREWALL_RULE in (res.stdout or "")
    print(f"rule {'present' if there else 'absent'}: TCP {ports} inbound, private and domain networks")
    return 0 if (there == (a.what == "add")) and rc == 0 else 1


def autostart_main(argv: list) -> int:
    _need_windows()
    if not argv or argv[0] not in ("on", "off", "show"):
        print("usage: autostart on [serve options] | off | show", file=sys.stderr)
        return 2
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
        if argv[0] == "on":
            base = [sys.executable] if FROZEN else [sys.executable, os.path.abspath(__file__)]
            command = subprocess.list2cmdline(base + ["serve", *argv[1:]])
            winreg.SetValueEx(key, AUTOSTART_VALUE, 0, winreg.REG_SZ, command)
            print(f"starts at logon: {command}")
        elif argv[0] == "off":
            try:
                winreg.DeleteValue(key, AUTOSTART_VALUE)
            except FileNotFoundError:
                pass
            print("no longer starts at logon")
        else:
            try:
                print(winreg.QueryValueEx(key, AUTOSTART_VALUE)[0])
            except FileNotFoundError:
                print("off")
    return 0


def selftest_main(argv: list) -> int:
    """What works on this PC, as JSON (no server)."""
    _need_windows()
    set_dpi_aware()
    out: dict = {"version": VERSION, "frozen": FROZEN, "exe": sys.executable}

    def step(name: str, fn: Callable) -> None:
        try:
            out[name] = fn()
        except Exception as exc:  # noqa: BLE001
            out[name] = f"FAILED {type(exc).__name__}: {exc}"

    step("user", user_name)
    step("session", my_session)
    step("processes", lambda: len(process_table()))
    step("agent_pids", lambda: sorted(pid for pid, (n, _p) in process_table().items()
                                      if n.lower() == AGENT_EXE and session_of(pid) == my_session()))
    step("foreground", lambda: window_info(foreground_window()))
    step("idle_seconds", idle_seconds)
    step("input_desktop", input_desktop)
    step("screen", lambda: dict(zip(("x", "y", "width", "height"), screen_rect())))
    step("screenshot", lambda: {"bytes": len(screenshot_png(0.25)[0])})
    nw = NotificationWatcher()
    step("notifications", lambda: (nw.poll(), nw.error or f"readable (last id {nw.last_id})")[1])
    step("pcmole_api", lambda: PcmoleClient().base() or "not answering")
    step("browsers", lambda: {k: browser_exe(k) for k in BROWSERS if browser_exe(k)})
    step("default_browser", default_browser)
    step("account", token_info)
    step("service", lambda: service_probe(SERVICE_NAME))
    if "--window" in argv:
        def window_test() -> dict:
            opts = Options(state_dir=os.path.join(state_dir(), "selftest"))
            sim = Simulator(opts)
            res = sim.do("fake_app", {"name": "usersim-selftest.exe", "title": "usersim selftest", "background": True})
            time.sleep(1.0)
            closed = sim.do("close", {"id": res.get("id", "")}) if res.get("id") else None
            sim.events.close()
            return {"started": brief(res), "closed": closed}
        step("fake_app", window_test)
    print(json.dumps(out, indent=1, ensure_ascii=False, default=str))
    return 0


def main(argv: Optional[list] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0].startswith("--"):
        cmd, rest = "serve", argv
    else:
        cmd, rest = argv[0], argv[1:]
    if cmd in ("-h", "help", "/?"):
        print(USAGE)
        return 0
    if cmd == "version":
        print(VERSION)
        return 0
    commands = {"serve": serve_main, "call": client_main, "fakeapp": fakeapp_main, "firewall": firewall_main,
                "autostart": autostart_main, "selftest": selftest_main}
    if cmd not in commands:
        print(USAGE, file=sys.stderr)
        return 2
    try:
        return commands[cmd](rest)
    except UsageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
