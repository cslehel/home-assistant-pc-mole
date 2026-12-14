"""The orchestrator: main loop of the service.

Every tick it enumerates sessions, merges agent reports, works out who is
really present at each seat, lets the TimeKeeper account time and decide on
actions, executes them, attributes activity (gaming / browsing / sites),
applies per-app rules and focus mode, reminds about breaks, publishes state
to Home Assistant (and the local API), emits device-trigger events and keeps
the per-session agents alive.  All Windows specific backends are injected so
the loop can be exercised with fakes on any platform.
"""
from __future__ import annotations

import logging
import os
import queue
import sys
import threading
import time
from collections import deque
from dataclasses import replace
from datetime import date, datetime, timedelta
from typing import Any, Callable, Optional

from . import __version__
from .activity import ActivityClassifier
from .blockworker import BlockWorker, run_block_job
from .config import AppRule, BreakConfig, Config, UserPolicy, WorkplaceConfig
from .entities import TAMPER_REASONS, EntityFactory
from .fleet import FleetTracker
from .messages import Messages
from .models import Activity, AgentReport, SessionInfo
from .pin import ParentPin
from .power import PowerControl
from .presence import Presence, evaluate as evaluate_presence, user_state as presence_user_state
from .rules import RuleEngine
from .store import Store
from .timekeeper import Action, TimeKeeper, TimeStatus
from .util import local_iana_zone, make_clock, time_zone
from .watchdog import LoopWatchdog
from .wellbeing import BreakReminder
from .winsessions import SESSION_EVENT_NAMES, WTS_SESSION_LOGOFF
from .workplace import MyDataLinks, work_kind
from .agentlink import AgentLinkMixin
from .closing import ClosingMixin
from .commands import CommandsMixin
from .mytime import MyTimeMixin
from .payloads import PayloadsMixin
from .reloading import ReloadMixin
# everything the parts share is passed on under this module's name as well (it used to live here)
from .corebase import (  # noqa: F401
    ADMIN_CHECK_SECONDS,
    AGENT_EXIT_LIMIT,
    AGENT_EXIT_WINDOW,
    AGENT_MESSAGE_BURST,
    AGENT_MESSAGE_WINDOW,
    CLOCK_CHECK_MAX_GAP,
    CLOCK_JUMP_SECONDS,
    CLOSE_ESCALATE_SECONDS,
    CLOSE_REPEAT_SECONDS,
    COMPONENT_RETRY_SECONDS,
    CONFIG_POLL_SECONDS,
    DAYS,
    DEGRADED_AFTER_FAILURES,
    LOCK_CONFIRM_SECONDS,
    LOCK_RETRY_SECONDS,
    MAX_BLOCKED_ITEMS,
    MAX_CUSTOM_RULES,
    MAX_FOCUS_MINUTES,
    MAX_NAMES_PER_DAY,
    MAX_PUBLISHED_TITLE,
    MAX_PUBLISHED_URL,
    MAX_QUEUED_COMMANDS,
    MAX_RECENT_CLOSES,
    MAX_STORED_NAME,
    MIN_TICK_PAUSE,
    NEVER,
    NOTIFY_ACK_SECONDS,
    OTHER_NAME,
    PARENTAL_ACTIONS,
    PARENTAL_PC_ENTITIES,
    PRESENCE_KINDS,
    PRESENCE_ORDER,
    RULE_FIELDS,
    SETTING_BLOCKED_ITEMS,
    SETTING_CUSTOM_RULES,
    SETTING_MODE,
    SETTING_PINNED_ZONE,
    SETTING_SAVED_HOURS,
    SETTING_TAMPER,
    SETTING_TIME_REQUEST,
    SETTING_TIME_REQUEST_COUNT,
    SETTING_TIME_REQUEST_LAST,
    SETTING_USERSIM_RELAY,
    SETTING_UTC_OFFSET,
    SETTING_WEEKLY_SUMMARY,
    SETTING_WORKPLACE,
    TAMPER_REPEAT_SECONDS,
    UNKNOWN_SITE_CONFIRM_SECONDS,
    WORKPLACE_ENTITY_COMMANDS,
    WORKPLACE_USER_COMMANDS,
    _AgentSlot,
    _BLOCK_APP_RE,
    _CONTROL_RE,
    _NOTIFY_LEVELS,
    _UserView,
    _clean,
    _front,
    _hhmm,
    _int_or_none,
    _is_app_item,
    _iso,
    _public_url,
    _redact,
    _restart_sections,
    _workplace_refusal,
    agent_settings,
    normalize_block_item,
    notify_level,
    system_time_zone,
)

log = logging.getLogger(__name__)


class Orchestrator(CommandsMixin, PayloadsMixin, AgentLinkMixin, ClosingMixin, ReloadMixin, MyTimeMixin):
    def __init__(self, cfg: Config, *, store: Optional[Store] = None, sessions=None, blocker=None, launcher=None,
                 power: Optional[PowerControl] = None, telemetry=None, hwsensors=None,
                 agent_server=None, clock: Optional[Callable[[], datetime]] = None, winupdate=None, devices=None,
                 api=None, updater=None):
        self.cfg = cfg
        self.store = store or Store(cfg.storage.path)
        self.timekeeper = TimeKeeper(cfg.time_limits, self.store, cfg.build_default_policy)
        self.classifier = ActivityClassifier(cfg.activity)
        self.rules = RuleEngine(self.store, cfg.time_limits.week_start_index)
        self.breaks = BreakReminder()
        # the texts the person at the PC sees: language: and messages: of config.yaml
        self.messages = self.timekeeper.messages = self.rules.messages = Messages(cfg.language, cfg.messages)
        self.pin = ParentPin(cfg.time_limits, on_event=self._on_pin_event, store=self.store)
        self.sessions = sessions
        self.blocker = blocker
        self.launcher = launcher
        self.power = power or PowerControl(cfg.power.shutdown_delay_seconds)
        self.telemetry = telemetry
        self.hwsensors = hwsensors
        self.agent_server = agent_server
        self.winupdate = winupdate
        self.updater = updater
        self.devices = devices
        self.api = api
        # an injected clock (tests) is kept as it is; ours follows time_limits.time_zone - or,
        # without one, the zone the service first ran in (see _pin_zone)
        self._own_clock = clock is None
        self._pinned_zone: Optional[str] = None
        self.clock = clock or make_clock(cfg.time_limits.time_zone or self._pin_zone())
        # the time keeper's "now" for grants is ours (a lambda: reload_config may swap self.clock)
        self.timekeeper.clock = lambda: self.clock()
        self.store.today = lambda: self.clock().date()   # ... and so is the store's "today"
        self.entities = EntityFactory(cfg)   # the entity catalog of the local API
        self.fleet = FleetTracker(cfg.fleet, cfg.device.id, own_name=cfg.device.name) \
            if cfg.fleet.enabled and cfg.api.enabled else None
        self.mdns = None  # optional mDNS advertiser for the local API (set by build_orchestrator)
        if self.fleet is not None:
            self.timekeeper.external_usage = self.fleet.external_usage
        self._wire_shared_extras(cfg)
        # runtime state -----------------------------------------------------
        self._reports: dict[int, AgentReport] = {}
        self._presence: dict[int, Presence] = {}
        self._agents: dict[int, _AgentSlot] = {}
        self._users: dict[str, _UserView] = {}
        self._block_applied: dict[str, bool] = {}
        self._block_asserted_at: float = NEVER
        self._pending_unblocks: set[str] = set()   # users no longer managed whose unblock failed: tried again
        self._unblock_tries: dict[str, int] = {}
        # account changes run on a worker while the loop runs (see run); without one, in place
        self._block_worker: Optional[BlockWorker] = None
        self._agentless: dict[int, float] = {}     # seat -> monotonic time since which no agent reports on it
        self._agentless_checked = NEVER            # ... as of this look
        self._code_failures: dict[str, list[float]] = {}   # user -> monotonic times of wrong codes for more time
        self._agent_missing_told: dict[int, float] = {}   # seat -> when it was last locked for want of an agent
        self._tick_started: Optional[float] = None   # monotonic, while a tick runs: what the loop's watchdog looks at
        self._loop_watchdog: Optional[LoopWatchdog] = None
        self._store_retry = NEVER                  # when a database that could not be opened was last tried
        self._commands: "queue.Queue[tuple[str, Any]]" = queue.Queue(maxsize=MAX_QUEUED_COMMANDS)
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._lock = threading.RLock()
        # Two clocks: the wall clock for what is shown and stored, the monotonic one for every
        # "has it been N seconds" question, so setting the PC's clock neither stalls nor rushes
        # anything.  Both are attributes so the tests can drive them.
        self._wall: Callable[[], float] = time.time
        self._mono: Callable[[], float] = time.monotonic
        # session id -> (window, monotonic time) since which its site has been unknown (see _unknown_site_pending)
        self._unknown_sites: dict[int, tuple[tuple, float, float]] = {}   # (window, since, last seen)
        self._zone_probe: Callable[[], tuple[Optional[float], str]] = system_time_zone
        self._last_pc_snapshot: Optional[dict[str, Any]] = None
        self._last_pc_snapshot_at = NEVER
        self._last_flush = time.monotonic()
        self._last_purge: Optional[date] = None
        self._last_sessions: list[SessionInfo] = []
        self._started_at = time.time()
        self._last_tick_finished: Optional[float] = None   # monotonic; None until the first tick is through
        self._stats = {"ticks": 0, "actions": 0, "events": 0, "tick_failures": 0, "dropped_messages": 0}
        self._failing_steps: dict[str, str] = {}       # step -> error, for the steps that failed in the last tick
        self._step_logged: dict[str, float] = {}       # step -> monotonic time its traceback was last logged
        self._failed_ticks_in_a_row = 0
        self._last_good_tick: Optional[float] = None   # wall time of the last tick in which every step worked
        self._degraded = False
        self._down: dict[str, tuple[Any, float, str]] = {}   # part that could not start -> (object, next try, error)
        self._tick_now: Optional[datetime] = None      # set while a tick runs: TimeStatus is worked out once per user
        self._tick_status: dict[str, TimeStatus] = {}
        self._tick_payloads: dict[str, dict[str, Any]] = {}
        self._last_clocks: Optional[tuple[float, float]] = None   # (wall, monotonic) of the previous tick
        self._last_zone: Optional[tuple[float, str, float]] = None   # (UTC offset, zone name, wall time seen)
        self._zone_checked = NEVER
        self._pc_tamper: list[tuple[str, str]] = []     # (reason, detail) waiting for a managed user to pin it on
        self._pending_notes: dict[str, dict[str, Any]] = {}   # notifications an agent has not acknowledged yet
        self._summary_checked: dict[str, date] = {}    # user -> the week whose summary is known to exist
        self.config_problem: Optional[str] = None      # set by the service when it had to start from the last good config
        self._config_problem_announced = False
        self._agents_checked = NEVER
        self._recent_events: deque = deque(maxlen=500)   # what was announced lately, for clients that reconnect
        self._agent_status_sent: dict[int, str] = {}   # session -> tray text its agent last got
        self._agent_messages: dict[int, list[float]] = {}     # session -> arrival times of non-report messages
        self._agent_messages_lock = threading.Lock()          # ... written by the IPC thread too
        self._clock_jumped = False                            # the clock check flagged a jump in this tick
        self._names_seen: dict[tuple[str, str, str], set[str]] = {}   # (user, day, apps|sites) -> names recorded
        self._config_mtime: Optional[float] = self._stat_config()
        self._config_checked = NEVER
        self._restart_needed: list[str] = []
        self._pending_screenshots: dict[str, dict[str, Any]] = {}
        self._report_cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._policy_cache: dict[str, tuple[Any, tuple[str, ...], UserPolicy]] = {}
        self._custom_rules_cache: dict[str, dict[str, AppRule]] = {}
        self._rules_policy_cache: dict[str, tuple[UserPolicy, dict[str, AppRule], UserPolicy]] = {}
        self._presence_cache: dict[str, tuple[float, date, dict[str, float]]] = {}
        self._lock_requested: dict[int, float] = {}   # session -> monotonic time its agent was asked to lock
        self._lock_enforced: dict[int, bool] = {}     # ... and whether that lock enforces a limit
        self._lock_failed_at: dict[int, float] = {}   # seat -> when it last could not be locked
        self._pin_notice: Optional[dict[str, Any]] = None
        self._last_api_push = NEVER
        self._started_event_sent = False
        # workplace mode: the "My activity" server (loopback only) and the links it accepts;
        # build_orchestrator sets the factory, which makes the server for a configuration
        self.my_data_server = None
        self.my_data_factory: Optional[Callable[[Config], Any]] = None
        self.my_data_links = MyDataLinks(clock=lambda: self._mono())
        self._mode_checked = False   # the first tick looks at a switch of mode (see _check_mode)
        # monitored accounts in the Administrators group: they can stop PC Mole (see _check_admins)
        self.admin_probe: Callable[[list[str]], list[str]] = lambda names: []   # build_orchestrator: Windows' group
        self._admin_accounts: list[str] = []
        self._admin_monitored: set[str] = set()       # the accounts the last check looked at
        self._admin_checked: Optional[float] = None   # wall time of the last check
        self._admin_check_due = NEVER                 # monotonic time of the last check
        self._wp_cache: Optional[tuple[Any, Any, WorkplaceConfig]] = None   # (config's section, stored, merged)
        for policy in cfg.time_limits.users:
            self._ensure_user(policy.key)
        self._attach_blocker_memory()

    def _pin_zone(self) -> Optional[str]:
        """The time zone the service keeps to when ``time_limits.time_zone`` is not set.

        Without it "now" would be the PC's local time, and a child who changes the time
        zone (a standard user may) and restarts moves the day boundary, bedtime and the
        allowed hours.  So the IANA zone the service first ran in is remembered in the
        database and used from then on, whatever Windows is set to later; a deliberate
        change (moving, travelling) is made by setting ``time_limits.time_zone``.  When
        the zone cannot be told at all, local time it is, as before."""
        stored = self.store.get_setting(Store.GLOBAL, SETTING_PINNED_ZONE)
        if isinstance(stored, str) and stored:
            try:
                time_zone(stored)
                self._pinned_zone = stored
                log.info("time zone: %s (pinned when the service first ran; set time_limits.time_zone "
                         "to change it)", stored)
                return stored
            except ValueError:
                log.warning("the pinned time zone %r is not known; pinning the current one", _clean(stored, 60))
        zone = local_iana_zone()
        if zone is None:
            log.warning("the PC's time zone cannot be told; using local time (set time_limits.time_zone "
                        "so that changing the PC's time zone cannot move bedtime or the day boundary)")
            return None
        try:
            self.store.set_setting(Store.GLOBAL, SETTING_PINNED_ZONE, zone)
        except Exception:  # noqa: BLE001 - used for this run all the same, pinned again on the next
            log.warning("could not store the pinned time zone", exc_info=True)
        log.info("time zone pinned to %s (the PC's zone now); set time_limits.time_zone to change it", zone)
        self._pinned_zone = zone
        return zone

    def _wire_shared_extras(self, cfg: Config) -> None:
        """With a shared budget, bonus minutes and bedtime extensions granted on the other PCs
        count here too (``FleetTracker.external_extras``)."""
        shared = self.fleet is not None and cfg.time_limits.shared_budget
        self.timekeeper.external_extras = self.fleet.external_extras if shared else None

    @property
    def slugs(self):
        """The one allocator of user ids, shared with the entity factory (see ``SlugRegistry``)."""
        return self.entities.slugs

    def _attach_blocker_memory(self) -> None:
        """Let the login blocker keep, across restarts, the logon hours an account had before a block."""
        blocker = self.blocker
        if blocker is None or not hasattr(blocker, "on_remember"):
            return
        remembered = {}
        # (in workplace mode also the users of time_limits, whose blocks are lifted: see _check_mode)
        users = set(self.timekeeper.managed_users()) | {p.key for p in self.cfg.parental_users if not p.unlimited}
        for user in sorted(users):
            value = self.store.get_setting(user, SETTING_SAVED_HOURS)
            try:
                if value:
                    remembered[user] = bytes.fromhex(str(value))
            except ValueError:
                pass
        blocker.remembered = remembered

        def remember(user: str, hours: Optional[bytes]) -> None:
            if hours is None:
                self.store.delete_setting(user, SETTING_SAVED_HOURS)
            else:
                self.store.set_setting(user, SETTING_SAVED_HOURS, bytes(hours).hex())

        blocker.on_remember = remember

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------
    def run(self) -> None:
        log.info("pcmole %s starting (device %s)", __version__, self.cfg.device.id)
        self._start_components()
        if self.blocker is not None:
            # account changes can take many seconds (net.exe, a slow domain controller): not on this thread
            self._block_worker = BlockWorker(self.blocker, self._block_job_finished)
            self._block_worker.start()
        self._loop_watchdog = LoopWatchdog(lambda: self._tick_started, self.cfg.time_limits.watchdog_seconds,
                                           on_stall=self._loop_stalled)
        self._loop_watchdog.start()
        try:
            while not self._stop.is_set():
                started = time.monotonic()
                self._tick_started = started
                try:
                    self.tick()
                except Exception:  # noqa: BLE001
                    log.exception("tick failed")
                finally:
                    self._tick_started = None
                finished = time.monotonic()
                elapsed = finished - started
                if elapsed > 2.0:
                    log.debug("slow tick: %.2fs", elapsed)
                self._last_tick_finished = finished   # what the loop's watchdog looks at
                self._pause(elapsed, finished)
        finally:
            self._loop_watchdog.stop()
            self._shutdown_components()

    def _loop_stalled(self, stalled: float) -> None:
        """The loop's watchdog found a tick that does not finish: what was counted goes to disk
        if the store can still be reached, then the process ends and Windows starts the service
        again (``hardening.set_recovery``)."""
        flusher = threading.Thread(target=self._flush_quietly, name="last-flush", daemon=True)
        flusher.start()
        flusher.join(5.0)
        LoopWatchdog._end_process(stalled)

    def _flush_quietly(self) -> None:
        try:
            self.store.flush()
        except Exception:  # noqa: BLE001
            log.debug("flush before ending the process failed", exc_info=True)

    def _block_job_finished(self, job: dict[str, Any]) -> None:
        """The worker's result goes back to the main loop (worker thread)."""
        if self._queue(("_block_done", (job,))):
            self._wake.set()

    def _pause(self, elapsed: float, finished: float) -> None:
        """Wait for the next tick: until it is due or something wakes the loop - but never less
        than MIN_TICK_PAUSE after the last one.  A wake that arrived during the tick (every API
        command sends one) used to start the next tick at once, so a stream of commands kept a
        core busy."""
        self._wake.wait(max(0.5, self.cfg.time_limits.tick_seconds - elapsed))
        self._wake.clear()
        short = MIN_TICK_PAUSE - (time.monotonic() - finished)
        if short > 0:
            self._stop.wait(short)

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def wake(self) -> None:
        self._wake.set()

    def _start_components(self) -> None:
        # The agent port first, before anything slow (the purge, hardware sensors loading
        # LibreHardwareMonitor, Windows Update, the API, mDNS): until it is bound another
        # local process could take the port and wait for our agents to talk to it.
        self._start_part("agent_server", self.agent_server, first=True)
        try:
            self.store.purge(self.cfg.storage.retention_days, self.clock().date())
        except Exception:  # noqa: BLE001
            log.exception("store purge failed")
        for name, comp in (("hardware sensors", self.hwsensors), ("windows update", self.winupdate),
                           ("self update", self.updater)):
            if comp is not None:
                try:
                    comp.start()
                except Exception:  # noqa: BLE001
                    log.exception("%s failed to start", name)
        self._start_part("api", self.api, first=True)
        if self.api is not None and self.mdns is not None:
            try:
                self.mdns.start()
            except Exception:  # noqa: BLE001
                log.warning("mDNS advertising failed to start", exc_info=True)
        self._wire_my_data(self.cfg, first=True)

    _PART_NAMES = {"agent_server": "agent IPC server", "api": "local API",
                   "my_data_server": "the page for the user (\"My time\" / \"My activity\")"}

    def _start_part(self, name: str, part: Any, first: bool = False) -> bool:
        """Start the agent server or the API.  One that cannot start (its port is taken,
        say) is set aside - the rest of the service runs without it - and tried again every
        minute; until it runs the service reports itself as degraded."""
        if part is None:
            return False
        try:
            part.start()
        except Exception as exc:  # noqa: BLE001
            if first or name not in self._down:
                log.error("%s failed to start (%s); running without it and trying again every %d s",
                          self._PART_NAMES[name], exc, int(COMPONENT_RETRY_SECONDS), exc_info=first)
            self._down[name] = (part, self._mono() + COMPONENT_RETRY_SECONDS, _clean(exc, 200))
            setattr(self, name, None)
            return False
        if name in self._down:
            log.warning("%s started after all", self._PART_NAMES[name])
            del self._down[name]
        setattr(self, name, part)
        if name == "api" and not first and self.mdns is not None:
            try:
                self.mdns.start()
            except Exception:  # noqa: BLE001
                log.warning("mDNS advertising failed to start", exc_info=True)
        return True

    def _retry_parts(self, mono: float) -> None:
        for name, (part, due, _error) in list(self._down.items()):
            if mono >= due:
                self._start_part(name, part)
        if self.store.unavailable is not None and mono - self._store_retry >= COMPONENT_RETRY_SECONDS:
            self._store_retry = mono
            if self.store.reopen():
                self._database_back()

    def _database_back(self) -> None:
        """The database file could be opened after a start without it: everything that was
        worked out from what the (empty) memory database held is worked out again."""
        log.warning("the database is in use again; what was counted meanwhile was added to it")
        self.store.log_event(None, "database", "opened after a start without it")
        self.timekeeper.reload_stored()
        for cache in (self._custom_rules_cache, self._policy_cache, self._rules_policy_cache, self._names_seen,
                      self._report_cache, self._presence_cache, self._summary_checked):
            cache.clear()
        self._wp_cache = None
        for user, view in self._users.items():
            stored = self.store.get_setting(user, SETTING_TAMPER)
            if isinstance(stored, dict) and stored.get("reason") in TAMPER_REASONS:
                view.tamper = {"reason": stored["reason"], "ts": stored.get("ts"), "detail": str(stored.get("detail") or "")}
        self._attach_blocker_memory()
        self._mode_checked = False
        self._perform_resync()

    def _shutdown_components(self) -> None:
        log.info("shutting down")
        try:
            self.store.flush()
        except Exception:  # noqa: BLE001
            log.exception("final flush failed")
        if self.agent_server is not None:
            try:
                self.agent_server.broadcast({"type": "exit"})
                time.sleep(0.2)
                self.agent_server.stop()
            except Exception:  # noqa: BLE001
                log.exception("stopping the agent server failed")
        if self.launcher is not None:
            for slot in self._agents.values():
                if slot.handle is not None:
                    self.launcher.release(slot.handle)
        worker, self._block_worker = self._block_worker, None
        if worker is not None and not worker.stop():
            log.warning("an account change did not finish while shutting down")
        if self.cfg.time_limits.unblock_on_stop and self.blocker is not None:
            for user in self.timekeeper.managed_users():
                try:
                    self.blocker.unblock(user)
                except Exception:  # noqa: BLE001
                    log.exception("unblock on stop failed for %s", user)
        for comp in (self.hwsensors, self.winupdate, self.updater, self.mdns, self.api, self.my_data_server,
                     self.telemetry, self.devices):
            if comp is not None and not hasattr(comp, "stop"):
                continue
            if comp is not None:
                try:
                    comp.stop()
                except Exception:  # noqa: BLE001
                    log.debug("component stop failed", exc_info=True)
        self.store.close()

    # ------------------------------------------------------------------
    # external events (other threads)
    # ------------------------------------------------------------------
    def on_session_change(self, event_type: int, session_id: int) -> None:
        name = SESSION_EVENT_NAMES.get(event_type, str(event_type))
        log.info("session event: %s (session %s)", name, session_id)
        if event_type == WTS_SESSION_LOGOFF:
            self._reports.pop(session_id, None)
        self._wake.set()

    def _queue(self, item: tuple[str, Any]) -> bool:
        """Hand something to the main loop; dropped (and counted) when the loop is that far behind."""
        try:
            self._commands.put_nowait(item)
            return True
        except queue.Full:
            self._stats["dropped_messages"] += 1
            return False

    def _perform_resync(self) -> None:
        """Send Home Assistant everything again: a fresh PC payload on the next API push."""
        self._last_pc_snapshot = None
        self._last_api_push = NEVER

    def _on_pin_event(self, kind: str) -> None:
        self._emit_pc_event(kind)

    # ------------------------------------------------------------------
    # the tick
    # ------------------------------------------------------------------
    def tick(self) -> None:
        with self._lock:
            self._tick()

    def _step(self, name: str, fn: Callable[..., Any], *args: Any, default: Any = None) -> Any:
        """Run one step of the tick.  A step that raises is noted and logged, and the tick goes
        on: counting time and enforcing limits must not depend on, say, publishing working."""
        try:
            return fn(*args)
        except Exception as exc:  # noqa: BLE001
            self._failing_steps[name] = f"{type(exc).__name__}: {_clean(exc, 200)}"
            mono = self._mono()
            if mono - self._step_logged.get(name, NEVER) >= 60.0:   # not a traceback every five seconds
                self._step_logged[name] = mono
                log.exception("tick step %s failed", name)
            return default

    def _tick(self) -> None:
        now = self.clock()
        now_ts = self._wall()
        mono = self._mono()
        self._stats["ticks"] += 1
        self._failing_steps = {}
        try:
            self._run_steps(now, now_ts, mono)
        finally:
            self._tick_now = None
            self._tick_status = {}
            self._tick_payloads = {}
            # whatever happened above, what was counted goes to disk
            if time.monotonic() - self._last_flush >= self.cfg.storage.flush_seconds:
                self._last_flush = time.monotonic()
                self._step("flush", self.store.flush)
            if self._last_purge != now.date():
                self._last_purge = now.date()
                # A date reached by setting the clock (a jump flagged by the clock check in this
                # tick) is no reason to delete anything: set a year ahead, the purge would take
                # every real day with it.  That date counts as done; the next one reached by
                # time passing purges as usual.
                if not self._clock_jumped:
                    self._step("purge", self.store.purge, self.cfg.storage.retention_days, now.date())
                    # ... and a copy of the database for the day it is found corrupt
                    self._step("backup", self.store.backup, self.cfg.storage.backups)
                else:
                    log.warning("the clock was set: no purge of old data for %s", now.date().isoformat())
            self._clock_jumped = False
            self._finish_tick(now_ts)

    def _run_steps(self, now: datetime, now_ts: float, mono: float) -> None:
        step = self._step
        step("start parts", self._retry_parts, mono)
        step("clock check", self._watch_clocks, now, now_ts, mono)
        step("config reload", self._check_config_reload, now_ts, mono)
        step("commands", self._drain_commands)
        sessions = step("sessions", self._collect_sessions, mono)
        if sessions is None:   # could not even merge: go on with what was known a moment ago
            sessions = list(self._last_sessions)
        self._last_sessions = sessions
        step("agents", self._manage_agents, sessions, mono)
        by_user: dict[str, list[SessionInfo]] = {}
        for s in sessions:
            by_user.setdefault(s.user, []).append(s)
        for user in by_user:
            self._ensure_user(user)
        if not self._mode_checked:
            step("mode", self._check_mode)
        step("tamper", self._apply_pc_tamper, by_user)
        step("administrators", self._check_admins, mono)
        counted = by_user
        if self.cfg.workplace_mode:
            # nobody is limited; the time used is only counted for whom - and when - activity is recorded
            counted = {u: ss for u, ss in by_user.items() if self.records(u, now)}
        actions = step("time limits", self.timekeeper.tick, now, counted, default=[])
        for action in actions:
            self._stats["actions"] += 1
            step(f"action {action.kind}", self._execute, action, by_user)
        self._tick_now = now   # from here on a user's TimeStatus and payload are worked out once
        step("activity", self._track_activity, now, by_user)
        step("rules", self._enforce_rules, now, by_user)
        step("agent required", self._require_agents, now, by_user, mono)
        step("breaks", self._wellbeing, now, by_user)
        step("transitions", self._transitions, now, by_user)
        step("login blocks", self._reassert_blocks, now, mono)
        step("tray status", self._push_agent_status, now, by_user)
        step("notifications", self._check_notes, mono)
        if not self._started_event_sent and self.api is not None:
            self._started_event_sent = True
            step("started event", self._emit_pc_event, "started")
        if self.config_problem and not self._config_problem_announced and self.api is not None:
            self._config_problem_announced = True
            step("config event", lambda: self._emit_pc_event("config_invalid", reason=_clean(self.config_problem, 300)))
        step("api push", self._api_push, now, by_user, mono)

    def _finish_tick(self, now_ts: float) -> None:
        """Keep the health figures: failures in a row make the service "degraded", which Home
        Assistant shows (and can alert on) instead of it going unnoticed in a log file."""
        if self._failing_steps:
            self._stats["tick_failures"] += 1
            self._failed_ticks_in_a_row += 1
        else:
            self._failed_ticks_in_a_row = 0
            self._last_good_tick = now_ts
        degraded = self._failed_ticks_in_a_row >= DEGRADED_AFTER_FAILURES or bool(self._down) \
            or bool(self.config_problem) or self.store.unavailable is not None
        if degraded != self._degraded:
            self._degraded = degraded
            self._perform_resync()   # Home Assistant gets it now, not with the next telemetry round
            if degraded:
                reason = ", ".join(sorted(self._failing_steps) + sorted(self._PART_NAMES[n] for n in self._down)
                                   + (["the database cannot be opened"] if self.store.unavailable is not None else [])
                                   + (["config.yaml cannot be loaded"] if self.config_problem else []))
                log.error("service degraded: %s", reason)
                self.store.log_event(None, "degraded", reason[:300])
                self._step("degraded event", lambda: self._emit_pc_event("degraded", reason=reason[:300]))
            else:
                log.warning("service is working normally again")
                self.store.log_event(None, "recovered", "")

    def _monitored_accounts(self) -> list[str]:
        """The accounts PC Mole is there for: the limited ones (parental mode), the recorded ones
        (workplace mode).  Parents and excluded accounts are administrators by right."""
        if self.cfg.workplace_mode:
            return sorted(u for u in self._users if self.records(u))
        return sorted(self.timekeeper.managed_users())

    def _check_admins(self, mono: float) -> None:
        """Every ADMIN_CHECK_SECONDS: which monitored accounts are administrators of this PC.  One
        "Yes" in a UAC prompt lets such an account stop the service or change its configuration,
        whatever PC Mole does - Home Assistant shows it (``admin_account``), the log says it."""
        if mono - self._admin_check_due < ADMIN_CHECK_SECONDS:
            return
        self._admin_check_due = mono
        names = self._monitored_accounts()
        found = sorted({str(n).lower() for n in self.admin_probe(names)}) if names else []
        self._admin_monitored = {n.lower() for n in names}
        self._admin_checked = self.clock().timestamp()
        if found == self._admin_accounts:
            return
        for user in found:
            if user not in self._admin_accounts:
                log.warning("%s is an administrator of this PC: one \"Yes\" in a UAC prompt lets it stop PC Mole - "
                            "make it a standard account", user)
                self.store.log_event(user, "admin_account", "an administrator of this PC: it can stop PC Mole")
        self._admin_accounts = found
        self._last_api_push = NEVER   # Home Assistant gets it now

    def _status(self, user: str, now: datetime) -> TimeStatus:
        """The user's TimeStatus; inside a tick it is worked out once and shared by every step."""
        if self._tick_now is not now:
            return self.timekeeper.status(user, now)
        st = self._tick_status.get(user)
        if st is None:
            st = self._tick_status[user] = self.timekeeper.status(user, now)
        return st

    # -- tampering ------------------------------------------------------------
    def _flag_tamper(self, user: str, reason: str, detail: str = "") -> None:
        """Note a sign that ``user`` worked around PC Mole.  It stays on the user (and in the
        database) until a parent clears it; the event is not repeated for every forged report."""
        if not self.timekeeper.is_managed(user):
            return
        view = self._ensure_user(user)
        mono = self._mono()
        changed = view.tamper is None or view.tamper.get("reason") != reason
        announce = mono - view.tamper_announced.get(reason, NEVER) >= TAMPER_REPEAT_SECONDS
        if not (changed or announce):
            return
        detail = _clean(detail, 200)
        view.tamper = {"reason": reason, "ts": self._wall(), "detail": detail}
        try:
            self.store.set_setting(user, SETTING_TAMPER, view.tamper)
        except Exception:  # noqa: BLE001 - it is still shown and announced
            log.debug("could not store the tamper flag of %s", user, exc_info=True)
        if announce:
            view.tamper_announced[reason] = mono
            log.warning("possible tampering by %s: %s %s", user, reason, detail)
            self.store.log_event(user, "tamper", f"{reason}: {detail}" if detail else reason)
            self._emit_user_event(user, "tamper", reason=reason, detail=detail or None)

    def _watch_clocks(self, now: datetime, now_ts: float, mono: float) -> None:
        """Notice the PC's clock being set and its time zone being changed.

        The clock: wall time and monotonic time must advance together between two ticks
        that were close to each other (a long hole is sleep, not somebody setting the clock).
        The zone: asked from Windows and remembered across restarts, because a changed zone
        only moves the day boundary of a service that has no ``time_limits.time_zone`` after
        it restarts.  A change of offset at a daylight-saving switch is no tampering."""
        last, self._last_clocks = self._last_clocks, (now_ts, mono)
        if last is not None:
            mono_gap, wall_gap = mono - last[1], now_ts - last[0]
            if 0 <= mono_gap < CLOCK_CHECK_MAX_GAP and abs(wall_gap - mono_gap) > CLOCK_JUMP_SECONDS:
                self._clock_jumped = True   # (no purge on this tick, see _tick)
                self._pc_tamper.append(("clock_changed", f"clock moved by {wall_gap - mono_gap:+.0f} s"))
        if mono - self._zone_checked < 30.0:
            return
        self._zone_checked = mono
        offset, zone = self._zone_probe()
        if offset is None:
            return
        previous = self._last_zone
        if previous is None:
            stored = self.store.get_setting(Store.GLOBAL, SETTING_UTC_OFFSET)
            if isinstance(stored, dict) and isinstance(stored.get("offset"), (int, float)):
                previous = (float(stored["offset"]), str(stored.get("zone") or ""), float(stored.get("ts") or now_ts))
        self._last_zone = (offset, zone, now_ts)
        if previous is not None and previous[0] == offset and previous[1] == zone:
            return
        self.store.set_setting(Store.GLOBAL, SETTING_UTC_OFFSET, {"offset": offset, "zone": zone, "ts": now_ts})
        if previous is None or previous[0] == offset:
            return
        if previous[1] == zone or self._configured_zone_shift(previous[2], now_ts) == offset - previous[0]:
            return   # the same zone switched to or from daylight-saving time
        self._pc_tamper.append(("time_zone_changed", f"UTC{previous[0] / 3600:+g} ({previous[1]}) -> UTC{offset / 3600:+g} ({zone})"))

    def _configured_zone_shift(self, then_ts: float, now_ts: float) -> Optional[float]:
        """By how many seconds the UTC offset of ``time_limits.time_zone`` (or the pinned zone)
        moved between two moments."""
        name = self.cfg.time_limits.time_zone or self._pinned_zone
        if not name:
            return None
        try:
            from .util import time_zone

            tz = time_zone(name)
            return (datetime.fromtimestamp(now_ts, tz).utcoffset() - datetime.fromtimestamp(then_ts, tz).utcoffset()).total_seconds()
        except Exception:  # noqa: BLE001
            return None

    def _apply_pc_tamper(self, by_user: dict[str, list[SessionInfo]]) -> None:
        """Signs that concern the whole PC go to every managed user who is logged in.  A changed
        time zone is kept until somebody is (it is usually changed right before a restart); a
        clock that was set while nobody was logged in is the time service, not a child."""
        if not self._pc_tamper:
            return
        users = [u for u in by_user if self.timekeeper.is_managed(u)]
        if not users:
            self._pc_tamper = [p for p in self._pc_tamper if p[0] == "time_zone_changed"][-2:]
            return
        pending, self._pc_tamper = self._pc_tamper, []
        for reason, detail in pending:
            for user in users:
                self._flag_tamper(user, reason, detail)

    # -- sessions -------------------------------------------------------------
    def _collect_sessions(self, mono: float) -> list[SessionInfo]:
        if self.sessions is None:
            return []
        try:
            sessions = self.sessions.list_sessions()
        except Exception as exc:  # noqa: BLE001
            # Windows could not say.  "Nobody is logged in" would be the wrong guess (agents
            # dropped, logged-off events, time not counted): keep the sessions known so far.
            self._failing_steps["sessions"] = f"{type(exc).__name__}: {_clean(exc, 200)}"
            if mono - self._step_logged.get("sessions", NEVER) >= 60.0:
                self._step_logged["sessions"] = mono
                log.error("session enumeration failed (%s); keeping the last known sessions", exc)
            sessions = [replace(s, report=None) for s in self._last_sessions]
        stale_after = max(self.cfg.agent.heartbeat_seconds * 3, self.cfg.agent.poll_seconds * 5, 20.0)
        present = set()
        for s in sessions:
            present.add(s.session_id)
            report = self._reports.get(s.session_id)
            if report is not None and mono - report.received <= stale_after:
                s.report = report
                if s.locked is None:
                    s.locked = report.locked
                s.idle_seconds = report.idle_seconds  # GetLastInputInfo is per session and precise
            presence = evaluate_presence(s, self.cfg.activity)
            s.presence = presence.state
            s.presence_reason = presence.reason
            self._presence[s.session_id] = presence
        for sid in list(self._reports):
            if sid not in present:
                self._reports.pop(sid, None)
        for sid in list(self._presence):
            if sid not in present:
                self._presence.pop(sid, None)
        for per_session in (self._agent_status_sent, self._lock_requested, self._lock_enforced, self._lock_failed_at):
            for sid in [sid for sid in per_session if sid not in present]:
                per_session.pop(sid, None)
        with self._agent_messages_lock:   # the IPC thread adds to this one (_agent_may_send)
            for sid in [sid for sid in self._agent_messages if sid not in present]:
                self._agent_messages.pop(sid, None)
        return sessions

    def _ensure_user(self, user: str) -> _UserView:
        view = self._users.get(user)
        if view is None:
            view = _UserView(user=user)
            self._users[user] = view
            policy = self.cfg.user_policy(user)
            self.slugs.assign(user, policy.slug if policy is not None else None)
            stored = self.store.get_setting(user, SETTING_TAMPER)
            if isinstance(stored, dict) and stored.get("reason") in TAMPER_REASONS:
                view.tamper = {"reason": stored["reason"], "ts": stored.get("ts"), "detail": str(stored.get("detail") or "")}
        return view

    # -- actions ----------------------------------------------------------------
    def _execute(self, action: Action, by_user: dict[str, list[SessionInfo]]) -> None:
        sessions = by_user.get(action.user, [])
        targets = action.sessions or [s.session_id for s in sessions if s.logged_in]
        log.info("action %s for %s (sessions %s) %s", action.kind, action.user, targets, action.title)
        if action.kind == "warn":
            self.notify_sessions(targets, action.title, action.message, action.level)
            self._emit_user_event(action.user, "grace_started" if action.level == "critical" else "warning",
                                  minutes_left=action.minutes_left, reason=action.reason)
            if action.reason == "bedtime" and action.level == "critical":
                self._emit_user_event(action.user, "bedtime")
        elif action.kind == "logoff":
            self.notify_sessions(targets, action.title, action.message, "critical")
            for sid in targets:
                self._logoff_session(sid)
            self._time_up(action, "logoff")
        elif action.kind == "lock":
            for sid in targets:
                self._lock_session(sid, enforce=True)
            self._time_up(action, "lock")
        elif action.kind == "shutdown":
            # anybody else who is logged in - also in a disconnected session (switch user), where
            # unsaved work would be lost just the same - turns the shutdown into a logoff
            others = [s for u, ss in by_user.items() if u != action.user for s in ss if s.logged_in]
            if others:
                log.warning("shutdown requested for %s but other users are logged in (%s); logging off instead",
                            action.user, sorted({s.user for s in others}))
                for sid in targets:
                    self._logoff_session(sid)
            else:
                self.power.shutdown(message=self.messages("time_over"), delay=5)
            self._time_up(action, "shutdown")
        elif action.kind in ("block", "unblock"):
            # The first one after a start reads the account first (``check``): one that already is
            # as wanted - open in the morning, as it was left - is no change, neither for the log
            # nor for Home Assistant, whose "login unblocked" fired at every start of the PC.
            first = self._block_applied.get(action.user) is None
            if action.kind == "block":
                self._request_block(action.user, True, announce=True, reason=action.reason, check=first)
            else:
                # (when it fails for a user who is no longer managed, nothing else would try again)
                self._request_block(action.user, False, announce=True, pending=True, check=first)
        elif action.kind == "profile":
            # the profile schedule switched it (the first day of the holidays, the last)
            self._emit_user_event(action.user, "profile_changed", profile=action.reason, source="schedule")

    def _time_up(self, action: Action, kind: str) -> None:
        """Announce "time is up" once per spell.  The enforcement itself is repeated for as long
        as the user stays logged in (a locked session is), the event and its trigger are not;
        ``_transitions`` re-arms it when the user has time again or is gone."""
        view = self._ensure_user(action.user)
        key = (kind, action.reason)
        if view.time_up_sent == key:
            return
        view.time_up_sent = key
        self.store.log_event(action.user, "time_up", f"{kind} ({action.reason})")   # counted by the weekly summary
        self._emit_user_event(action.user, "time_up", action=kind, reason=action.reason)

    def _logoff_session(self, session_id: int) -> None:
        if self.sessions is None:
            return
        try:
            self.sessions.logoff(session_id, False)
            self.store.log_event(None, "logoff_session", str(session_id))
        except Exception as exc:  # noqa: BLE001
            log.error("logoff of session %s failed: %s", session_id, exc)
        self._reports.pop(session_id, None)

    def _session_by_id(self, session_id: int) -> Optional[SessionInfo]:
        return next((s for s in self._last_sessions if s.session_id == session_id), None)

    def _multiseat(self) -> Optional[str]:
        """The multiseat software in use (shown in the service info): "aster", "hydra" or None."""
        ask = getattr(self.sessions, "multiseat", None)
        if callable(ask):
            try:
                return ask()
            except Exception:  # noqa: BLE001 - only a piece of information
                return None
        return next((s.seat for s in self._last_sessions if s.seat), None)

    def _request_block(self, user: str, blocked: bool, *, announce: bool = False, reason: str = "",
                       pending: bool = False, check: bool = False, note: str = "") -> None:
        """Ask for the login of ``user`` to be blocked or unblocked.

        While the loop runs the change is made by the worker (``BlockWorker``) and its result
        comes back as a ``_block_done`` item; without a worker it is made here and now.
        Either way :meth:`_block_done` does what follows from it.  ``announce``: tell Home
        Assistant when it worked (``login_blocked`` with ``reason`` / ``login_unblocked``);
        ``pending``: an unblock that fails for a user who is no longer managed is tried again;
        ``check``: only make sure - read the account and change it when it is not as wanted;
        ``note``: a line for the log when it worked."""
        if self.blocker is None:
            return
        job = {"user": user, "blocked": bool(blocked), "announce": announce, "reason": reason, "pending": pending,
               "check": check, "applied": self._block_applied.get(user), "note": note}
        worker = self._block_worker
        if worker is not None:
            worker.submit(job)
        else:
            self._block_done(run_block_job(self.blocker, job))

    def _block_done(self, job: dict[str, Any]) -> None:
        """What follows from a block job (main loop).  The event log gets a line when the state
        changed, not for every time it is confirmed."""
        if not job.get("ran"):
            return
        user, blocked = job["user"], bool(job["blocked"])
        if not job.get("ok"):
            if job.get("pending") and not self.timekeeper.is_managed(user):
                self._pending_unblocks.add(user)
            return
        # (after a start nothing is applied yet: a check that read the account as it is wanted
        # changed nothing, and logged "login_unblock" for every user at every start)
        if self._block_applied.get(user) != blocked and job.get("was") != blocked:
            self.store.log_event(user, "login_block" if blocked else "login_unblock", self.cfg.time_limits.block_method)
        self._block_applied[user] = blocked
        self._pending_unblocks.discard(user)
        self._unblock_tries.pop(user, None)
        if job.get("note"):
            log.info("%s", job["note"])
        if job.get("announce") and job.get("was") != blocked:
            if blocked:
                self._emit_user_event(user, "login_blocked", reason=job.get("reason") or None)
            else:
                self._emit_user_event(user, "login_unblocked")

    def _apply_block(self, user: str, blocked: bool) -> bool:
        """Block or unblock the login of ``user`` here and now; True when the account is in that
        state.  (The tick asks through :meth:`_request_block`, which does not wait.)"""
        if self.blocker is None:
            return True
        job = run_block_job(self.blocker, {"user": user, "blocked": bool(blocked)})
        self._block_done(job)
        return bool(job["ok"])

    def _reassert_blocks(self, now: datetime, mono: float) -> None:
        if self.blocker is None or mono - self._block_asserted_at < self.cfg.time_limits.reassert_block_seconds:
            return
        self._block_asserted_at = mono
        for user in self.timekeeper.managed_users():
            self._request_block(user, self._status(user, now).block_desired, check=True)
        for user in list(self._pending_unblocks):   # no longer managed, and the unblock failed so far
            self._unblock_tries[user] = self._unblock_tries.get(user, 0) + 1
            if self.timekeeper.is_managed(user) or self._unblock_tries[user] > 12:
                self._pending_unblocks.discard(user)   # managed again, or the account is gone for good
                self._unblock_tries.pop(user, None)
            else:
                self._request_block(user, False, announce=True, pending=True)

    # -- activity ---------------------------------------------------------------
    def _pick_session(self, sessions: list[SessionInfo]) -> Optional[SessionInfo]:
        candidates = [s for s in sessions if s.state == "active"]
        if not candidates:
            return None
        candidates.sort(key=lambda s: (bool(s.locked), s.report is None, PRESENCE_ORDER.get(s.presence or "none", 9),
                                       s.idle_seconds if s.idle_seconds is not None else 1e9))
        return candidates[0]

    def _track_activity(self, now: datetime, by_user: dict[str, list[SessionInfo]]) -> None:
        for user, view in list(self._users.items()):
            # one user at a time: what goes wrong for one seat must not cost the others their figures
            self._step(f"activity of {user}", self._track_user, user, view, now, by_user.get(user, []))

    def _track_user(self, user: str, view: _UserView, now: datetime, sessions: list[SessionInfo]) -> None:
        today = now.date()
        now_ts = now.timestamp()
        best = self._pick_session(sessions)
        view.best_session = best.session_id if best else None
        activity = self._session_activity(best)
        view.activity = activity
        last = view.last_activity_tick
        view.last_activity_tick = now_ts if sessions else None
        if not sessions or last is None:
            return
        if self.cfg.workplace_mode:
            if not self.records(user, now):   # not recorded at all, or outside the work hours
                return
        elif not self.cfg.activity.track_unmanaged_users and not self.timekeeper.is_managed(user):
            return
        dt = max(0.0, now_ts - last)
        if dt > 120.0:  # the PC slept or the clock jumped: that time was not spent in the app
            dt = float(self.cfg.time_limits.tick_seconds)
        if dt > 0 and best is not None:
            state = "locked" if best.locked else (best.presence or "active")
            if state in PRESENCE_KINDS:
                self.store.add_hourly(user, now, "presence", state, dt)
            if self.cfg.workplace_mode:
                self.store.add_work(user, today, work_kind(self.wp, activity, state), dt)
        if dt <= 0 or not activity.is_active:
            return
        app_label = (activity.app or "").rsplit(".exe", 1)[0] or activity.app or "unknown"
        app_label = self._recorded_name(user, today, "apps", app_label)
        if activity.category == "gaming":
            self.store.add_usage(user, today, gaming=dt)
            self.store.add_app(user, today, f"game:{app_label}", dt)
            self.store.add_hourly(user, now, "game", app_label, dt)
        else:
            self.store.add_app(user, today, f"app:{app_label}", dt)
            self.store.add_hourly(user, now, "app", app_label, dt)
        if activity.domain:
            domain = self._recorded_name(user, today, "sites", activity.domain)
            self.store.add_site(user, today, domain, dt)
            self.store.add_hourly(user, now, "site", domain, dt)
        if activity.domain or activity.category == "browsing":
            if activity.category != "gaming":
                self.store.add_usage(user, today, browsing=dt)
        policy = self._effective_policy(user, self.timekeeper.policy_for(user))
        if policy is not None and policy.rules:
            self.rules.account(user, policy, today, activity, dt)

    def _session_activity(self, session: Optional[SessionInfo]) -> Activity:
        """What is going on at one seat, from its agent's report."""
        if session is None:
            return Activity(category="none")
        if session.locked:
            return Activity(category="locked")
        if session.presence == "away":
            return Activity(category="away")
        activity = self.classifier.classify(session.report, locked=session.locked, presence=session.presence)
        host = session.report.host if session.report is not None else None
        if host and not activity.url and activity.is_active and self.classifier.is_browser(activity.app or ""):
            # the agent could not read the address bar's text but knows the host (url_method
            # other than uia): rules and site categories match on the full host all the same
            url = "http://" + host
            activity = replace(activity, url=url, domain=activity.domain or host,
                               category=self.classifier.site_category(activity.domain or host, url))
        return activity

    def _recorded_name(self, user: str, today: date, kind: str, name: str) -> str:
        """The name a program or website is recorded under.  The names come from the agent, so
        there is a limit to how many different ones a user gets per day; beyond it time is
        booked on "other" instead of filling the database with made-up names."""
        name = _clean(name, MAX_STORED_NAME).strip() or "unknown"
        key = (user, today.isoformat(), kind)
        seen = self._names_seen.get(key)
        if seen is None:
            for old in [k for k in self._names_seen if k[0] == user and k[2] == kind]:
                del self._names_seen[old]
            if kind == "apps":
                seen = {a.split(":", 1)[-1] for a, _s in self.store.top_apps(user, today, 10 ** 6)}
            else:
                seen = {d for d, _s in self.store.top_sites(user, today, 10 ** 6)}
            self._names_seen[key] = seen
        if name in seen:
            return name
        if len(seen) >= MAX_NAMES_PER_DAY:
            return OTHER_NAME
        seen.add(name)
        return name

    # -- break reminders -----------------------------------------------------------------
    def _wellbeing(self, now: datetime, by_user: dict[str, list[SessionInfo]]) -> None:
        for user, sessions in by_user.items():
            self._step(f"breaks of {user}", self._wellbeing_user, user, now, sessions)

    def _wellbeing_user(self, user: str, now: datetime, sessions: list[SessionInfo]) -> None:
        policy = self.timekeeper.policy_for(user)
        if policy is None:
            return
        enabled = self.timekeeper.breaks_enabled(user, policy)
        engaged = any(s.presence in ("active", "passive") for s in sessions)
        # what the agents say of the seats in use: the last real input, and whether a film is on
        seated = [s for s in sessions if s.presence in ("active", "passive") and s.report is not None]
        input_idle = min((s.report.idle_seconds for s in seated), default=None)
        due = self.breaks.tick(user, policy.breaks, now.timestamp(), now.date(), engaged=engaged, enabled=enabled,
                               input_idle_seconds=input_idle, passive=any(s.presence == "passive" for s in seated))
        if due:
            targets = [s.session_id for s in sessions if s.presence in ("active", "passive")]
            # (a title or text left as it is built in is shown in the language in force)
            defaults = BreakConfig()
            title = self.messages("break_title") if due["title"] == defaults.title else due["title"]
            message = self.messages("break_message") if due["message"] == defaults.message else due["message"]
            self.notify_sessions(targets, title, message, "info")
            self.store.log_event(user, "break_reminder", f"after {due['continuous_minutes']} min")
            self._emit_user_event(user, "break_due", continuous_minutes=due["continuous_minutes"])

    # -- transitions -> device trigger events ---------------------------------------------
    def _transitions(self, now: datetime, by_user: dict[str, list[SessionInfo]]) -> None:
        for user, view in list(self._users.items()):
            self._step(f"transitions of {user}", self._transitions_user, user, view, now, by_user.get(user, []))

    def _transitions_user(self, user: str, view: _UserView, now: datetime, sessions: list[SessionInfo]) -> None:
        logged_in = any(s.logged_in for s in sessions)
        if view.logged_in is not None and logged_in != view.logged_in:
            self._emit_user_event(user, "logged_in" if logged_in else "logged_off")
            self.store.log_event(user, "logged_in" if logged_in else "logged_off", "")
            if not logged_in:
                self.breaks.reset(user)
        view.logged_in = logged_in
        presence = presence_user_state(sessions)
        if view.presence is not None and presence != view.presence:
            if presence == "away" and view.presence != "none":
                self._emit_user_event(user, "presence_away", reason=self._presence_reason(sessions))
            elif view.presence == "away" and presence in ("active", "passive"):
                self._emit_user_event(user, "presence_back")
        view.presence = presence
        if not self.timekeeper.is_managed(user):
            view.time_up_sent = None
            return
        st = self._status(user, now)
        if not logged_in or not (st.enforcing and st.out_of_time):
            view.time_up_sent = None   # gone, or has time again: the next "time is up" is a new one
        if view.focus_active is not None and st.focus_active != view.focus_active:
            self._emit_user_event(user, "focus_started" if st.focus_active else "focus_ended", source=st.focus_source)
            if not st.focus_active:
                self.rules.reset(user)
        view.focus_active = st.focus_active
        self._expire_time_request(user)
        self._weekly_summary(user, now)

    def _presence_reason(self, sessions: list[SessionInfo]) -> str:
        best = self._pick_session(sessions)
        return best.presence_reason if best else ""

    # -- weekly summary ---------------------------------------------------------------------------
    def _weekly_summary(self, user: str, now: datetime) -> None:
        """Once per week and user: what the week that ended looked like.  It is built on the
        first tick of a new week - and at start when last week's is missing - and kept as a
        setting, so the state payload has it without a query."""
        today = now.date()
        start = self.timekeeper.week_start(today) - timedelta(days=7)
        if self._summary_checked.get(user) == start:
            return
        stored = self.store.get_setting(user, SETTING_WEEKLY_SUMMARY)
        if isinstance(stored, dict) and stored.get("week_start") == start.isoformat():
            self._summary_checked[user] = start
            return
        # (marked as done only at the end: a summary that could not be built or stored is
        # tried again on the next tick, not next week)
        end = start + timedelta(days=6)
        figures = self.store.summary_range(user, start, end, top=5)
        days = {day: round(seconds / 60) for day, seconds in figures["days"].items()}
        total = round(figures["active_seconds"] / 60)
        busiest = max(days, key=lambda d: days[d]) if total else None
        since = datetime.combine(start, datetime.min.time(), tzinfo=now.tzinfo).timestamp()
        until = datetime.combine(end + timedelta(days=1), datetime.min.time(), tzinfo=now.tzinfo).timestamp()

        def top(items: list[dict[str, Any]]) -> dict[str, int]:
            return {item["name"]: round(item["seconds"] / 60) for item in items}

        summary = {
            "week_start": start.isoformat(), "week_end": end.isoformat(),
            "total_minutes": total, "days": days, "daily_average_minutes": round(total / 7),
            "busiest_day": busiest, "busiest_day_minutes": days[busiest] if busiest else 0,
            "top_apps": top(figures["apps"]), "top_sites": top(figures["sites"]), "top_games": top(figures["games"]),
            "time_ran_out": self.store.count_events(user, "time_up", since, until),
            "bonus_minutes": round(sum(self.timekeeper.local_bonus_seconds(user, start + timedelta(days=i))
                                       for i in range(7)) / 60),
        }
        self.store.set_setting(user, SETTING_WEEKLY_SUMMARY, summary)
        self._summary_checked[user] = start
        # A week nothing was recorded in (a fresh install, a PC that stayed off) is kept - the
        # payload says so - but not announced: "0 minutes last week" would be noise or wrong.
        if not (figures["active_seconds"] or figures["apps"] or figures["sites"] or figures["games"]):
            return
        self.store.log_event(user, "weekly_summary", f"{start.isoformat()}: {total} min")
        self._emit_user_event(user, "weekly_summary", minutes=total, week_start=start.isoformat())

    # -- events ----------------------------------------------------------------------------
    def _emit_user_event(self, user: str, kind: str, **data: Any) -> None:
        self._stats["events"] += 1
        payload = {"ts": time.time(), "user": user, "event": kind, **{k: v for k, v in data.items() if v is not None}}
        log.debug("event %s for %s %s", kind, user, data)
        self._recent_events.append(payload)
        if self.api is not None:
            self.api.push({"type": "event", **payload})

    def _emit_pc_event(self, kind: str, **data: Any) -> None:
        self._stats["events"] += 1
        payload = {"ts": time.time(), "event": kind, **{k: v for k, v in data.items() if v is not None}}
        self._recent_events.append(payload)
        if self.api is not None:
            self.api.push({"type": "event", **payload})


def _administrators_among(names: list[str]) -> list[str]:
    from .hardening import administrators_among

    return administrators_among(names)


def my_data_server(cfg: Config, backend: Any):
    """The server of the page for the person at the PC - "My activity" in workplace mode, "My
    time" in parental mode: plain HTTP on 127.0.0.1 only (the links never leave the PC), the
    page and what stands behind a link, nothing else."""
    from .api import ApiServer
    from .config import ApiConfig
    from .webui import MY_PAGE, MY_TIME_PAGE

    if cfg.workplace_mode:
        port, page, kind = cfg.workplace.my_data_port, MY_PAGE, "activity"
    else:
        port, page, kind = cfg.time_limits.my_time_port, MY_TIME_PAGE, "time"
    local = ApiConfig(enabled=True, host="127.0.0.1", port=port, advertise=False)
    server = ApiServer(local, backend, me_html=page, me_only=True)
    server.me_kind = kind
    return server


def build_orchestrator(cfg: Config) -> Orchestrator:
    """Wire the real backends (Windows) or graceful no-ops (elsewhere)."""
    from .devices import DeviceMonitor
    from .hwsensors import HardwareSensors
    from .ipc import AgentServer
    from .logonblock import make_blocker
    from .telemetry import Telemetry
    from .winupdate import WindowsUpdate

    # (a database that cannot be opened - locked, a disk that cannot be written - is no reason not
    # to start: the limits of config.yaml are enforced from memory until it can, see Store.reopen)
    store = Store(cfg.storage.path, fallback=True)
    sessions = launcher = None
    if sys.platform == "win32":
        from .launcher import AgentLauncher
        from .winsessions import WindowsSessions

        sessions = WindowsSessions(multiseat_mode=cfg.multiseat.mode)
        if cfg.agent.enabled:
            launcher = AgentLauncher(cfg.agent, agent_settings(cfg))
    else:
        log.warning("not running on Windows: session control, agents and logon blocking are disabled")
    blocker = make_blocker(cfg.time_limits.block_method)
    gpu = None
    if cfg.telemetry.gpu:
        try:
            from .gpu import detect_gpu

            gpu = detect_gpu()
        except Exception as exc:  # noqa: BLE001
            log.info("GPU detection failed: %s", exc)
    telemetry = Telemetry(cfg.telemetry, gpu=gpu)
    hwsensors = HardwareSensors(cfg.hardware_sensors) if sys.platform == "win32" or cfg.hardware_sensors.backend == "lhm_http" else None
    orch = Orchestrator(cfg, store=store, sessions=sessions, blocker=blocker, launcher=launcher,
                        telemetry=telemetry, hwsensors=hwsensors)
    orch.devices = DeviceMonitor(cfg.telemetry, on_event=lambda kind, data: orch._emit_pc_event(kind, **data)) \
        if (cfg.telemetry.usb_devices or cfg.telemetry.printers) else None
    orch.winupdate = WindowsUpdate(cfg.windows_update, on_change=lambda d: orch._emit_pc_event(d.get("event", "updates_available"))) \
        if cfg.windows_update.enabled else None
    if cfg.updates.enabled:
        from .config import data_dir
        from .updater import SelfUpdate

        orch.updater = SelfUpdate(cfg.updates, os.path.join(data_dir(), "update"), on_change=orch._emit_pc_event)
    if not cfg.api.enabled:
        log.warning("api.enabled is false: Home Assistant cannot reach this PC")
    if cfg.agent.enabled and launcher is not None:
        orch.agent_server = AgentServer(
            cfg.agent.ipc_host, cfg.agent.ipc_port, on_report=orch.on_agent_report,
            validate=orch.validate_agent_token, on_connect=orch.on_agent_connected,
            on_disconnect=orch.on_agent_disconnected, on_message=orch.on_agent_message,
        )
    orch.my_data_factory = lambda c: my_data_server(c, orch)
    orch.admin_probe = _administrators_among
    if cfg.api.enabled:
        from .api import ApiServer
        from .webui import SETUP_PAGE

        orch.api = ApiServer(cfg.api, orch, html=SETUP_PAGE)
        orch.api.private_reads = cfg.workplace_mode
        if cfg.api.advertise:
            from .discovery import MdnsAdvertiser

            orch.mdns = MdnsAdvertiser(cfg.api, device_id=cfg.device.id, device_name=cfg.device.name)
    return orch
