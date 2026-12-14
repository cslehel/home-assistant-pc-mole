"""Regression tests for the defects found in the fourth full review (docs/REVIEW-2026-12-ISSUES.md).

Each test names the issue it belongs to (R4-nn).
"""
import contextlib
import io
import logging
import os
import threading
import time
from datetime import datetime

import pytest
import yaml

import pcmole.__main__ as cli
from pcmole import hardening
from pcmole.config import (MIN_RELAUNCH_BACKOFF_SECONDS, MIN_SENSOR_INTERVAL_SECONDS, Config, ConfigError,
                           text_with_mode)
from pcmole.core import Orchestrator
from pcmole.hwsensors import HardwareSensors, SensorFilter
from pcmole.models import HwReading
from pcmole.store import Store

from tests.test_orchestrator import build, session

NOW = datetime(2026, 9, 28, 12, 0, 0)


# -- R4-01: a pattern of hardware_sensors that is no regular expression ---------------------------------

@pytest.mark.parametrize("key", ["include", "exclude"])
@pytest.mark.parametrize("pattern", ["*fan", "(cpu", "[a-", 5, ["x"]])
def test_r4_01_a_sensor_pattern_that_is_no_regular_expression_is_a_config_error(key, pattern):
    with pytest.raises(ConfigError) as err:
        Config.from_dict({"hardware_sensors": {key: [pattern]}})
    assert f"hardware_sensors.{key}" in str(err.value)


def test_r4_01_valid_sensor_patterns_still_load():
    cfg = Config.from_dict({"hardware_sensors": {"include": ["^CPU/temperature/", "fan$"], "exclude": "nvme"}})
    assert cfg.hardware_sensors.include == ["^CPU/temperature/", "fan$"]
    assert cfg.hardware_sensors.exclude == ["nvme"]          # one text is a list of one


def test_r4_01_the_sensor_filter_never_raises_on_a_bad_pattern(caplog):
    """Whatever reaches the filter (a configuration object made in code, an older file that was
    kept as the last good one): it is made when the service starts and must not stop that."""
    cfg = Config.from_dict({}).hardware_sensors
    cfg.include, cfg.exclude = ["*fan", "cpu"], [7, "("]
    with caplog.at_level(logging.ERROR):
        sensors = HardwareSensors(cfg)                        # used to raise re.error / TypeError
    assert [p.pattern for p in sensors.filter.include] == ["cpu"]
    assert [p.pattern for p in sensors.filter.exclude] == ["7"]
    assert "ignoring the invalid pattern" in caplog.text
    reading = HwReading("k", "cpu", "cpu", "temperature", "core", 40.0)
    assert SensorFilter(cfg).accept(reading)


def test_r4_01_a_bad_sensor_pattern_costs_the_last_edit_not_the_service(tmp_path):
    """The promise of ``load_config_or_last_good``: a typing error in config.yaml never takes the
    service down.  The file with the bad pattern must not load - and so not be kept as "good"."""
    path = tmp_path / "config.yaml"
    path.write_text("device: {name: Good}\n", encoding="utf-8")
    cfg, problem = hardening.load_config_or_last_good(str(path), str(tmp_path))
    assert problem is None and cfg.device.name == "Good"
    path.write_text("device: {name: Edited}\nhardware_sensors:\n  exclude: ['*fan']\n", encoding="utf-8")
    cfg, problem = hardening.load_config_or_last_good(str(path), str(tmp_path))
    assert cfg.device.name == "Good" and problem and "hardware_sensors.exclude" in problem
    HardwareSensors(cfg.hardware_sensors)                     # what the service does next
    kept = (tmp_path / hardening.LAST_GOOD_CONFIG).read_text(encoding="utf-8")
    assert "Edited" not in kept


def test_r4_01_a_hot_reload_refuses_the_bad_pattern_and_keeps_the_old_configuration(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("device: {name: A}\n", encoding="utf-8")
    orch = Orchestrator(Config.load(str(path)), store=Store(":memory:"), clock=lambda: NOW)
    path.write_text("device: {name: B}\nhardware_sensors:\n  include: ['(']\n", encoding="utf-8")
    result = orch.reload_config()
    assert result["ok"] is False and "hardware_sensors.include" in result["error"]
    assert orch.cfg.device.name == "A"


# -- R4-02: time_limits.users written as text ------------------------------------------------------------

@pytest.mark.parametrize("users", ["kevin", "kevin, anna", 5, True])
def test_r4_02_users_that_are_no_list_are_a_config_error(users):
    """``users: kevin`` used to become the five users k, e, v, i and n."""
    with pytest.raises(ConfigError):
        Config.from_dict({"time_limits": {"users": users}})


def test_r4_02_the_message_says_how_users_are_written():
    with pytest.raises(ConfigError) as err:
        Config.from_yaml("time_limits:\n  users: kevin\n")
    assert "time_limits.users must be a list" in str(err.value) and "- name" in str(err.value)


def test_r4_02_every_form_that_was_valid_still_is():
    as_list = Config.from_yaml("time_limits:\n  users:\n    - name: kevin\n    - anna\n")
    assert [p.name for p in as_list.time_limits.users] == ["kevin", "anna"]
    as_mapping = Config.from_yaml("time_limits:\n  users:\n    kevin: {daily_limit_minutes: 60}\n    anna:\n")
    assert [p.name for p in as_mapping.time_limits.users] == ["kevin", "anna"]
    assert Config.from_yaml("time_limits:\n  users:\n").time_limits.users == []
    assert Config.from_yaml("time_limits:\n  users: []\n").time_limits.users == []


# -- R4-03: switching the mode in a config.yaml that starts with a byte order mark -------------------------

BOM = "﻿"


@pytest.mark.parametrize("body", [
    "mode: parental\ntime_limits:\n  users: []\n",
    "# my settings\n\ndevice: {name: PC}\n",                # no mode line yet: one is put in
    "mode: parental   # as installed\r\ndevice: {name: PC}\r\n",
])
def test_r4_03_the_mode_is_changed_in_a_file_with_a_byte_order_mark(body):
    changed = text_with_mode(BOM + body, "workplace")
    assert changed.startswith(BOM) and changed.count(BOM) == 1      # where it was, and only there
    assert yaml.safe_load(changed)["mode"] == "workplace"
    assert Config.from_yaml(changed).mode == "workplace"
    # and exactly what the same file without the mark becomes
    assert changed[1:] == text_with_mode(body, "workplace")


def test_r4_03_set_mode_from_home_assistant_works_on_a_file_with_a_byte_order_mark(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("mode: parental\ndevice: {name: PC}\n", encoding="utf-8-sig")   # Notepad's "UTF-8 with BOM"
    orch = Orchestrator(Config.load(str(path)), store=Store(":memory:"), clock=lambda: NOW)
    result = orch.set_mode("workplace")
    assert result["ok"] is True and result["changed"] is True, result
    assert orch.cfg.mode == "workplace"
    raw = path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbfmode: workplace")
    assert Config.load(str(path)).mode == "workplace"


# -- R4-04: a config.yaml whose time stamp is in the future ------------------------------------------------

def test_r4_04_a_configuration_saved_with_a_time_stamp_in_the_future_is_reloaded(tmp_path):
    """The clock was ahead when the file was saved (or it was copied from a PC whose clock is):
    "changed less than two seconds ago" was true until the clock had caught up - no hot reload."""
    path = tmp_path / "config.yaml"
    path.write_text("device: {name: A}\n", encoding="utf-8")
    orch = Orchestrator(Config.load(str(path)), store=Store(":memory:"), clock=lambda: NOW)
    path.write_text("device: {name: B}\n", encoding="utf-8")
    ahead = time.time() + 3600
    os.utime(path, (ahead, ahead))
    orch._check_config_reload(time.time(), time.monotonic())
    assert orch.cfg.device.name == "B"
    # ... once: the same file is not read again on the next look
    orch._config_checked = float("-inf")
    path_text = path.read_text(encoding="utf-8")
    orch.cfg.device.name = "still B"
    orch._check_config_reload(time.time(), time.monotonic())
    assert orch.cfg.device.name == "still B" and path.read_text(encoding="utf-8") == path_text


def test_r4_04_a_file_that_is_being_written_right_now_still_waits(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("device: {name: A}\n", encoding="utf-8")
    orch = Orchestrator(Config.load(str(path)), store=Store(":memory:"), clock=lambda: NOW)
    path.write_text("device: {name: B}\n", encoding="utf-8")
    written = os.stat(path).st_mtime
    orch._check_config_reload(written + 0.5, time.monotonic())      # half a second after the write
    assert orch.cfg.device.name == "A"
    orch._config_checked = float("-inf")
    orch._check_config_reload(written + 5.0, time.monotonic())      # the writer is done
    assert orch.cfg.device.name == "B"


# -- R4-05: a program in the statistics without its "app:" / "game:" prefix ----------------------------------

def test_r4_05_a_program_recorded_without_a_prefix_does_not_cost_the_users_state():
    """``store.summary_range`` takes such a name for a program; the state payload raised IndexError
    on it, which took the user out of every push for the rest of the day."""
    orch, sessions, _blocker, api = build(NOW)
    orch.store.add_app("kevin", NOW.date(), "chrome", 600)            # no prefix
    orch.store.add_app("kevin", NOW.date(), "app:winword", 300)
    orch.store.add_app("kevin", NOW.date(), "game:roblox", 120)
    sessions.sessions = [session()]
    orch.tick()
    payload = api.user_state("kevin")
    assert payload["top_apps"] == {"chrome": 10.0, "winword": 5.0, "roblox": 2.0}
    assert payload["top_app"] == "chrome" and payload["top_games"] == {"roblox": 2.0}


# -- R4-06: a service command as the argument of another command --------------------------------------------

@pytest.fixture()
def service_calls(monkeypatch):
    """What reaches the Windows service commands (install, remove, stop ...)."""
    import pcmole.service as service

    calls = []
    monkeypatch.setattr(service, "handle_command_line", lambda argv: calls.append(list(argv)))
    return calls


def run_cli(argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = cli.main(argv)
    return code, out.getvalue()


@pytest.mark.parametrize("verb", sorted(cli.SERVICE_COMMANDS))
def test_r4_06_a_pin_that_is_a_service_command_is_hashed_not_run(service_calls, verb):
    """``pcmole pin-hash remove`` removed the service (and printed no hash): a service command
    anywhere on the line was taken for one."""
    code, text = run_cli(["pin-hash", verb])
    assert service_calls == [] and code == 0
    assert text.startswith("parent_pin_hash: pbkdf2_sha256$")


def test_r4_06_a_file_named_like_a_service_command_is_a_file(service_calls, tmp_path):
    config = tmp_path / "start"
    config.write_text("device: {name: PC}\n", encoding="utf-8")
    code, text = run_cli(["check-config", "--config", str(config)])
    assert service_calls == [] and code == 0 and "config OK" in text
    code, text = run_cli(["api-info", "--config", str(config)])
    assert service_calls == [] and code == 0 and '"enabled"' in text
    # ... also when the argument is only the word
    monkey_dir = tmp_path / "work"
    monkey_dir.mkdir()
    old = os.getcwd()
    os.chdir(monkey_dir)
    try:
        code, text = run_cli(["check-config", "--config", "stop"])
    finally:
        os.chdir(old)
    assert service_calls == [] and code == 2 and "config not found" in text


def test_r4_06_every_own_command_is_listed_in_the_usage_and_comes_before_the_service(service_calls):
    for name in cli.OWN_COMMANDS:
        assert name in cli.USAGE and name not in cli.SERVICE_COMMANDS
    assert not set(cli.OWN_COMMANDS) & cli.SERVICE_COMMANDS


@pytest.mark.parametrize("argv", [["install"], ["--startup", "auto", "install"], ["remove"], ["stop"],
                                  ["install", "--no-harden"], ["harden"], ["debug"]])
def test_r4_06_service_commands_still_reach_the_service(service_calls, argv):
    code, _text = run_cli(argv)
    assert code == 0 and service_calls == [argv]


def test_r4_06_an_unknown_command_prints_the_usage(service_calls):
    code, text = run_cli(["frobnicate"])
    assert code == 1 and "usage:" in text and service_calls == []


# -- R4-07: unblock-all without a readable configuration -----------------------------------------------------

def test_r4_07_unblock_all_says_what_is_wrong_instead_of_a_traceback(tmp_path):
    code, text = run_cli(["unblock-all", "--config", str(tmp_path / "nope.yaml")])
    assert code == 2 and "config not found" in text and "Traceback" not in text
    bad = tmp_path / "bad.yaml"
    bad.write_text("time_limits: {block_method: magic}\n", encoding="utf-8")
    code, text = run_cli(["unblock-all", "--config", str(bad)])
    assert code == 2 and "config error" in text and "block_method" in text


def test_r4_07_unblock_all_unblocks_every_limited_user(tmp_path, monkeypatch):
    import pcmole.logonblock as logonblock

    unblocked = []

    class Blocker:
        def unblock(self, user):
            unblocked.append(user)
            return user != "anna"

    monkeypatch.setattr(logonblock, "make_blocker", lambda method: Blocker())
    config = tmp_path / "config.yaml"
    # (a database of its own: the default is this PC's own service's)
    config.write_text(f"storage: {{path: '{(tmp_path / 'pcmole.db').as_posix()}'}}\n"
                      "time_limits:\n  users:\n    - name: kevin\n    - name: anna\n    - {name: dad, unlimited: true}\n",
                      encoding="utf-8")
    code, text = run_cli(["unblock-all", "--config", str(config)])
    assert code == 0 and unblocked == ["kevin", "anna"]
    assert "kevin: unblocked" in text and "anna: FAILED" in text and "dad" not in text
    # in workplace mode the users of time_limits are set aside - and may still be blocked
    unblocked.clear()
    config.write_text("mode: workplace\n" + config.read_text(encoding="utf-8"), encoding="utf-8")
    code, _text = run_cli(["unblock-all", "--config", str(config)])
    assert code == 0 and unblocked == ["kevin", "anna"]


def _service_database(path, changes=(), saved=None):
    """A database as the service leaves it: block changes in its event log, logon hours it kept."""
    store = Store(str(path))
    for user, kind in changes:
        store.log_event(user, kind, "logon_hours")
        time.sleep(0.01)   # one after the other in the log
    for user, hours in (saved or {}).items():
        store.set_setting(user, "logon_hours_saved", hours.hex())
    store.flush()
    store.close()


def test_the_event_log_names_the_accounts_left_blocked(tmp_path):
    import pcmole.logonblock as logonblock

    custom = bytes([0xFF] * 10 + [0x00] * 11)
    _service_database(tmp_path / "pcmole.db", [("anna", "login_block"), ("anna", "login_unblock"), ("ben", "login_block"),
                                               ("Cleo", "login_unblock"), ("cleo", "login_block")], {"ben": custom})
    assert logonblock.block_records(str(tmp_path / "pcmole.db")) == (["ben", "cleo"], {"ben": custom})
    # nothing to read, or nothing readable: nothing
    assert logonblock.block_records(str(tmp_path / "none.db")) == ([], {})
    assert logonblock.block_records(None) == ([], {})
    (tmp_path / "junk.db").write_bytes(b"not a database")
    assert logonblock.block_records(str(tmp_path / "junk.db")) == ([], {})


def test_unblock_all_and_remove_also_reopen_what_only_the_event_log_knows(tmp_path):
    """``remove`` unblocked the users of time_limits only: not those workplace mode sets aside (which
    unblock-all did), and neither an account manage_unknown_users had blocked."""
    import pcmole.logonblock as logonblock

    custom = bytes([0xFF] * 10 + [0x00] * 11)
    _service_database(tmp_path / "pcmole.db", [("guest2", "login_block"), ("kevin", "login_block")], {"guest2": custom})
    cfg = Config.from_dict({"mode": "workplace", "storage": {"path": str(tmp_path / "pcmole.db")},
                            "time_limits": {"users": [{"name": "Kevin"}, {"name": "dad", "unlimited": True}]}})

    class Blocker:
        remembered = None

        def __init__(self):
            self.calls = []

        def unblock(self, user):
            self.calls.append((user, dict(self.remembered or {})))
            return True

    blocker = Blocker()
    assert logonblock.reopen_accounts(cfg, blocker) == {"Kevin": True, "guest2": True}
    assert [user for user, _hours in blocker.calls] == ["Kevin", "guest2"]
    assert blocker.calls[-1][1] == {"guest2": custom}      # its own logon hours go back to it


def test_a_stale_memory_of_logon_hours_does_not_come_back_with_an_unblock(monkeypatch):
    import pcmole.logonblock as logonblock

    custom = bytes([0xFF] * 10 + [0x00] * 11)
    blocker = logonblock.LogonBlocker.__new__(logonblock.LogonBlocker)
    blocker.method = "logon_hours"
    blocker.remembered = {"kevin": custom}                  # from an earlier block whose restore failed
    told = []
    blocker.on_remember = lambda user, hours: told.append((user, hours))
    blocker._remember("Kevin", bytes([0xFF] * 21))          # open at all hours before this block
    assert blocker.remembered == {} and told == [("kevin", None)]
    blocker.remembered = {"kevin": custom}
    blocker._remember("Kevin", None)                        # the hours could not be read: kept
    assert blocker.remembered == {"kevin": custom} and told == [("kevin", None)]


# -- R4-08: intervals that made a thread spin ---------------------------------------------------------------

@pytest.mark.parametrize("value", [0, -5, 0.2])
def test_r4_08_a_sensor_interval_below_a_second_is_raised_with_a_warning(value, caplog):
    with caplog.at_level(logging.WARNING):
        cfg = Config.from_dict({"hardware_sensors": {"interval_seconds": value}})
    assert cfg.hardware_sensors.interval_seconds == MIN_SENSOR_INTERVAL_SECONDS
    assert "hardware_sensors.interval_seconds" in caplog.text


def test_r4_08_the_sensor_thread_pauses_between_reads_whatever_the_configuration_says():
    """With ``interval_seconds: 0`` the thread read the sensors without a pause (66 times a
    second on the PC this was measured on, whatever the backend cost)."""

    class Backend:
        name = "fake"
        reads = 0

        def read(self):
            Backend.reads += 1
            return [HwReading("k", "cpu", "cpu", "temperature", "core", 40.0)]

        def close(self):
            pass

    cfg = Config.from_dict({"hardware_sensors": {"interval_seconds": 0}})
    sensors = HardwareSensors(cfg.hardware_sensors)
    sensors.backend = Backend()
    worker = threading.Thread(target=sensors._loop, daemon=True)
    worker.start()
    time.sleep(0.5)
    sensors._stop.set()
    worker.join(2)
    assert not worker.is_alive() and 1 <= Backend.reads <= 2
    assert [r.key for r in sensors.latest()] == ["k"]


@pytest.mark.parametrize("value", [0, -1, 0.5])
def test_r4_08_a_relaunch_backoff_of_nothing_is_raised_with_a_warning(value, caplog):
    with caplog.at_level(logging.WARNING):
        cfg = Config.from_dict({"agent": {"relaunch_backoff_seconds": value, "relaunch_backoff_max_seconds": 0}})
    assert cfg.agent.relaunch_backoff_seconds == MIN_RELAUNCH_BACKOFF_SECONDS
    assert cfg.agent.relaunch_backoff_max_seconds >= cfg.agent.relaunch_backoff_seconds
    assert "agent.relaunch_backoff_seconds" in caplog.text


def test_r4_08_the_defaults_and_ordinary_values_are_left_alone(caplog):
    with caplog.at_level(logging.WARNING):
        cfg = Config.from_dict({"hardware_sensors": {"interval_seconds": 2.5}, "agent": {"relaunch_backoff_seconds": 3}})
    assert cfg.hardware_sensors.interval_seconds == 2.5 and cfg.agent.relaunch_backoff_seconds == 3
    assert cfg.agent.relaunch_backoff_max_seconds == 300.0
    assert "interval_seconds" not in caplog.text and "relaunch_backoff" not in caplog.text
    defaults = Config.from_dict({})
    assert defaults.hardware_sensors.interval_seconds == 10.0 and defaults.agent.relaunch_backoff_seconds == 15.0


@pytest.mark.parametrize("longest, at_most", [("", 3), ("relaunch_backoff_max_seconds: 0", 5)])
def test_r4_08_an_agent_that_cannot_start_is_not_started_on_every_tick(longest, at_most):
    """End to end: with a backoff of 0 in the file, a seat whose agent fails to start got a new
    process on every tick (40 here); now the wait starts at a second and doubles - up to the
    longest wait configured, which is never less than that second."""

    class Launcher:
        agent_settings = {}

        def __init__(self):
            self.launches = 0

        def launch(self, sid, token, user):
            self.launches += 1
            return None                       # CreateProcessAsUser failed

        def alive(self, handle):
            return False

        def release(self, handle):
            pass

    orch, sessions, _blocker, _api = build(NOW, f"""
        device: {{name: TestPC}}
        telemetry: {{interval_seconds: 0}}
        agent:
          relaunch_backoff_seconds: 0
          {longest}
        time_limits:
          users:
            - {{name: kevin, daily_limit_minutes: 60}}
    """, agent=True)
    orch.launcher = launcher = Launcher()
    mono = [1000.0]
    orch._mono = lambda: mono[0]
    sessions.sessions = [session()]
    for _ in range(40):                       # 40 ticks within 4 seconds
        orch.tick()
        mono[0] += 0.1
    assert 1 <= launcher.launches <= at_most


# -- R4-15: a setting whose name is misspelt ----------------------------------------------------------------

def warnings_of(text, caplog):
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        cfg = Config.from_yaml(text)
    return cfg, [r.getMessage() for r in caplog.records if "is not a setting" in r.getMessage()]


def test_r4_15_a_misspelt_setting_of_a_user_is_named_in_the_log(caplog):
    """``daily_limit_minuts: 60`` was no limit at all - and nothing said so: a user's block, a rule,
    ``default_policy`` and the top level were the places where an unknown name was not even logged."""
    cfg, said = warnings_of("""
        time_limits:
          users:
            - name: kevin
              daily_limit_minuts: 60
              bedtme: "21:00"
              Action: lock
    """, caplog)
    assert cfg.time_limits.users[0].has_restrictions is False          # (still loads: an existing file keeps working)
    assert said == ["user 'kevin': 'daily_limit_minuts' is not a setting and is ignored - did you mean 'daily_limit_minutes'?",
                    "user 'kevin': 'bedtme' is not a setting and is ignored - did you mean 'bedtime'?",
                    "user 'kevin': 'Action' is not a setting and is ignored - did you mean 'action'?"]


def test_r4_15_the_same_for_rules_the_default_policy_and_the_top_level(caplog):
    _cfg, said = warnings_of("""
        tim_limits: {}
        mqtt: {host: broker}
        time_limits:
          default_policy: {daily_limt: 5, rules: [{name: A, sites: [a.com], blocked: true, mesage: x}]}
          rules:
            - {name: YT, sites: [youtube.com], daily_limit_minuts: 30, blocked: true}
          users:
            kevin:
              rules:
                TikTok: {sites: [tiktok.com], bloked: true, blocked: true}
            anna: {daily_limit_minutes: 60, rules: [{name: R, apps: [r.exe], blocked: true, whatever: 1}]}
    """, caplog)
    assert said == [
        "config.yaml: 'tim_limits' is not a setting and is ignored - did you mean 'time_limits'?",
        "config.yaml: 'mqtt' is not a setting and is ignored",
        "time_limits.default_policy: 'daily_limt' is not a setting and is ignored - did you mean 'daily_limit'?",
        "time_limits.default_policy: rule 'A': 'mesage' is not a setting and is ignored - did you mean 'message'?",
        "time_limits.rules: rule 'YT': 'daily_limit_minuts' is not a setting and is ignored - did you mean 'daily_limit_minutes'?",
        "user 'kevin': rule 'TikTok': 'bloked' is not a setting and is ignored - did you mean 'blocked'?",
        "user 'anna': rule 'R': 'whatever' is not a setting and is ignored",
    ]


def test_r4_15_every_spelling_that_is_read_is_known(caplog):
    """Each name the parsers ask for is in the lists the warning goes by - a setting that is added
    to one and not the other would be reported as unknown to everybody who uses it."""
    import inspect
    import re as _re

    import pcmole.config as config

    def asked(function) -> set:
        source = inspect.getsource(function)
        return set(_re.findall(r'(?:merged|item)\.get\("([a-z_]+)"', source)) | set(_re.findall(r'(?:merged|item)\["([a-z_]+)"\]', source))

    user = asked(config.parse_user_policy)
    rule = asked(config.parse_rule)
    assert len(user) >= 25 and len(rule) >= 15
    assert user <= config.USER_KEYS, user - config.USER_KEYS
    assert rule <= config.RULE_KEYS, rule - config.RULE_KEYS
    assert set(config.PROFILE_KEYS) <= config.USER_KEYS
    assert {alias for aliases in config.PROFILE_KEYS.values() for alias in aliases} <= config.USER_KEYS
    top = set(_re.findall(r'raw\.get\("([a-z_]+)"', inspect.getsource(config.Config._from_dict)))
    assert top == config.TOP_LEVEL_KEYS
    # what the service stores for a rule made in Home Assistant is made of known names too
    from pcmole.core import RULE_FIELDS

    assert set(RULE_FIELDS) | {"name"} <= config.RULE_KEYS
    _cfg, said = warnings_of("""
        time_limits:
          users:
            - name: kevin
              display_name: Kevin
              unlimited: false
              daily_limit: 60
              daily_limit_minutes: {weekdays: 60, weekend: 120}
              weekly_limit: 600
              weekly_limit_minutes: 600
              allowed_windows: "07:00-21:00"
              allowed_hours: "07:00-21:00"
              warn_at_minutes: [5]
              action: lock
              grace_seconds: 30
              count_idle: true
              count_away: false
              count_passive: true
              count_locked: false
              idle_threshold_seconds: 300
              idle_threshold_minutes: 5
              block_login: true
              rollover: 30
              rollover_max_minutes: 30
              bedtime: "21:00"
              wake: "07:00"
              wake_time: "07:00"
              bedtime_parent_extension_minutes: 15
              breaks: true
              focus: [winword.exe]
              rewards: [Dishes]
              profiles: {holiday: {daily_limit: 180}}
              rules:
                - {name: A, app: a.exe, site: a.com, domains: [b.com], category: video, block: true}
                - {name: B, apps: [b.exe], sites: [c.com], categories: [video], daily_limit: 5, daily_limit_minutes: 5,
                   weekly_limit: 50, weekly_limit_minutes: 50, allowed_hours: "16:00-19:00", blocked: false,
                   warn_at_minutes: [1], action: warn, message: x, icon: "mdi:x"}
    """, caplog)
    assert said == []


def test_r4_15_the_example_configuration_has_no_unknown_setting(caplog):
    from pcmole.example_config import EXAMPLE_CONFIG

    _cfg, said = warnings_of(EXAMPLE_CONFIG, caplog)
    assert said == []
