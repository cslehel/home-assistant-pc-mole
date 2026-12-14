"""Prevent a local Windows account from logging on.

Two mechanisms are supported:

* ``logon_hours``      - sets the account's permitted logon hours to *none*
                         (the same mechanism as ``net user <name> /times:``).
                         Windows shows "Your account has time restrictions" at
                         the logon screen.  Existing sessions are not affected,
                         which is why the service logs the user off itself.
* ``disable_account``  - sets the account-disabled flag.  Heavier handed but
                         works even where logon hours are not honoured.
* ``logoff_only``      - do nothing at the account level; the service simply
                         logs the user off right after they log on.

Only local (SAM) accounts can be changed; domain accounts are reported and
left alone.
"""
from __future__ import annotations

import json
import logging
import os
import pathlib
import sqlite3
import subprocess
import sys
from typing import Any, Optional

log = logging.getLogger(__name__)

UF_ACCOUNTDISABLE = 0x0002
_HOURS_ALL = bytes([0xFF] * 21)
_HOURS_NONE = bytes([0x00] * 21)
# the setting (in the service's database) that keeps the logon hours an account had before a block, as hex
SAVED_HOURS_SETTING = "logon_hours_saved"


class NullBlocker:
    method = "logoff_only"

    def block(self, user: str) -> bool:
        return True

    def unblock(self, user: str) -> bool:
        return True

    def is_blocked(self, user: str) -> Optional[bool]:
        return None


_BAD_NAME_CHARS = set('"/\\[]:;|=,+*?<>@')


def valid_account_name(user: object) -> bool:
    """Is this a name a local Windows account can have?

    Names reach ``net.exe`` as an argument, so anything that could be read as
    an option (``/domain``) or is not an account name at all is refused."""
    if not isinstance(user, str) or not 0 < len(user) <= 20:
        return False
    if user != user.strip() or user.endswith("."):
        return False
    return not any(ch in _BAD_NAME_CHARS or ch < " " for ch in user)


def _custom_hours(hours: Optional[bytes]) -> bool:
    """Logon hours an administrator restricted by hand: some hours allowed, not all."""
    return bool(hours) and len(hours) == 21 and any(hours) and hours != _HOURS_ALL


class LogonBlocker:
    # Logon hours an account had before the first block (user -> 21 bytes), given back when
    # the block is lifted.  ``on_remember(user, hours | None)`` lets the owner persist them.
    remembered: Optional[dict] = None
    on_remember = None

    def __init__(self, method: str = "logon_hours"):
        if method not in ("logon_hours", "disable_account"):
            raise ValueError(f"unsupported block method {method!r}")
        if sys.platform != "win32":
            raise RuntimeError("LogonBlocker only works on Windows")
        import win32net  # type: ignore

        self._net = win32net
        self.method = method

    # -- public --------------------------------------------------------------
    def block(self, user: str) -> bool:
        return self._set(user, blocked=True)

    def unblock(self, user: str) -> bool:
        return self._set(user, blocked=False)

    def is_blocked(self, user: str) -> Optional[bool]:
        try:
            if self.method == "disable_account":
                info = self._net.NetUserGetInfo(None, user, 1)
                return bool(int(info.get("flags", 0)) & UF_ACCOUNTDISABLE)
            info = self._net.NetUserGetInfo(None, user, 2)
            hours = _as_bytes(info.get("logon_hours"))
            if hours is None:
                return None
            return not any(hours)
        except Exception as exc:  # noqa: BLE001
            log.debug("is_blocked(%s) failed: %s", user, exc)
            return None

    # -- internals -----------------------------------------------------------
    def _set(self, user: str, blocked: bool) -> bool:
        if not valid_account_name(user):
            log.error("not a local account name, left alone: %r", str(user)[:40])
            return False
        try:
            if self.method == "disable_account":
                return self._set_disabled(user, blocked)
            return self._set_hours(user, blocked)
        except Exception as exc:  # noqa: BLE001
            log.error("could not %s user %s: %s", "block" if blocked else "unblock", user, exc)
            return False

    def _set_disabled(self, user: str, disabled: bool) -> bool:
        info = self._net.NetUserGetInfo(None, user, 1)
        flags = int(info.get("flags", 0))
        new_flags = flags | UF_ACCOUNTDISABLE if disabled else flags & ~UF_ACCOUNTDISABLE
        if new_flags != flags:
            self._net.NetUserSetInfo(None, user, 1008, {"flags": new_flags})
            log.info("account %s %s", user, "disabled" if disabled else "enabled")
        return True

    def _set_hours(self, user: str, blocked: bool) -> bool:
        """Set the permitted logon hours to none (blocked) or all.

        Written through ``net user <name> /times:`` (blank = never, ``all`` =
        always).  pywin32's NetUserSetInfo does not support the logon-hours
        level (1020), so net.exe is the supported way; its arguments are the
        same on every Windows language.  Reading still uses NetUserGetInfo.
        """
        current = self.is_blocked(user)
        if current is not None and current == blocked:
            return True
        if blocked:
            self._remember(user, self._read_hours(user))
        elif self._restore_hours(user):
            return True
        net_exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "net.exe")
        arg = "/times:" if blocked else "/times:all"
        creation = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            result = subprocess.run([net_exe, "user", user, arg], capture_output=True, text=True, timeout=20,
                                    creationflags=creation)
        except (OSError, subprocess.SubprocessError) as exc:
            log.error("could not run net.exe for %s: %s", user, exc)
            return False
        if result.returncode != 0:
            detail = " ".join((result.stdout + " " + result.stderr).split())
            log.error("could not %s %s: net.exe exit code %s: %s", "block" if blocked else "unblock", user,
                      result.returncode, detail)
            return False
        log.info("logon hours for %s set to %s", user, "none (blocked)" if blocked else "all")
        return True

    # -- logon hours an administrator had set before we blocked ------------------------
    def _read_hours(self, user: str) -> Optional[bytes]:
        try:
            return _as_bytes(self._net.NetUserGetInfo(None, user, 2).get("logon_hours"))
        except Exception:  # noqa: BLE001
            return None

    def _remember(self, user: str, hours: Optional[bytes]) -> None:
        if not _custom_hours(hours):
            # Open at all hours before this block: what is remembered from an earlier one (a
            # restore that failed, a reinstall) is out of date and must not come back with the unblock.
            if hours is not None and self.remembered and self.remembered.pop(user.lower(), None) is not None:
                self._notify(user, None)
            return
        if self.remembered is None:
            self.remembered = {}
        self.remembered[user.lower()] = hours
        log.info("%s has restricted logon hours of its own; they are put back when the block is lifted", user)
        self._notify(user, hours)

    def _notify(self, user: str, hours: Optional[bytes]) -> None:
        if self.on_remember is not None:
            try:
                self.on_remember(user.lower(), hours)
            except Exception:  # noqa: BLE001
                log.debug("could not store the logon hours of %s", user, exc_info=True)

    def _restore_hours(self, user: str) -> bool:
        """Give the account the logon hours it had before the block; False: there were none
        to give back (or it failed) and the caller allows all hours instead."""
        hours = (self.remembered or {}).get(user.lower())
        if not _custom_hours(hours):
            return False
        try:
            self._write_hours(user, hours)
        except Exception as exc:  # noqa: BLE001
            log.warning("could not put back the logon hours of %s (%s); allowing all hours", user, exc)
            return False
        self.remembered.pop(user.lower(), None)
        self._notify(user, None)
        log.info("logon hours for %s put back to what they were before the block", user)
        return True

    def _write_hours(self, user: str, hours: bytes) -> None:
        """NetUserSetInfo level 1020 through ctypes (pywin32 does not offer that level)."""
        import ctypes
        from ctypes import wintypes

        class USER_INFO_1020(ctypes.Structure):  # noqa: N801 - Windows name
            _fields_ = [("usri1020_units_per_week", wintypes.DWORD), ("usri1020_logon_hours", ctypes.POINTER(ctypes.c_ubyte))]

        buf = (ctypes.c_ubyte * 21)(*hours)
        info = USER_INFO_1020(168, ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
        api = ctypes.WinDLL("netapi32")
        api.NetUserSetInfo.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p,
                                       ctypes.POINTER(wintypes.DWORD)]
        api.NetUserSetInfo.restype = wintypes.DWORD
        status = api.NetUserSetInfo(None, user, 1020, ctypes.byref(info), ctypes.byref(wintypes.DWORD()))
        if status != 0:
            raise OSError(f"NetUserSetInfo(1020) failed with status {status}")


def _as_bytes(value) -> Optional[bytes]:
    if value is None:
        return None
    if isinstance(value, (bytes, bytearray)):
        return bytes(value)
    if isinstance(value, str):
        return value.encode("latin-1", "replace")
    try:
        return bytes(value)
    except Exception:  # noqa: BLE001
        return None


def block_records(db_path: Optional[str]) -> tuple[list[str], dict[str, bytes]]:
    """What the service's database says about blocks, read without changing anything (the service
    may still be stopping): the accounts whose last block change in the event log is a block, and the
    logon hours accounts had before a block (to be given back).  Nothing when it cannot be read."""
    if not db_path or db_path == ":memory:" or not os.path.isfile(db_path):
        return [], {}
    try:
        con = sqlite3.connect(pathlib.Path(db_path).resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
        try:
            changes = con.execute("SELECT user, kind FROM events WHERE user IS NOT NULL "
                                  "AND kind IN ('login_block', 'login_unblock') ORDER BY ts").fetchall()
            saved = con.execute("SELECT user, value FROM settings WHERE key=?", (SAVED_HOURS_SETTING,)).fetchall()
        finally:
            con.close()
    except sqlite3.Error as exc:
        log.warning("the service's database could not be read (%s): only the users of config.yaml are unblocked", exc)
        return [], {}
    last: dict[str, str] = {}
    for user, kind in changes:
        last[str(user).lower()] = kind
    hours: dict[str, bytes] = {}
    for user, value in saved:
        try:
            hours[str(user).lower()] = bytes.fromhex(json.loads(value))
        except (TypeError, ValueError):
            continue
    return sorted(user for user, kind in last.items() if kind == "login_block"), hours


def reopen_accounts(cfg: Any, blocker: Any) -> dict[str, bool]:
    """Lift every block PC Mole may have left (``unblock-all``, and before the service is removed):
    the limited users of config.yaml - also those workplace mode sets aside - and every other account
    the event log says was blocked and not unblocked since (one ``manage_unknown_users`` managed, one
    taken out of config.yaml while blocked).  Logon hours an account had before its block are given
    back.  ``{account: unblocked}``."""
    blocked, saved = block_records(getattr(getattr(cfg, "storage", None), "path", None))
    names: dict[str, str] = {}
    for policy in list(cfg.time_limits.users) + list(getattr(cfg, "parental_users", None) or []):
        if not policy.unlimited:
            names.setdefault(policy.name.lower(), policy.name)
    for user in blocked:
        names.setdefault(user, user)
    if saved and hasattr(blocker, "remembered"):
        blocker.remembered = dict(saved)
    return {name: bool(blocker.unblock(name)) for name in names.values()}


def make_blocker(method: str):
    if method == "logoff_only" or sys.platform != "win32":
        if method != "logoff_only":
            log.warning("logon blocking (%s) unavailable on this platform; using logoff_only", method)
        return NullBlocker()
    return LogonBlocker(method)
