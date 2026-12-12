"""The configuration while the service runs.

Reloading config.yaml (after an edit by hand, or written through the API) in two
stages - everything that can fail first, then the swap - the switch between
parental and workplace mode, and the work settings of workplace mode.

A part of :class:`pcmole.core.Orchestrator` (a mix-in: every method here is one of its methods).
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
from dataclasses import fields, is_dataclass, replace
from datetime import datetime
from typing import Any, Optional

from .activity import ActivityClassifier
from .config import Config, ConfigError, WorkplaceConfig
from .entities import SlugRegistry
from .messages import Messages
from .store import Store
from .util import make_clock
from .workplace import in_work_hours, with_overrides

from .corebase import (
    CONFIG_POLL_SECONDS, NEVER, SETTING_MODE, SETTING_WORKPLACE, _restart_sections, agent_settings,
)

log = logging.getLogger("pcmole.core")   # one logger for the orchestrator, whatever file a part is in


class ReloadMixin:
    def _wire_my_data(self, cfg: Config, first: bool = False) -> None:
        """Start, stop or move the server of the page for the person at the PC to match ``cfg``:
        "My activity" in workplace mode (``workplace.my_data``), "My time" in parental mode
        (``time_limits.my_time``, when anybody is limited) - on 127.0.0.1 only."""
        if cfg.workplace_mode:
            want, wanted_port, kind = bool(cfg.workplace.my_data), cfg.workplace.my_data_port, "activity"
        else:
            tl = cfg.time_limits
            limited = any(not p.unlimited for p in tl.users) or tl.manage_unknown_users
            want, wanted_port, kind = bool(tl.my_time and cfg.agent.enabled and limited), tl.my_time_port, "time"
        server = self.my_data_server or self._down.get("my_data_server", (None,))[0]
        port = getattr(getattr(server, "cfg", None), "port", None)
        if server is not None and (not want or port != wanted_port or getattr(server, "me_kind", "activity") != kind):
            self.my_data_server = None
            self._down.pop("my_data_server", None)
            if getattr(server, "me_kind", "activity") != kind:
                self.my_data_links.forget()   # the other page now: a link to the one from before opens nothing
            try:
                server.stop()
            except Exception:  # noqa: BLE001
                log.debug("stopping the page's server failed", exc_info=True)
            server = None
        if not want:
            self.my_data_links.forget()   # links of a page that is gone open nothing
        elif server is None and self.my_data_factory is not None:
            self._start_part("my_data_server", self.my_data_factory(cfg), first=first)

    # -- workplace mode ------------------------------------------------------------------
    @property
    def wp(self) -> WorkplaceConfig:
        """``workplace:`` of config.yaml with what was set from Home Assistant on top
        (``set_workplace``): what counts as work and the work hours.  Worked out again only
        when either changes."""
        base = self.cfg.workplace
        stored = self.store.get_setting(Store.GLOBAL, SETTING_WORKPLACE)
        cached = self._wp_cache
        if cached is not None and cached[0] is base and cached[1] is stored:
            return cached[2]
        merged = base
        if isinstance(stored, dict) and stored:
            try:
                merged = with_overrides(base, stored)
            except ConfigError as exc:   # stored by a version that read it differently: config.yaml then
                log.warning("the work settings set from Home Assistant cannot be used (%s); config.yaml applies", exc)
        self._wp_cache = (base, stored, merged)
        return merged

    def workplace_overrides(self) -> dict[str, Any]:
        stored = self.store.get_setting(Store.GLOBAL, SETTING_WORKPLACE)
        return dict(stored) if isinstance(stored, dict) else {}

    def records(self, user: str, now: Optional[datetime] = None) -> bool:
        """Workplace mode: is the activity of ``user`` recorded (with ``now``: at this moment,
        i.e. also within the work hours)?  Parental mode: always True (what it records is
        decided by ``activity.track_unmanaged_users`` and the policies)."""
        if not self.cfg.workplace_mode:
            return True
        wp = self.wp
        key = user.lower()
        if key in wp.exclude_users or (wp.users and key not in wp.users):
            return False
        return now is None or in_work_hours(wp, now)

    def _check_mode(self) -> None:
        """Note the mode in force.  On the switch to workplace mode nothing limits anybody any
        more, so the accounts that were limited in parental mode get their logins back - also
        after a restart, when the blocks from before are not in memory - with the logon hours
        an administrator had given them before the first block."""
        self._mode_checked = True
        mode = self.cfg.mode
        previous = self.store.get_setting(Store.GLOBAL, SETTING_MODE)
        if previous == mode:
            return
        if mode == "workplace" and self.blocker is not None:
            self._attach_blocker_memory()
            for policy in self.cfg.parental_users:
                if policy.unlimited:
                    continue
                try:
                    blocked = self.blocker.is_blocked(policy.key)
                except Exception:  # noqa: BLE001
                    blocked = None
                if blocked is not True:   # not blocked, or nothing to read (logoff_only, no such account)
                    continue
                # (a failure is tried again with the other blocks, see _reassert_blocks)
                self._request_block(policy.key, False, pending=True,
                                    note=f"workplace mode: the login of {policy.key} is no longer blocked")
        self.store.set_setting(Store.GLOBAL, SETTING_MODE, mode)
        if previous is not None:
            log.warning("mode switched from %s to %s", previous, mode)
            self.store.log_event(None, "mode", f"{previous} -> {mode}")
            self._emit_pc_event("mode_changed", mode=mode, previous=previous)

    # ------------------------------------------------------------------
    # configuration hot reload
    # ------------------------------------------------------------------
    def _stat_config(self) -> Optional[float]:
        path = self.cfg.source_path
        if not path:
            return None
        try:
            return os.stat(path).st_mtime
        except OSError:
            return None

    def _check_config_reload(self, now_ts: float, mono: Optional[float] = None) -> None:
        mono = self._mono() if mono is None else mono
        if not self.cfg.source_path or mono - self._config_checked < CONFIG_POLL_SECONDS:
            return
        self._config_checked = mono
        mtime = self._stat_config()
        if mtime is None or mtime == self._config_mtime:
            return
        if 0 <= now_ts - mtime < 2.0:
            # still being written.  (A time stamp from the future - the file was saved while the
            # PC's clock was ahead, or copied from a PC whose clock is - is not "just now": it
            # used to keep the file from being read until the clock had caught up with it.)
            return
        log.info("config file changed on disk; reloading")
        self.reload_config()

    def reload_config(self, new_cfg: Optional[Config] = None) -> dict[str, Any]:
        """Apply a new configuration without restarting.  Returns {ok, restart_needed|error}."""
        from_file = new_cfg is None
        if new_cfg is None:
            if not self.cfg.source_path:
                return {"ok": False, "error": "no config file to reload"}
            try:
                new_cfg = Config.load(self.cfg.source_path)
            except Exception as exc:  # noqa: BLE001 - whatever the file contains, keep running on the old config
                log.error("config reload failed: %s", exc)
                return self._reload_failed(str(exc), from_file)
        try:
            prepared = self._prepare_config(new_cfg)
        except Exception as exc:  # noqa: BLE001
            log.exception("the new configuration cannot be applied; keeping the old one")
            return self._reload_failed(f"{type(exc).__name__}: {exc}", from_file)
        return self._apply_config(new_cfg, prepared)

    def _reload_failed(self, error: str, from_file: bool) -> dict[str, Any]:
        """A configuration that could not be loaded or applied: the one from before stays in
        force.  When it is config.yaml itself that stopped loading (an edit by hand), Home
        Assistant is told - ``config_problem``, the "Service problem" sensor and the
        ``config_invalid`` event - until a file that loads is there: a typing error must not
        leave the old settings in force without a sign.  (It is not tried again every ten
        seconds - only when the file changes once more.)"""
        self.store.log_event(None, "config_reload_failed", error[:300])
        self._config_mtime = self._stat_config()
        if from_file:
            problem = (f"{self.cfg.source_path} could not be loaded ({error}); "
                       "the configuration from before stays in force")
            if problem != self.config_problem:
                self.config_problem = problem
                self._config_problem_announced = False
                self._push_soon()
        return {"ok": False, "error": error}

    def _prepare_config(self, new_cfg: Config) -> tuple:
        """Everything of a reload that can fail, built before anything is swapped (and, for a
        configuration that comes through the API, before config.yaml is replaced): a
        configuration that cannot be applied leaves the old one fully in force."""
        restart = _restart_sections(self.cfg, new_cfg)
        classifier = ActivityClassifier(new_cfg.activity)
        clock = make_clock(new_cfg.time_limits.time_zone or self._pinned_zone or self._pin_zone()) \
            if self._own_clock else self.clock
        new_agent_settings = agent_settings(new_cfg)
        json.dumps(new_agent_settings)
        probe = replace(self.entities, cfg=new_cfg, slugs=SlugRegistry())
        probe.pc_entities({})
        for policy in new_cfg.time_limits.users:
            probe.user_entities(policy.key, policy, not policy.unlimited)
        if new_cfg.time_limits.manage_unknown_users:
            new_cfg.build_default_policy("somebody")
        return restart, classifier, clock, new_agent_settings

    def _apply_config(self, new_cfg: Config, prepared: tuple) -> dict[str, Any]:
        """Put a prepared configuration (``_prepare_config``) in force."""
        restart, classifier, clock, new_agent_settings = prepared
        old = self.cfg
        with self._lock:
            self._config_mtime = self._stat_config()
            self.cfg = new_cfg
            self.timekeeper.update_config(new_cfg.time_limits, new_cfg.build_default_policy)
            self.rules.week_start_index = new_cfg.time_limits.week_start_index
            self.clock = clock
            self.classifier = classifier
            self.pin.update_config(new_cfg.time_limits)
            self.messages = self.timekeeper.messages = self.rules.messages = Messages(new_cfg.language, new_cfg.messages)
            self._agent_status_sent.clear()   # the tray's line may read differently now
            self.power.delay = max(0, int(new_cfg.power.shutdown_delay_seconds))
            if self.sessions is not None and hasattr(self.sessions, "multiseat_mode"):
                self.sessions.multiseat_mode = new_cfg.multiseat.mode
            if self.entities is not None:
                self.entities.cfg = new_cfg
            if self.devices is not None:
                self.devices.update_config(new_cfg.telemetry)
            if self.telemetry is not None:
                self.telemetry.cfg = new_cfg.telemetry
            if self.winupdate is not None:
                self.winupdate.cfg = new_cfg.windows_update
            if self.updater is not None:
                self.updater.cfg = new_cfg.updates
            if self.fleet is not None:
                self.fleet.cfg = new_cfg.fleet
            self.timekeeper.external_usage = self.fleet.external_usage if self.fleet else None
            self._wire_shared_extras(new_cfg)
            self._summary_checked.clear()   # the week may start on another day now
            for policy in new_cfg.time_limits.users:
                self._ensure_user(policy.key)
            self._apply_api_config(new_cfg)
            self._wire_my_data(new_cfg)
            self._mode_checked = False   # the next tick looks at a switch of mode
            self._admin_check_due = NEVER   # other accounts may be monitored now
            self._attach_blocker_memory()
            if self.launcher is not None and agent_settings(old) != new_agent_settings:
                self.launcher.agent_settings = new_agent_settings
                if self.agent_server is not None:
                    for slot in self._agents.values():
                        slot.expected_exit = slot.handle is not None   # we ask them to go: not a sign of tampering
                    self.agent_server.broadcast({"type": "exit"})  # relaunched with the new settings
            self._restart_needed = sorted(set(self._restart_needed) | set(restart))
            self._policy_cache.clear()
            self._rules_policy_cache.clear()
            self._perform_resync()  # the integration gets the new state (and catalog hash) at once
            self.config_problem = None   # whatever was wrong at start: this configuration is in force now
        self._remember_good_config()
        log.info("configuration reloaded%s", f" (restart needed for: {', '.join(restart)})" if restart else "")
        self.store.log_event(None, "config_reloaded", ", ".join(restart))
        self._emit_pc_event("config_reloaded", restart_needed=restart or None)
        return {"ok": True, "restart_needed": restart}

    def _remember_good_config(self) -> None:
        """Keep a copy of the configuration file that was just applied: the service starts from
        it when config.yaml cannot be read at the next start (``hardening.load_config_or_last_good``).
        Only for the file in the data folder - that is where the service looks."""
        path = self.cfg.source_path
        if not path:
            return
        try:
            from .config import data_dir
            from .hardening import remember_good_config

            folder = data_dir()
            if os.path.normcase(os.path.dirname(os.path.abspath(path))) == os.path.normcase(os.path.abspath(folder)):
                remember_good_config(path, folder)
        except Exception:  # noqa: BLE001 - a convenience for the next start, never a reason to fail a reload
            log.debug("could not keep a copy of the working configuration", exc_info=True)

    # ApiConfig settings the running server cannot take over: it is bound to these
    _API_RESTART_FIELDS = ("enabled", "host", "port", "advertise", "tls_cert", "tls_key")

    def _apply_api_config(self, new_cfg: Config) -> None:
        """Hand the running API server the settings it can use at once - the tokens,
        ``allow_config_edit``, the push interval.  What it is bound to (address, port, TLS)
        stays as it is until a restart, and is listed as such."""
        server = self.api if self.api is not None else self._down.get("api", (None,))[0]
        current = getattr(server, "cfg", None)
        if server is None or not is_dataclass(current):
            return
        live = {f.name: getattr(new_cfg.api, f.name) for f in fields(new_cfg.api)
                if f.name not in self._API_RESTART_FIELDS and hasattr(current, f.name)}
        server.cfg = replace(current, **live)
        if hasattr(server, "private_reads"):
            server.private_reads = new_cfg.workplace_mode   # employees must not read each other's figures

    def api_config_text(self) -> str:
        from .api import read_config_text

        return read_config_text(self.cfg.source_path)

    def api_config_write(self, text: str) -> dict[str, Any]:
        path = self.cfg.source_path
        if not path:
            return {"ok": False, "error": "service was started without a config file"}
        try:
            new_cfg = Config.from_yaml(text)   # sees how a value was written (a PIN that YAML changed)
        except Exception as exc:  # noqa: BLE001 - anything the text makes the parser raise
            return {"ok": False, "error": f"invalid configuration: {exc}"}
        new_cfg.source_path = path
        try:
            # before the file is replaced: what is on disk and what is in force must not part ways
            prepared = self._prepare_config(new_cfg)
        except Exception as exc:  # noqa: BLE001
            log.exception("the new configuration cannot be applied; config.yaml was not changed")
            self.store.log_event(None, "config_reload_failed", str(exc)[:300])
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        tmp = None
        try:
            # a fresh, uniquely named file: never write through something that already exists there
            fd, tmp = tempfile.mkstemp(prefix="config-", suffix=".tmp", dir=os.path.dirname(path) or ".")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(text)
            os.replace(tmp, path)
        except OSError as exc:
            if tmp:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
            return {"ok": False, "error": f"could not write {path}: {exc}"}
        return self._apply_config(new_cfg, prepared)

    def api_reload(self) -> dict[str, Any]:
        return self.reload_config()
