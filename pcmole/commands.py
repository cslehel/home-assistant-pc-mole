"""Commands for the orchestrator: what Home Assistant and the local API ask for.

Two dispatchers - entity commands (``dispatch``: an entity key and the value Home
Assistant would send for it) and JSON commands (``_dispatch_json``: an action with
its fields) - and what they carry out: limits and bonus minutes, rules and the
block list made from Home Assistant, profiles, the parent PIN gate, power and
custom commands, launching and closing programs, screenshots.

A part of :class:`pcmole.core.Orchestrator` (a mix-in: every method here is one of its methods).
"""
from __future__ import annotations

import json
import logging
import math
import os
import queue
import re
import secrets
import sqlite3
import subprocess
import time
from datetime import date, datetime, timedelta
from typing import Any, Optional

from . import usersim_relay
from .config import (
    MODES, AppLauncher, ConfigError, CustomCommand, UserPolicy, check_rule_ids, parse_rule, text_with_mode,
)
from .logonblock import valid_account_name
from .power import send_wol
from .rules import closable, focus_text, rule_loosens
from .store import Store
from .timekeeper import MAX_PAUSE_MINUTES
from .util import NO_LIMIT, parse_hhmm, slugify
from .workplace import OVERRIDABLE, change_workplace, hours_summary

from .corebase import (
    MAX_BLOCKED_ITEMS, MAX_CUSTOM_RULES, MAX_FOCUS_MINUTES, MAX_QUEUED_COMMANDS, NEVER, PARENTAL_ACTIONS,
    PARENTAL_PC_ENTITIES, RULE_FIELDS, SETTING_BLOCKED_ITEMS, SETTING_CUSTOM_RULES, SETTING_TAMPER,
    SETTING_TIME_REQUEST, SETTING_USERSIM_RELAY, SETTING_WORKPLACE, WORKPLACE_ENTITY_COMMANDS,
    WORKPLACE_USER_COMMANDS, _clean, _hhmm, _is_app_item, _iso, _redact, _workplace_refusal, normalize_block_item,
    notify_level,
)

log = logging.getLogger("pcmole.core")   # one logger for the orchestrator, whatever file a part is in

_TIME_OF_DAY = re.compile(r"^(\d{1,2}:\d{2})(?::([0-5]\d)(?:\.\d+)?)?$")


def time_of_day(text: object) -> int:
    """``"07:30"`` or ``"07:30:00"`` (what a time entity sends) -> 450; ``ValueError`` otherwise."""
    match = _TIME_OF_DAY.match(str(text).strip())
    minute = parse_hhmm(match.group(1)) if match else None
    if minute is None or minute >= 1440:
        raise ValueError(f"not a time of day: {_clean(str(text), 40)!r} (expected HH:MM)")
    return minute


class CommandsMixin:
    def _set_workplace(self, data: dict[str, Any]) -> dict[str, Any]:
        """Change what counts as work and the work hours from Home Assistant (``set_workplace``;
        the API lets only the admin token send it).  Stored over config.yaml; ``reset`` goes
        back to the file.  Allowed in either mode: it applies in workplace mode."""
        before = self.wp
        try:
            overrides, after = change_workplace(self.cfg.workplace, self.workplace_overrides(), data)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        if overrides:
            self.store.set_setting(Store.GLOBAL, SETTING_WORKPLACE, overrides)
        else:
            self.store.delete_setting(Store.GLOBAL, SETTING_WORKPLACE)
        def differs(key: str) -> bool:
            if key == "work_hours":   # by the hours they make, not by how they were written
                return (before.has_work_hours, before.work_windows) != (after.has_work_hours, after.work_windows)
            return getattr(before, key) != getattr(after, key)

        changed = [key for key in OVERRIDABLE if differs(key)]
        if changed:
            detail = {key: (hours_summary(after) if key == "work_hours" else getattr(after, key)) for key in changed}
            log.info("work settings changed from Home Assistant: %s", detail)
            # who is recorded when, and what counts as work, is worth an audit trail
            self.store.log_event(None, "workplace_set", json.dumps(detail, sort_keys=True)[:500])
            self._emit_pc_event("workplace_changed", changed=changed)
            self._perform_resync()
        return {"ok": True, "changed": changed, "workplace": self.workplace_details()}

    def set_mode(self, mode: Any) -> dict[str, Any]:
        """Switch between parental and workplace mode from Home Assistant (``set_mode``, the
        ``pcmole_mode`` select; the API lets only the admin token send it).  The ``mode:`` line
        of config.yaml is changed - the file stays what is in force, for whoever reads it - and
        the file is reloaded as after an edit by hand; the next tick does the rest (logins
        given back, ``mode_changed``)."""
        wanted = str(mode or "").strip().lower()
        if wanted not in MODES:
            return {"ok": False, "error": f"mode must be {' or '.join(MODES)}"}
        previous = self.cfg.mode
        if wanted == previous:
            return {"ok": True, "mode": wanted, "changed": False}
        path = self.cfg.source_path
        if not path or not os.path.isfile(path):
            return {"ok": False, "error": "the service was started without a config file to change"}
        try:
            text = text_with_mode(self.api_config_text(), wanted)
        except (ConfigError, OSError) as exc:
            return {"ok": False, "error": str(exc)}
        result = self.api_config_write(text)
        if not result.get("ok"):
            log.error("mode could not be switched to %s: %s", wanted, result.get("error"))
            return result
        log.warning("mode set to %s from Home Assistant / the API (config.yaml changed)", wanted)
        self.store.log_event(None, "mode_set", f"{previous} -> {wanted} (config.yaml changed through the API)")
        return dict(result, mode=wanted, changed=True)

    def _clear_tamper(self, user: Optional[str], pin: Any = None) -> dict[str, Any]:
        users = [user] if user else [u for u, v in self._users.items() if v.tamper]
        if any(self._users.get(u) is not None and self._users[u].tamper for u in users) \
                and (ref := self._gate("disable", "clear_tamper", user, pin)):
            return ref
        for name in users:
            view = self._users.get(name)
            if view is None:
                continue
            view.tamper = None
            view.tamper_announced = {}
            self.store.delete_setting(name, SETTING_TAMPER)
            self.store.log_event(name, "tamper_cleared", "")
        return {"ok": True, "cleared": users}

    def _answer_time_request(self, user: str, approve: bool, minutes: Any = None, pin: Any = None) -> dict[str, Any]:
        pending = self.pending_time_request(user)
        if pending is None:
            return {"ok": False, "error": f"{user} has not asked for more time"}
        sessions = [s.session_id for s in self._last_sessions if s.user == user and s.state == "active"]
        now = self.clock()
        if approve and self._time_request_stale(pending, now.date()):
            # asked yesterday, answered after midnight: granting would credit today
            self._expire_time_request(user, force=True)
            return {"ok": False, "error": f"{user} asked on {pending['day']}; the request expired at midnight"}
        if approve:
            granted = pending["minutes"] if minutes is None else minutes
            if isinstance(granted, bool) or not isinstance(granted, (int, float)) or not math.isfinite(granted) \
                    or not 1 <= granted <= 480:
                return {"ok": False, "error": "minutes must be between 1 and 480"}
            granted = int(granted)
            why = self._NOT_FOR_BONUS.get(self._status(user, now).limiting_factor or "")
            if why:
                # The minutes would change nothing now: say so to the parent rather than tell the
                # child "you got 30 more minutes".  The request stays open (deny it, or it expires).
                return {"ok": False, "error": f"more minutes would not help {user}: {why} "
                                              "(change the allowed hours or extend bedtime instead)"}
            if (ref := self._gate("grant", "time_request_answer", user, pin)):
                return ref
            self.timekeeper.add_bonus_minutes(user, now.date(), granted, reason="time request")
        self.store.delete_setting(user, SETTING_TIME_REQUEST)
        if approve:
            self.store.log_event(user, "time_request_approved", f"{granted} min")
            self._emit_user_event(user, "time_request_approved", minutes=granted)
            self.notify_sessions(sessions, self.messages("more_title"), self.messages("more_granted", minutes=granted), "info")
            return {"ok": True, "approved": True, "minutes": granted}
        self.store.log_event(user, "time_request_denied", f"{pending['minutes']} min")
        self._emit_user_event(user, "time_request_denied", minutes=pending["minutes"])
        self.notify_sessions(sessions, self.messages("more_title"), self.messages("more_denied"), "info")
        return {"ok": True, "approved": False}

    # -- profiles (holiday / school day) -------------------------------------------------------
    def _set_profile(self, user: Optional[str], name: Any, pin: Any = None) -> dict[str, Any]:
        """Switch one user - or, without a user, everybody who has it - to a profile ("normal":
        back to the usual limits).  A switch that gives more needs the parent PIN."""
        tk = self.timekeeper
        wanted = str(name if name is not None else "").strip().lower()
        if not wanted or len(wanted) > 32:
            return {"ok": False, "error": "profile required"}
        normal = wanted == "normal"
        if user:
            if not tk.is_managed(user) or not (normal or wanted in tk.profile_names(user)):
                return {"ok": False, "error": f"{user} has no profile {_clean(wanted, 32)}"}
            users = [user]
        else:
            users = [u for u in tk.managed_users() if (tk.profile_names(u) if normal else wanted in tk.profile_names(u))]
            if not users:
                return {"ok": False, "error": f"nobody has a profile {_clean(wanted, 32)}"}
        now = self.clock()
        if any(tk.is_loosening_profile(u, wanted, now) for u in users) \
                and (ref := self._gate("grant", "set_profile", user, pin)):
            return ref
        changed = []
        for name_ in users:
            before = tk.active_profile(name_) or "normal"
            tk.set_profile(name_, wanted)
            after = tk.active_profile(name_) or "normal"
            self._ensure_user(name_)
            if after != before:
                changed.append(name_)
                self._policy_cache.pop(name_, None)
                self._rules_policy_cache.pop(name_, None)
                self._emit_user_event(name_, "profile_changed", profile=after)
        return {"ok": True, "profile": wanted, "users": users, "changed": changed}

    def _set_rule(self, user: str, data: dict[str, Any], pin: Any = None) -> dict[str, Any]:
        """Create a rule, or change one (also one from config.yaml), from Home Assistant.

        Only the fields that are given change.  A new rule and a change that only
        restricts are free; anything that allows more needs the parent PIN."""
        base = self.timekeeper.policy_for(user)
        if base is None or base.unlimited:
            return {"ok": False, "error": f"{user} is not a managed user (rules only apply to those)"}
        name = str(data.get("rule") or data.get("name") or "").strip()
        if not name or len(name) > 80:
            return {"ok": False, "error": "rule (its name) is required"}
        slug = slugify(name)
        policy = self._rules_policy(user, base)
        existing = next((r for r in policy.rules if r.slug == slug), None)
        definition = dict(existing.definition) if existing else {}
        # "action" is the command's own name here, so the rule's action travels as "rule_action"
        definition.update({key: data[key] for key in RULE_FIELDS if key in data and key != "action"})
        if "rule_action" in data:
            definition["action"] = data["rule_action"]
        definition["name"] = existing.name if existing else name
        try:
            rule = parse_rule(definition, "rule")   # (ConfigError also for a yes/no field that is neither)
            # the user's rules as they would be - configured and from HA - must not give two
            # rules the same entity id
            check_rule_ids([r for r in policy.rules if r.slug != slug] + [rule], "rule")
        except (ConfigError, ValueError, TypeError, AttributeError) as exc:
            return {"ok": False, "error": str(exc)}
        custom = self._custom_rules(user)
        if existing is None and len(custom) >= MAX_CUSTOM_RULES:
            return {"ok": False, "error": f"too many rules from Home Assistant ({MAX_CUSTOM_RULES})"}
        if existing is not None and rule_loosens(existing, rule) and (ref := self._gate("grant", "rule_set", user, pin)):
            return ref
        self._store_custom_rules(user, {**{s: r.definition for s, r in custom.items()}, slug: rule.definition})
        self.store.log_event(user, "rule_set", f"{rule.name}: {json.dumps(rule.definition, sort_keys=True)[:400]}")
        return {"ok": True, "rule": slug, "created": existing is None, "definition": rule.definition}

    def _remove_rule(self, user: str, name: Any, pin: Any = None) -> dict[str, Any]:
        """Drop a rule made in Home Assistant, or the changes made there to a configured rule."""
        base = self.timekeeper.policy_for(user)
        slug = slugify(name or "")
        custom = self._custom_rules(user)
        if base is None or slug not in custom:
            if base is not None and any(r.slug == slug for r in base.rules):
                return {"ok": False, "error": f"{name} comes from config.yaml and was not changed here; switch it off instead"}
            return {"ok": False, "error": f"unknown rule {name}"}
        configured = next((r for r in base.rules if r.slug == slug), None)
        # without the rule (or with the configured one back) the user may be allowed more
        if (configured is None or rule_loosens(custom[slug], configured)) and (ref := self._gate("grant", "rule_remove", user, pin)):
            return ref
        self._store_custom_rules(user, {s: r.definition for s, r in custom.items() if s != slug})
        if configured is None:  # nothing is left of it: a rule of that name made later starts afresh
            for key in (f"rule_enabled:{slug}", f"rule_weekly_limit:{slug}"):
                self.store.delete_setting(user, key)
        self.store.log_event(user, "rule_remove", slug)
        return {"ok": True, "rule": slug, "restored": configured is not None}

    def _store_custom_rules(self, user: str, definitions: dict[str, Any]) -> None:
        if definitions:
            self.store.set_setting(user, SETTING_CUSTOM_RULES, definitions)
        else:
            self.store.delete_setting(user, SETTING_CUSTOM_RULES)
        self._custom_rules_cache.pop(user, None)
        self._rules_policy_cache.pop(user, None)
        self._policy_cache.pop(user, None)
        self._emit_user_event(user, "rules_changed")

    def _change_blocked(self, user: str, item: Any, add: bool, pin: Any = None) -> dict[str, Any]:
        """Add or remove a blocked app / website.  Blocking is free; lifting a block needs the parent PIN."""
        if not self.timekeeper.is_managed(user):
            return {"ok": False, "error": f"{user} is not a managed user (apps and websites are only blocked for those)"}
        items = self.blocked_items(user)
        if not add and str(item or "").strip().lower() in ("*", "all"):
            wanted: Optional[str] = None
        else:
            wanted = normalize_block_item(item)
            if wanted is None:
                return {"ok": False, "error": "give a program name (game.exe) or a website (example.com)"}
        if add:
            if _is_app_item(wanted) and not closable(wanted):
                return {"ok": False, "error": f"{wanted} is part of Windows or of PC Mole and cannot be blocked"}
            if wanted in items:
                return {"ok": True, "items": items}
            if len(items) >= MAX_BLOCKED_ITEMS:
                return {"ok": False, "error": f"the block list is full ({MAX_BLOCKED_ITEMS} entries)"}
            items = sorted(items + [wanted])
        else:
            if wanted is not None and wanted not in items:
                return {"ok": False, "error": f"{wanted} is not on the block list"}
            if (ref := self._gate("disable", "unblock_item", user, pin)):
                return ref
            items = [] if wanted is None else [i for i in items if i != wanted]
        if items:
            self.store.set_setting(user, SETTING_BLOCKED_ITEMS, items)
        else:
            self.store.delete_setting(user, SETTING_BLOCKED_ITEMS)
        self.store.log_event(user, "block_item" if add else "unblock_item", wanted or "all")
        self._emit_user_event(user, "blocklist_changed", item=wanted or "all", blocked=add)
        return {"ok": True, "items": items}

    # ------------------------------------------------------------------
    # commands from Home Assistant / the API
    # ------------------------------------------------------------------
    def _drain_commands(self) -> None:
        for _ in range(MAX_QUEUED_COMMANDS):   # what arrives meanwhile waits for the next tick
            try:
                object_id, payload = self._commands.get_nowait()
            except queue.Empty:
                return
            try:
                if object_id == "_agent_message":
                    self._handle_agent_message(*payload)
                elif object_id == "_block_done":
                    self._block_done(*payload)
                elif object_id == "_bad_report":
                    self._bad_report(*payload)
                else:
                    self.dispatch(object_id, payload)
            except Exception:  # noqa: BLE001
                log.exception("command %s failed", _clean(object_id, 60))

    def _bad_report(self, session_id: int, why: str) -> None:
        """An agent sent a report that is not one (see ``AgentReport.from_dict``): the real agent
        never does, so somebody is talking to the service in its place."""
        user = next((s.user for s in self._last_sessions if s.session_id == session_id), None)
        log.warning("report from session %s rejected: %s", session_id, _clean(why))
        if user is not None:
            self._flag_tamper(user, "report_rejected", f"session {session_id}: {why}")

    def _refuse(self, user: Optional[str], action: str, reason: str) -> dict[str, Any]:
        notice = {"ts": time.time(), "user": user, "action": action, "reason": reason}
        self._pin_notice = notice
        if user and user in self._users:
            self._users[user].last_refusal = notice
        log.warning("refused %s for %s: %s", action, user or "-", reason)
        self.store.log_event(user, "refused", f"{action}: {reason}")
        return {"ok": False, "error": reason}

    def _gate(self, kind: str, action: str, user: Optional[str] = None, pin: Any = None) -> Optional[dict[str, Any]]:
        """Return a refusal dict when the parent PIN is required and missing."""
        allowed, reason = self.pin.authorize(kind, pin)
        if allowed:
            return None
        return self._refuse(user, action, reason)

    def dispatch(self, object_id: str, payload: Any, pin: Any = None) -> dict[str, Any]:
        """Run an entity command: ``object_id`` is the entity key (``user_kevin_blocked``),
        ``payload`` the value HA would publish for it (``ON`` / ``OFF`` / ``PRESS`` / a number / text)."""
        if object_id == "cmd":
            return self._dispatch_json(payload if isinstance(payload, dict) else {})
        if isinstance(payload, bool):
            text = "ON" if payload else "OFF"
        else:
            text = payload.strip() if isinstance(payload, str) else str(payload)
        log.info("HA command %s = %r", object_id, "***" if object_id == "parent_pin" else text[:100])
        if self.cfg.workplace_mode and object_id in PARENTAL_PC_ENTITIES:
            return _workplace_refusal(object_id)
        now = self.clock()
        if object_id in ("shutdown", "reboot", "sleep", "hibernate", "cancel_shutdown"):
            if not self._power_action(object_id):
                return {"ok": False, "error": f"{object_id} is disabled in the configuration"}
        elif object_id == "lock_all":
            for s in self._last_sessions:
                if s.state == "active":
                    self._lock_session(s.session_id)
        elif object_id == "time_limits_enabled":
            on = text.upper() == "ON"
            if not on and (ref := self._gate("disable", "time_limits_off", None, pin)):
                return ref
            self.timekeeper.set_global_enabled(on)
        elif object_id == "broadcast_message":
            if text:
                self.notify_sessions([s.session_id for s in self._last_sessions if s.state == "active"],
                                     self.messages("message_title"), text, "info")
        elif object_id == "parent_pin":
            ok = self.pin.try_unlock(text)
            self._push_soon()
            if not ok:
                return {"ok": False, "error": "wrong pin"}
        elif object_id == "parent_present":
            present = text.upper() == "ON"
            if present and (ref := self._gate("parent_present", "parent_present", None, pin)):
                return ref
            self.timekeeper.set_parent_present(present)
            self._push_soon()
        elif object_id == "reload_config":
            self.reload_config()
        elif object_id == "usersim_relay":   # (on: admin level, the API checks the token)
            return self.set_usersim_relay(usersim_relay.wants_on(payload if isinstance(payload, bool) else text))
        elif object_id == "pcmole_mode":   # (admin level: the API checks the token)
            return self.set_mode(text)
        elif object_id in WORKPLACE_ENTITY_COMMANDS:   # (admin level: the API checks the token)
            what = WORKPLACE_ENTITY_COMMANDS[object_id]
            return self._set_workplace({what: True if what == "reset" else text})
        elif object_id == "check_updates":
            if self.winupdate is not None:
                self.winupdate.check_now()
        elif object_id == "install_updates":
            if self.winupdate is not None:
                self.winupdate.install()
        elif object_id == "pcmole_update_check":
            if self.updater is None:
                return {"ok": False, "error": "update checks are switched off (updates.enabled)"}
            self.updater.check_now()
        elif object_id == "pcmole_update_install":
            return self._install_self_update()
        elif object_id.startswith("launch_"):
            self._launch_app(object_id[7:])
        elif object_id.startswith("close_"):
            self._close_app(object_id[6:])
        elif object_id.startswith("cmd_"):
            self._run_custom(object_id[4:])
        elif object_id.startswith("user_"):
            return self._dispatch_user(object_id[5:], text, now, pin=pin)
        else:
            log.warning("unknown command entity %s", object_id)
            return {"ok": False, "error": f"unknown command {object_id}"}
        return {"ok": True}

    @staticmethod
    def _pause_until(data: dict[str, Any], now: datetime) -> Optional[float]:
        """When a pause asked for with ``minutes`` or ``until`` ends, as a timestamp; None when
        neither is given (a pause until somebody ends it).  ``until``: a time of day
        (``18:30`` - today, or tomorrow when that has passed), a date with a time
        (``2026-12-24T18:30``) or a timestamp.  ``ValueError`` for anything else, for an end
        that is not ahead and for one further away than ``MAX_PAUSE_MINUTES``."""
        minutes, until = data.get("minutes"), data.get("until")
        if minutes in (None, "") and until in (None, ""):
            return None
        if minutes not in (None, "") and until not in (None, ""):
            raise ValueError("give minutes or until, not both")
        now_ts = now.timestamp()
        if minutes not in (None, ""):
            if isinstance(minutes, bool) or not isinstance(minutes, (int, float, str)):
                raise ValueError("minutes must be a number")
            length = float(minutes)
            if not math.isfinite(length) or not 1 <= length <= MAX_PAUSE_MINUTES:
                raise ValueError(f"minutes must be between 1 and {MAX_PAUSE_MINUTES}")
            return now_ts + length * 60
        if isinstance(until, bool):
            raise ValueError("until must be a time")
        if isinstance(until, (int, float)):
            end = float(until)
        else:
            text = str(until).strip()
            if re.fullmatch(r"\d{1,2}:\d{2}(:\d{2})?", text):
                hour, minute = int(text.split(":")[0]), int(text.split(":")[1])
                if hour > 23 or minute > 59:
                    raise ValueError(f"until: {text!r} is not a time of day")
                moment = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
                if moment <= now:
                    moment += timedelta(days=1)
            else:
                try:
                    moment = datetime.fromisoformat(text)
                except ValueError:
                    raise ValueError(f"until: {text!r} is neither a time (18:30) nor a date with a time") from None
                if moment.tzinfo is None:
                    moment = moment.replace(tzinfo=now.tzinfo)
            end = moment.timestamp()
        if not math.isfinite(end) or end <= now_ts:
            raise ValueError("until must be ahead")
        if end - now_ts > MAX_PAUSE_MINUTES * 60:
            raise ValueError(f"until must be within {MAX_PAUSE_MINUTES // 1440} days")
        return end

    @staticmethod
    def _focus_minutes(value: Any) -> Optional[int]:
        """How long focus mode is to last: None (the user's default) or 1..MAX_FOCUS_MINUTES.
        Anything else is refused - a stored end that is no date would break every later tick."""
        if value is None or value == "":
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            raise ValueError("minutes must be a number")
        minutes = float(value)
        if not math.isfinite(minutes) or not 1 <= minutes <= MAX_FOCUS_MINUTES:
            raise ValueError(f"minutes must be between 1 and {MAX_FOCUS_MINUTES}")
        return int(minutes)

    def _notify_focus(self, session_ids: list[int], policy: Optional[UserPolicy]) -> None:
        """Tell the user that focus mode is on (their ``focus.message``, in the language in force)."""
        text = focus_text(self.messages, policy.focus) if policy else self.messages("focus_on")
        self.notify_sessions(session_ids, self.messages("focus_title"), text, "info")

    def _focus_gate(self, user: str, policy: Optional[UserPolicy], pin: Any) -> Optional[dict[str, Any]]:
        """Focus mode that pauses the time budget gives the user more time: that needs the
        parent PIN (kind ``focus``).  Focus that counts towards the limit only restricts."""
        if policy is None or policy.unlimited or policy.focus.counts_toward_limit:
            return None
        return self._gate("focus", "focus_on", user, pin)

    # -- the relay to the user simulator (tools/usersim; see usersim_relay) -------------------------
    def usersim_relay_until(self) -> Optional[float]:
        """When the relay switches itself off; None while it is off.  Its time being up switches
        it off here, which the event log notes."""
        stored = self.store.get_setting(Store.GLOBAL, SETTING_USERSIM_RELAY)
        if stored is None:
            return None
        until = usersim_relay.relay_until(stored, self.clock().timestamp())
        if until is None:
            self.store.delete_setting(Store.GLOBAL, SETTING_USERSIM_RELAY)
            self.store.log_event(None, "usersim_relay", "off: its time was up")
            log.info("user simulator relay: off, its time was up")
            self._push_soon()
        return until

    def set_usersim_relay(self, on: bool, hours: Any = None) -> dict[str, Any]:
        """Switch the relay on for ``hours`` (``usersim_relay.DEFAULT_HOURS``) or off."""
        now = self.clock()
        if on:
            length = usersim_relay.hours_value(hours)
            until = now.timestamp() + length * 3600
            self.store.set_setting(Store.GLOBAL, SETTING_USERSIM_RELAY, {"until": until, "since": now.timestamp()})
            self.store.log_event(None, "usersim_relay", f"on for {length:g} h, until {_iso(until, now.tzinfo)}")
            log.warning("user simulator relay: on for %g h (the admin token can drive a simulator in a user's session)",
                        length)
            result: dict[str, Any] = {"ok": True, "on": True, "until": _iso(until, now.tzinfo)}
        else:
            if self.store.get_setting(Store.GLOBAL, SETTING_USERSIM_RELAY) is not None:
                self.store.delete_setting(Store.GLOBAL, SETTING_USERSIM_RELAY)
                self.store.log_event(None, "usersim_relay", "off")
                log.info("user simulator relay: off")
            result = {"ok": True, "on": False}
        self._push_soon()
        return result

    def api_usersim(self, user: Optional[str]) -> dict[str, Any]:
        """For the API's relay: is it on, and the sessions of ``user`` (of everybody without one)."""
        with self._lock:
            until = self.usersim_relay_until()
            sessions = [s for s in self._last_sessions if s.logged_in and (user is None or s.user == user)]
            return {"on": until is not None, "until": _iso(until, self.clock().tzinfo) if until else None,
                    "workplace": self.cfg.workplace_mode, "sessions": [s.session_id for s in sessions],
                    "users": {s.session_id: s.user for s in sessions}}

    def api_usersim_log(self, user: str, what: str) -> None:
        """A request the relay passed on to a user's simulator: in the event log, for everybody to see."""
        self.store.log_event(user, "usersim", _clean(what, 200))

    def _push_soon(self) -> None:
        """Something every payload shows changed: send the API clients the state on the next tick."""
        self._last_api_push = NEVER

    def _dispatch_user(self, rest: str, text: str, now: datetime, pin: Any = None) -> dict[str, Any]:
        user = sub = None
        for slug in sorted(self.slugs.slugs(), key=len, reverse=True):
            if rest.startswith(slug + "_"):
                user, sub = self.slugs.user(slug), rest[len(slug) + 1:]
                break
        if user is None or sub is None or user not in self._users:
            log.warning("command for unknown user: %s", _clean(rest, 80))
            return {"ok": False, "error": "unknown user"}
        if self.cfg.workplace_mode and sub not in WORKPLACE_USER_COMMANDS:
            return _workplace_refusal(sub)
        today = now.date()
        tk = self.timekeeper
        policy = tk.policy_for(user)
        sessions = [s.session_id for s in self._last_sessions if s.user == user and s.logged_in]
        active = [s.session_id for s in self._last_sessions if s.user == user and s.state == "active"]
        on = text.upper() == "ON"
        result: dict[str, Any] = {"ok": True}

        def number() -> float:
            return float(text)

        if sub == "limit_today":
            minutes = max(0, int(number()))
            if tk.is_loosening_limit(user, "today", minutes, today) and (ref := self._gate("grant", "limit_today", user, pin)):
                return ref
            tk.set_limit_today(user, today, minutes)
        elif sub in ("weekday_limit", "weekend_limit"):
            minutes = max(0, int(number()))
            scope = sub[:-len("_limit")]
            if tk.is_loosening_limit(user, scope, minutes, today) and (ref := self._gate("grant", sub, user, pin)):
                return ref
            (tk.set_weekday_limit if scope == "weekday" else tk.set_weekend_limit)(user, minutes)
        elif sub == "weekly_limit":
            # 0 (the entity's minimum) or less is stored as such and means "no weekly limit";
            # dropping the override instead would bring the configured limit back
            weekly = max(0, int(number()))
            if tk.is_loosening_limit(user, "weekly", weekly, today) and (ref := self._gate("grant", "weekly_limit", user, pin)):
                return ref
            tk.set_weekly_limit(user, weekly)
        elif sub == "bonus_today":
            minutes = number()
            # the number shows and sets what this PC granted (other PCs' bonus is theirs to change)
            if minutes > tk.local_bonus_seconds(user, today) / 60 and (ref := self._gate("grant", "bonus_today", user, pin)):
                return ref
            tk.set_bonus_minutes(user, today, minutes)
        elif sub in ("add_15", "add_30", "add_minutes"):
            minutes = 15 if sub == "add_15" else 30 if sub == "add_30" else number()
            if minutes <= 0:
                return {"ok": True}
            if (ref := self._gate("grant", sub, user, pin)):
                return ref
            tk.add_bonus_minutes(user, today, minutes)
        elif sub.startswith("reward_"):
            if policy is None:
                return {"ok": False, "error": "no policy"}
            reward = next((r for r in policy.rewards if r.slug == sub[7:]), None)
            if reward is None:
                return {"ok": False, "error": f"unknown reward {sub[7:]}"}
            if (ref := self._gate("grant", "reward", user, pin)):
                return ref
            ok, why = tk.claim_reward(user, reward, today)
            if ok:
                self.notify_sessions(active, self.messages("bonus_title"),
                                     self.messages("reward_claimed", reward=reward.name, minutes=reward.minutes), "info")
                self._emit_user_event(user, "reward_claimed", reward=reward.name, minutes=reward.minutes)
            result = {"ok": ok, "error": why or None}
        elif sub == "limit_enabled":
            if not on and (ref := self._gate("disable", "limit_enabled_off", user, pin)):
                return ref
            tk.set_limit_enabled(user, on)
        elif sub == "blocked":
            if not on and (ref := self._gate("unblock", "unblock", user, pin)):
                return ref
            tk.set_manually_blocked(user, on)
        elif sub == "bedtime_extension":
            minutes = max(0, int(number()))
            night = tk.bedtime_day(user, now)
            if minutes > tk.local_bedtime_extension_minutes(user, night) and (ref := self._gate("bedtime", "bedtime_extension", user, pin)):
                return ref
            tk.set_bedtime_extension(user, night, minutes)
        elif sub == "extend_bedtime_30":
            if (ref := self._gate("bedtime", "extend_bedtime", user, pin)):
                return ref
            tk.extend_bedtime(user, tk.bedtime_day(user, now), 30, now)   # from now when bedtime has passed
        elif sub == "focus_mode":
            if on:
                if (ref := self._focus_gate(user, policy, pin)):
                    return ref
                stored = self.store.get_setting(user, "focus_minutes", 0)
                minutes = min(int(stored), MAX_FOCUS_MINUTES) if isinstance(stored, (int, float)) and 1 <= stored < math.inf else None
                tk.start_focus(user, now, minutes)
                self._notify_focus(active, policy)
            else:
                if (ref := self._gate("focus_off", "focus_off", user, pin)):
                    return ref
                tk.stop_focus(user, now)
        elif sub == "focus_minutes":
            self.store.set_setting(user, "focus_minutes", self._focus_minutes(number()))
        elif sub == "breaks_enabled":
            tk.set_breaks_enabled(user, on)
        elif sub.startswith("rule_") and policy is not None:
            return self._dispatch_rule(user, self._rules_policy(user, policy), sub[5:], text, today, pin)
        elif sub == "display":
            result = self._display_power(active, on)
        elif sub == "volume":
            self._send_agent(active, {"type": "volume", "level": int(number())})
        elif sub == "muted":
            self._send_agent(active, {"type": "mute", "muted": on})
        elif sub == "screenshot":
            result = self.request_screenshot(user, pin=pin)
        elif sub == "logoff":
            for sid in sessions:
                self._logoff_session(sid)
        elif sub == "lock":
            for sid in sessions:
                self._lock_session(sid)
        elif sub == "message":
            if text:
                self.notify_sessions(sessions, self.messages("message_title"), text, "info")
        elif sub in ("block_item", "unblock_item"):
            if not text:
                return {"ok": True}
            result = self._change_blocked(user, text, add=sub == "block_item", pin=pin)
        elif sub == "clear_tamper":
            result = self._clear_tamper(user, pin)
        elif sub in ("approve_time_request", "deny_time_request"):
            result = self._answer_time_request(user, sub == "approve_time_request", pin=pin)
        elif sub == "profile":
            result = self._set_profile(user, text, pin)
        elif sub in ("sign_in_from", "sign_out_at"):
            result = self._set_sign_in_edge(user, policy, sub == "sign_in_from", text, today, pin)
        else:
            log.warning("unknown user command %s for %s", _clean(sub, 60), user)
            return {"ok": False, "error": f"unknown user command {sub}"}
        return result

    def _set_sign_in_edge(self, user: str, policy: Optional[UserPolicy], start: bool, text: str, today: date,
                          pin: Any) -> dict[str, Any]:
        """One end of the sign-in hours, from its time entity: today's other end is kept, and
        the two then hold for every day (they replace config.yaml's until clear_overrides)."""
        if policy is None or policy.unlimited:
            return {"ok": False, "error": f"{user} has no limits: sign-in hours do not apply"}
        try:
            minute = time_of_day(text)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        span = self.timekeeper.sign_in_span(user, today.weekday(), policy) or (0, 0)
        begin, end = (minute, span[1]) if start else (span[0], minute)
        if begin == end and begin != 0:
            return {"ok": False, "error": "sign-in from and sign-out at cannot be the same time"}
        # (00:00 to 00:00 is the whole day: no sign-in hours; an end at 00:00 is midnight)
        hours = "all" if begin == end else f"{_hhmm(begin)}-{_hhmm(end)}"
        return self._set_sign_in_hours(user, hours, pin)

    def _set_sign_in_hours(self, user: str, hours: Optional[object], pin: Any,
                           action: str = "sign_in_hours") -> dict[str, Any]:
        """Sign-in hours from Home Assistant (None: config.yaml's again); wider ones need the PIN."""
        tk = self.timekeeper
        try:
            tk.check_sign_in_hours(hours)
        except ValueError as exc:
            return {"ok": False, "error": f"sign-in hours: {exc}"}
        if tk.is_loosening_sign_in(user, hours) and (ref := self._gate("grant", action, user, pin)):
            return ref
        tk.set_sign_in_hours(user, hours)
        return {"ok": True}

    def _dispatch_rule(self, user: str, policy: UserPolicy, rest: str, text: str, today: date, pin: Any) -> dict[str, Any]:
        for rule in sorted(policy.rules, key=lambda r: len(r.slug), reverse=True):
            if rest == rule.slug + "_enabled":
                on = text.upper() == "ON"
                if not on and (ref := self._gate("disable", "rule_off", user, pin)):
                    return ref
                self.rules.set_rule_enabled(user, rule.slug, on)
                break
            if rest == rule.slug + "_limit_today":
                minutes = int(float(text))
                # the entity's maximum (and anything negative) means "no limit today", which is
                # stored as NO_LIMIT: dropping the override would bring the configured limit back
                limit = NO_LIMIT if (minutes >= 1440 or minutes < 0) else minutes
                if self.rules.is_loosening_rule_limit(user, rule, limit, today) and (ref := self._gate("grant", "rule_limit", user, pin)):
                    return ref
                self.rules.set_rule_limit_today(user, rule.slug, today, limit)
                break
            if rest == rule.slug + "_weekly_limit":
                minutes = int(float(text))   # 0 (the entity's minimum) or less: no weekly limit
                if self.rules.is_loosening_rule_weekly_limit(user, rule, minutes) and (ref := self._gate("grant", "rule_weekly_limit", user, pin)):
                    return ref
                self.rules.set_rule_weekly_limit(user, rule.slug, minutes)
                break
        else:
            return {"ok": False, "error": f"unknown rule command {rest}"}
        return {"ok": True}

    def _dispatch_json(self, data: dict[str, Any]) -> dict[str, Any]:
        action = str(data.get("action", "")).lower()
        if self.cfg.workplace_mode and action in PARENTAL_ACTIONS:
            return _workplace_refusal(action)
        if action == "set_workplace":   # (admin level: the API checks the token)
            log.info("JSON command: %s", _redact(data))
            return self._set_workplace(data)
        if action == "usersim_relay":   # (on: admin level, the API checks the token)
            log.info("JSON command: %s", _redact(data))
            return self.set_usersim_relay(usersim_relay.wants_on(data.get("on", True)), data.get("hours"))
        if action == "set_mode":   # (admin level: the API checks the token)
            log.info("JSON command: %s", _redact(data))
            return self.set_mode(data.get("mode"))
        user = str(data.get("user") or "").strip().lower() or None
        if user is None and data.get("user") is not None:
            # an empty name (a template that rendered to nothing) must not mean "everyone"
            return {"ok": False, "error": "user is empty"}
        pin = data.get("pin")
        now = self.clock()
        today = now.date()
        if action == "peer_usage":
            # Home Assistant repeats this every half minute: handled here, and kept out of the log
            if self.fleet is None:
                return {"ok": False, "error": "fleet.enabled is false"}
            if not isinstance(data.get("peers"), dict):
                return {"ok": False, "error": "peers required"}
            log.debug("usage of %d other PC(s) from Home Assistant", len(data["peers"]))
            return {"ok": True, "peers": self.fleet.update_peers(data["peers"]),
                    "shared_budget": bool(self.cfg.time_limits.shared_budget)}
        log.info("JSON command: %s", _redact(data))
        sessions = [s.session_id for s in self._last_sessions if (user is None or s.user == user) and s.logged_in]
        active = [s.session_id for s in self._last_sessions if (user is None or s.user == user) and s.state == "active"]
        if "session" in data:
            sessions = active = [int(data["session"])]
        tk = self.timekeeper
        result: dict[str, Any] = {"ok": True}
        # A name in a command is no reason to start managing somebody (manage_unknown_users):
        # only users we have met - configured, seen logged in, or with something stored - count.
        known = bool(user) and (user in self._users or self.cfg.user_policy(user) is not None
                                or (valid_account_name(user) and bool(self.store.settings_for(user))))
        policy = self._rules_policy(user, tk.policy_for(user, create=known)) if user else None

        def need_user() -> Optional[dict[str, Any]]:
            if not user:
                return {"ok": False, "error": "user required"}
            if not known:
                return {"ok": False, "error": f"unknown user {_clean(user, 40)}"}
            return None

        if action in ("logoff", "lock", "notify") and user and not sessions:
            return {"ok": False, "error": f"{user} has no session on this PC"}
        if action in ("shutdown", "reboot", "sleep", "hibernate", "cancel_shutdown"):
            if not self._power_action(action, delay=data.get("delay"), message=data.get("message")):
                return {"ok": False, "error": f"{action} is disabled in the configuration"}
        elif action == "logoff":
            for sid in sessions:
                self._logoff_session(sid)
        elif action == "lock":
            for sid in sessions:
                self._lock_session(sid)
        elif action == "notify":
            self.notify_sessions(sessions, str(data.get("title", self.messages("message_title"))), str(data.get("message", "")),
                                 notify_level(data.get("level", "info")))
        elif action == "wol":
            if not data.get("mac"):
                return {"ok": False, "error": "mac required"}
            send_wol(str(data["mac"]), str(data.get("broadcast", self.cfg.power.wol_broadcast)), int(data.get("port", self.cfg.power.wol_port)))
        elif action in ("add_minutes", "earn"):
            if (err := need_user()):
                return err
            minutes = float(data.get("minutes", 15))
            if minutes > 0 and (ref := self._gate("grant", action, user, pin)):
                return ref
            if action == "earn":
                tk.earn_minutes(user, today, minutes, reason=str(data.get("reason", "")))
                self._emit_user_event(user, "reward_claimed", reward=data.get("reason"), minutes=minutes)
            else:
                tk.add_bonus_minutes(user, today, minutes)
        elif action == "reward":
            if (err := need_user()) or policy is None:
                return err or {"ok": False, "error": "no policy"}
            slug = slugify(data.get("name", ""))
            reward = next((r for r in policy.rewards if r.slug == slug), None)
            if reward is None:
                return {"ok": False, "error": f"unknown reward {data.get('name')}"}
            if (ref := self._gate("grant", "reward", user, pin)):
                return ref
            ok, why = tk.claim_reward(user, reward, today)
            if ok:
                self.notify_sessions(active, self.messages("bonus_title"),
                                     self.messages("reward_claimed", reward=reward.name, minutes=reward.minutes), "info")
                self._emit_user_event(user, "reward_claimed", reward=reward.name, minutes=reward.minutes)
            result = {"ok": ok, "error": why or None}
        elif action == "set_bonus":
            if (err := need_user()):
                return err
            minutes = float(data.get("minutes", 0))
            if minutes > tk.local_bonus_seconds(user, today) / 60 and (ref := self._gate("grant", action, user, pin)):
                return ref
            tk.set_bonus_minutes(user, today, minutes)
        elif action == "set_limit":
            if (err := need_user()):
                return err
            minutes = data.get("minutes")
            minutes = None if minutes is None else int(minutes)
            scope = str(data.get("scope", "today"))
            if scope not in ("today", "weekday", "weekend", "weekly"):
                return {"ok": False, "error": f"unknown scope {scope}"}
            # No minutes: drop the override, the configured limit applies again.  "No limit" is a
            # value of its own - 0 for the week (stored as such), a whole day for the others -
            # because dropping the override would bring the configured limit back instead.
            if minutes is not None and scope == "weekly":
                minutes = max(0, minutes)
            elif minutes is not None and minutes < 0:
                minutes = NO_LIMIT
            if tk.is_loosening_limit(user, scope, minutes, today) and (ref := self._gate("grant", action, user, pin)):
                return ref
            if scope == "today":
                tk.set_limit_today(user, today, minutes)
            elif scope == "weekday":
                tk.set_weekday_limit(user, minutes)
            elif scope == "weekend":
                tk.set_weekend_limit(user, minutes)
            else:
                tk.set_weekly_limit(user, minutes)
        elif action == "clear_overrides":
            if (err := need_user()):
                return err
            if (ref := self._gate("grant", action, user, pin)):
                return ref
            tk.set_limit_today(user, today, None)
            tk.set_weekday_limit(user, None)
            tk.set_weekend_limit(user, None)
            tk.set_weekly_limit(user, None)
            tk.set_bonus_minutes(user, today, 0)
            tk.set_bedtime_extension(user, tk.bedtime_day(user, now), 0)
            if tk.sign_in_override(user) is not None:
                tk.set_sign_in_hours(user, None)
        elif action == "set_sign_in_hours":
            if (err := need_user()):
                return err
            if policy is None or policy.unlimited:
                return {"ok": False, "error": f"{user} has no limits: sign-in hours do not apply"}
            # no hours (or empty ones): config.yaml's sign-in hours apply again
            hours = data.get("hours")
            if hours is None or (isinstance(hours, str) and not hours.strip()):
                hours = None
            result = self._set_sign_in_hours(user, hours, pin, action)
        elif action in ("block", "unblock"):
            if (err := need_user()):
                return err
            if action == "unblock" and (ref := self._gate("unblock", action, user, pin)):
                return ref
            # block with "minutes" or "until": the pause ends by itself ("off until dinner is over")
            until = self._pause_until(data, now) if action == "block" else None
            if until is not None and tk.is_loosening_pause(user, until) \
                    and (ref := self._gate("unblock", "block_until", user, pin)):
                return ref   # a pause without an end made into one with an end is a kind of unblocking
            tk.set_manually_blocked(user, action == "block", until)
            if until is not None:
                result = {"ok": True, "until": _iso(until, now.tzinfo)}
        elif action == "limit_enabled":
            if (err := need_user()):
                return err
            enabled = bool(data.get("enabled", True))
            if not enabled and (ref := self._gate("disable", action, user, pin)):
                return ref
            tk.set_limit_enabled(user, enabled)
        elif action == "limits":
            enabled = bool(data.get("enabled", True))
            if not enabled and (ref := self._gate("disable", "time_limits_off", None, pin)):
                return ref
            tk.set_global_enabled(enabled)
        elif action == "focus":
            if (err := need_user()):
                return err
            allow = data.get("allow")
            allow = [str(a) for a in allow if str(a).strip()] if isinstance(allow, list) else None
            # an extra allow-list decides what may run while the time limit is paused: that is a grant
            if allow and (ref := self._gate("grant", "focus_allow", user, pin)):
                return ref
            minutes = self._focus_minutes(data.get("minutes"))
            if (ref := self._focus_gate(user, tk.policy_for(user, create=False), pin)):
                return ref
            until = tk.start_focus(user, now, minutes, allow or None)
            self._notify_focus(active, policy)
            result = {"ok": True, "until": until}
        elif action == "focus_off":
            if (err := need_user()):
                return err
            if (ref := self._gate("focus_off", action, user, pin)):
                return ref
            tk.stop_focus(user, now)
        elif action in ("extend_bedtime", "bedtime_extension"):
            if (err := need_user()):
                return err
            if (ref := self._gate("bedtime", action, user, pin)):
                return ref
            minutes = max(0, int(data.get("minutes", 30)))
            night = tk.bedtime_day(user, now)
            if action == "extend_bedtime":
                tk.extend_bedtime(user, night, minutes, now)
            else:
                tk.set_bedtime_extension(user, night, minutes)
        elif action == "rule_enabled":
            if (err := need_user()) or policy is None:
                return err or {"ok": False, "error": "no policy"}
            slug = slugify(data.get("rule", ""))
            if slug not in {r.slug for r in policy.rules}:
                return {"ok": False, "error": f"unknown rule {data.get('rule')}"}
            enabled = bool(data.get("enabled", True))
            if not enabled and (ref := self._gate("disable", action, user, pin)):
                return ref
            self.rules.set_rule_enabled(user, slug, enabled)
        elif action == "rule_limit":
            if (err := need_user()) or policy is None:
                return err or {"ok": False, "error": "no policy"}
            slug = slugify(data.get("rule", ""))
            rule = next((r for r in policy.rules if r.slug == slug), None)
            if rule is None:
                return {"ok": False, "error": f"unknown rule {data.get('rule')}"}
            minutes = data.get("minutes")
            minutes = None if minutes is None else int(minutes)
            scope = str(data.get("scope", "today"))
            if scope not in ("today", "weekly"):
                return {"ok": False, "error": f"unknown scope {scope}"}
            if scope == "weekly":
                # no minutes: back to the configured weekly budget; 0 or less: no weekly budget
                configured = rule.weekly_limit_minutes if minutes is None else minutes
                if self.rules.is_loosening_rule_weekly_limit(user, rule, configured) and (ref := self._gate("grant", action, user, pin)):
                    return ref
                self.rules.set_rule_weekly_limit(user, slug, minutes)
            else:
                if minutes is not None and minutes < 0:
                    minutes = NO_LIMIT  # stored: "no limit today" (None drops the override: the configured limit again)
                if self.rules.is_loosening_rule_limit(user, rule, minutes, today) and (ref := self._gate("grant", action, user, pin)):
                    return ref
                self.rules.set_rule_limit_today(user, slug, today, minutes)
        elif action in ("rule_set", "set_rule"):
            if (err := need_user()):
                return err
            result = self._set_rule(user, data, pin)
        elif action in ("rule_remove", "remove_rule"):
            if (err := need_user()):
                return err
            result = self._remove_rule(user, data.get("rule", data.get("name")), pin)
        elif action == "display":
            result = self._display_power(active, bool(data.get("on", False)))
        elif action == "breaks":
            if (err := need_user()):
                return err
            tk.set_breaks_enabled(user, bool(data.get("enabled", True)))
        elif action == "volume":
            self._send_agent(active, {"type": "volume", "level": int(data.get("level", 50))})
        elif action == "mute":
            self._send_agent(active, {"type": "mute", "muted": bool(data.get("muted", True))})
        elif action == "screenshot":
            if (err := need_user()):
                return err
            result = self.request_screenshot(user, pin=pin)
        elif action == "launch":
            result = self._launch_app(slugify(data.get("name", "")), command=data.get("command"), user=user)
        elif action == "close_app":
            result = self._close_app(slugify(data.get("name", "")), process=data.get("process"), user=user)
        elif action == "parent_present":
            present = bool(data.get("present", True))
            if present and (ref := self._gate("parent_present", action, None, pin)):
                return ref
            tk.set_parent_present(present)
            self._push_soon()
        elif action == "pin":
            ok = self.pin.try_unlock(data.get("pin", data.get("value")))
            self._push_soon()
            result = {"ok": ok, "error": None if ok else "wrong pin"}
        elif action == "pin_lock":
            self.pin.lock()
            self._push_soon()
        elif action == "check_updates":
            if self.winupdate is not None:
                self.winupdate.check_now()
        elif action == "install_updates":
            ok = bool(self.winupdate is not None and self.winupdate.install())
            result = {"ok": ok, "error": None if ok else "install not allowed or unavailable"}
        elif action in ("block_item", "unblock_item"):
            if (err := need_user()):
                return err
            result = self._change_blocked(user, data.get("item", data.get("name")), add=action == "block_item", pin=pin)
        elif action == "usage_report":
            if (err := need_user()):
                return err
            hours = data.get("hours")
            result = {"ok": True, "report": self.usage_report(user, None if hours is None else float(hours), now)}
        elif action == "pcmole_update_check":
            if self.updater is None:
                return {"ok": False, "error": "update checks are switched off (updates.enabled)"}
            self.updater.check_now()
        elif action == "pcmole_update_install":
            result = self._install_self_update()
        elif action == "run":
            self._run_custom(slugify(data.get("name", "")))
        elif action == "reload":
            result = self.reload_config()
        elif action == "refresh":
            self._perform_resync()
        elif action == "clear_tamper":
            result = self._clear_tamper(user, pin)   # without a user: everybody's
        elif action == "my_page_link":
            if (err := need_user()):
                return err
            result = self.my_page_link(user)
        elif action == "time_request_answer":
            if (err := need_user()):
                return err
            result = self._answer_time_request(user, bool(data.get("approve", False)), data.get("minutes"), pin)
        elif action == "set_profile":
            if user and (err := need_user()):
                return err
            result = self._set_profile(user, data.get("profile"), pin)   # without a user: everybody who has it
        elif action == "set":
            # entity command from the native integration: {"action":"set","entity":"user_kevin_blocked","value":"ON"}
            entity = str(data.get("entity", "") or "")
            if not entity or entity == "cmd":
                return {"ok": False, "error": "entity required"}
            result = self.dispatch(entity, data.get("value", ""), pin=pin)
        else:
            log.warning("unknown JSON command: %s", _redact(data))
            return {"ok": False, "error": f"unknown action {action!r}"}
        return result

    def _power_action(self, action: str, delay=None, message=None) -> bool:
        """Run a power action; False when it is switched off in the configuration."""
        p = self.cfg.power
        allowed = {"shutdown": p.allow_shutdown, "reboot": p.allow_reboot, "sleep": p.allow_sleep,
                   "hibernate": p.allow_hibernate, "cancel_shutdown": True}
        if not allowed.get(action):
            log.warning("power action %s is disabled in config", action)
            return False
        active = [s.session_id for s in self._last_sessions if s.state == "active"]
        if action in ("shutdown", "reboot"):
            d = p.shutdown_delay_seconds if delay is None else max(0, int(delay))
            announcement = self.messages("power_shutdown" if action == "shutdown" else "power_reboot", seconds=d)
            self.notify_sessions(active, self.messages("power_title"), message or announcement, "warning")
            self.store.flush()
            if action == "shutdown":
                self.power.shutdown(message or "Shutdown requested by Home Assistant", d)
            else:
                self.power.reboot(message or "Reboot requested by Home Assistant", d)
        elif action == "cancel_shutdown":
            self.power.cancel()
        else:
            self.store.flush()
            ok = self.power.sleep() if action == "sleep" else self.power.hibernate()
            if not ok:
                log.error("%s failed", action)
        return True

    def _display_power(self, session_ids: list[int], on: bool) -> dict[str, Any]:
        """Turn the display of these sessions (seats) off or on, through their agents."""
        if not self.cfg.agent.display_control:
            return {"ok": False, "error": "display control is switched off (agent.display_control)"}
        sent = self._send_agent(session_ids, {"type": "display", "on": bool(on)})
        if sent:
            self.store.log_event(None, "display", f"{'on' if on else 'off'} in session(s) {sorted(session_ids)}")
        return {"ok": sent > 0, "sessions": sent, "error": None if sent else "no agent session to switch the display in"}

    def _install_self_update(self) -> dict[str, Any]:
        if self.updater is None:
            return {"ok": False, "error": "update checks are switched off (updates.enabled)"}
        ok, why = self.updater.install()
        if ok:
            self.store.log_event(None, "pcmole_update", "install requested")
            try:
                self.store.flush()  # the installer stops the service
            except Exception:  # noqa: BLE001
                log.exception("flush before the update failed")
            self._perform_resync()
        return {"ok": ok, "error": why or None}

    def _run_custom(self, slug: str) -> None:
        cmd: Optional[CustomCommand] = next((c for c in self.cfg.commands if c.slug == slug), None)
        if cmd is None:
            log.warning("unknown custom command %s", slug)
            return
        log.info("running custom command %s (%s)", cmd.name, cmd.run_as)
        if cmd.run_as == "user":
            if self.agent_server is None:
                log.warning("cannot run %s as user: agents disabled", cmd.name)
                return
            targets = [s.session_id for s in self._last_sessions
                       if s.state == "active" and (cmd.user is None or s.user == cmd.user.lower())]
            for sid in targets:
                self.agent_server.send(sid, {"type": "run", "command": cmd.command})
            return
        creation = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            subprocess.Popen(cmd.command, shell=True, creationflags=creation)  # noqa: S602 - operator-configured command
        except Exception as exc:  # noqa: BLE001
            log.error("custom command %s failed: %s", cmd.name, exc)

    # -- launch / close apps ---------------------------------------------------------
    def _app(self, slug: str) -> Optional[AppLauncher]:
        return next((a for a in self.cfg.apps if a.slug == slug), None)

    def _launch_app(self, slug: str, command: Optional[str] = None, user: Optional[str] = None) -> dict[str, Any]:
        app = self._app(slug)
        if app is None and not command:
            return {"ok": False, "error": f"unknown app {slug}"}
        if app is not None and not app.launch and not command:
            return {"ok": False, "error": f"app {app.name} has no launch command"}
        target_user = user or (app.user if app else None)
        targets = [s.session_id for s in self._last_sessions
                   if s.state == "active" and (target_user is None or s.user == target_user)]
        sent = self._send_agent(targets, {"type": "run", "command": command or app.launch})
        log.info("launch %s in %d session(s)", app.name if app else command, sent)
        self.store.log_event(target_user, "launch", app.name if app else str(command)[:100])
        return {"ok": sent > 0, "sessions": sent, "error": None if sent else "no agent session to launch in"}

    def _close_app(self, slug: str, process: Optional[str] = None, user: Optional[str] = None) -> dict[str, Any]:
        app = self._app(slug)
        name = (process or (app.process_name if app else None) or "").lower()
        if not name:
            return {"ok": False, "error": f"unknown app {slug}"}
        if not closable(name):
            return {"ok": False, "error": f"refusing to close {name}"}
        target_user = user or (app.user if app else None)
        targets = [s.session_id for s in self._last_sessions
                   if s.state == "active" and (target_user is None or s.user == target_user)]
        sent = self._send_agent(targets, {"type": "close", "name": name, "tab": False, "reason": "Closed from Home Assistant"})
        self.store.log_event(target_user, "close_app", name)
        return {"ok": sent > 0, "sessions": sent, "error": None if sent else "no agent session"}

    # -- screenshots ------------------------------------------------------------------------
    def screenshot_allowed(self, user: str) -> bool:
        sc = self.cfg.screenshots
        if not sc.enabled or self.cfg.workplace_mode:   # (the configuration already turns them off there)
            return False
        if sc.users:
            return user.lower() in sc.users
        return self.timekeeper.is_managed(user)

    def request_screenshot(self, user: str, pin: Any = None) -> dict[str, Any]:
        sc = self.cfg.screenshots
        if not self.screenshot_allowed(user):
            return self._refuse(user, "screenshot", "screenshots disabled for this user")
        if sc.require_pin and self.pin.enabled and (ref := self._gate("screenshot", "screenshot", user, pin)):
            return ref
        sessions = [s for s in self._last_sessions if s.user == user and s.state == "active" and not s.locked]
        if not sessions:
            return {"ok": False, "error": "user has no active unlocked session"}
        best = self._pick_session(sessions) or sessions[0]
        req_id = secrets.token_hex(6)
        message = {"type": "screenshot", "id": req_id, "max_width": sc.max_width, "format": sc.format,
                   "quality": sc.quality, "notify": sc.notify_user}
        if not self._send_agent([best.session_id], message):
            return {"ok": False, "error": "no agent connected in the user's session"}
        mono = self._mono()
        self._pending_screenshots[req_id] = {"user": user, "session": best.session_id, "at": mono}
        # drop stale requests
        for rid in [r for r, info in self._pending_screenshots.items() if mono - info["at"] > 120]:
            self._pending_screenshots.pop(rid, None)
        self.store.log_event(user, "screenshot_requested", f"session {best.session_id}")
        return {"ok": True, "id": req_id}

    def api_said_by(self, origin: Optional[str]):
        """A context in which the events this thread logs record who asked (the API wraps a
        command, a reload and a configuration write in it): ``Store.said_by``."""
        return self.store.said_by(origin)

    def api_command(self, data: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            try:
                result = self._dispatch_json(data)
            except (ValueError, TypeError, KeyError, OverflowError) as exc:
                log.warning("bad command %s: %s", _redact(data), exc)
                result = {"ok": False, "error": f"invalid value: {exc}"}
            except sqlite3.Error as exc:
                log.error("command %s could not be stored: %s", _redact(data), exc)
                result = {"ok": False, "error": f"storage error: {exc}"}
            except Exception as exc:  # noqa: BLE001 - the caller gets an answer, whatever went wrong
                log.exception("command %s failed", _redact(data))
                result = {"ok": False, "error": f"{type(exc).__name__}: {_clean(exc, 200)}"}
            self._last_api_push = NEVER  # push the new state to WebSocket clients on the next tick
        self._wake.set()
        return result
