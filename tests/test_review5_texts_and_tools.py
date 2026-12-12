"""The texts a child sees and their translations, the warnings of the configuration, the minimum
length of a token, and the command-line tools that followed the fourth review: the JSON Schema of
config.yaml, the diagnostics bundle, the secret for offline codes."""
import json
import logging
import os
import zipfile
from datetime import datetime

import pytest
import yaml

from pcmole import __main__ as cli
from pcmole.agent.tray import TRAY_LABELS, request_label, request_menu_items, tray_labels
from pcmole.config import RULE_KEYS, TOP_LEVEL_KEYS, USER_KEYS, Config, ConfigError
from pcmole.core import agent_settings
from pcmole.diagnostics import REDACTED, build_bundle, redact, redact_config_text
from pcmole.messages import EN, LANGUAGE_NAMES, Messages, check_overrides, languages, placeholders
from pcmole.messages_lang import LANGUAGES
from pcmole.schema import build_schema, schema_text
from pcmole.util import human_minutes
from pcmole.webui import MY_TIME_PAGE

from tests.test_review4_usecases import Sim, no_hidden_step_failures, shell  # noqa: F401 - the fixtures apply here too

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# -- the catalogue ------------------------------------------------------------------------------------------------

def test_every_language_has_every_text_with_the_same_placeholders():
    assert languages() == ["en", "de", "es", "fr", "hu"] and set(LANGUAGE_NAMES) == set(languages())
    plain = {key for key in EN if not key.endswith("_one")}
    for code, texts in LANGUAGES.items():
        assert plain <= set(texts), (code, sorted(plain - set(texts)))
        assert set(texts) <= set(EN), (code, sorted(set(texts) - set(EN)))
        for key, text in texts.items():
            base = key[:-4] if key.endswith("_one") else key
            assert placeholders(text) <= placeholders(EN[base]), (code, key)
            assert text.strip() == text and text, (code, key)
            if not key.endswith("_one"):                       # nothing a sentence needs is left out
                assert placeholders(EN[key]) - {"n"} <= placeholders(text) | ({"n"} if key + "_one" in texts else set()), (code, key)


def test_the_form_for_one_exists_where_the_english_text_counts():
    for key in EN:
        if key.endswith("_one"):
            assert key[:-4] in EN and "{n}" in EN[key[:-4]] and "{n}" not in EN[key]


def test_english_reads_as_it_always_did():
    text = Messages()
    assert text("warn_title", n=5) == "5 minutes left" and text("warn_title", n=1) == "1 minute left"
    assert text("warn_daily", n=1) == "Your computer time ends in about 1 minute. Please save your work."
    assert text("warn_bedtime", n=15) == "Bedtime is in about 15 minutes. Please save your work."
    assert text("grace_logoff", why=text("grace_why_bedtime"), seconds=60) == \
        "It is bedtime. You will be logged off in 60 seconds. Save your work now."
    assert text("rule_warn_day", rule="YouTube", n=1) == "You have about 1 minute of YouTube left today."
    for seconds in (None, 0, 59, 60, 3599, 3600, 3660, 5400, 86400 * 2, -5):
        assert text.duration(seconds) == human_minutes(seconds)


def test_a_language_without_a_form_for_one_uses_its_plain_text():
    hu, de = Messages("hu"), Messages("de")
    assert hu("warn_title", n=1) == "Még 1 perc van hátra" and hu("warn_title", n=5) == "Még 5 perc van hátra"
    assert de("warn_title", n=1) == "Noch 1 Minute" and de("warn_title", n=5) == "Noch 5 Minuten"
    assert hu.duration(3900) == "1 óra 05 perc" and de.duration(600) == "10 Min."
    assert Messages("xx").language == "en" and Messages("xx")("time_over") == EN["time_over"]


def test_a_familys_own_words_come_first():
    text = Messages("de", {"time_over": "Schluss für heute!", "warn_title": "Noch {n} Min!"})
    assert text("time_over") == "Schluss für heute!"
    assert text("warn_title", n=5) == "Noch 5 Min!" and text("warn_title", n=1) == "Noch 1 Min!"     # theirs, also for one
    assert text("title_bedtime") == "Schlafenszeit"                    # the rest stays German
    broken = Messages("en", {"warn_title": "{nope} left"})             # (config.yaml refuses this; never a crash anyway)
    assert broken("warn_title", n=3) == "3 minutes left"


def test_groups_for_the_tray_and_the_page():
    menu = Messages("fr").group("menu_")
    assert menu["status"] == "Temps restant" and menu["minutes_one"] == "1 minute" and menu["minutes"] == "{n} minutes"
    assert Messages("hu").group("menu_")["minutes_one"] == "{n} perc"  # no form of its own: the plain one
    assert set(menu) == set(TRAY_LABELS)
    page = Messages("es").group("page_")
    assert page["title"] == "Mi tiempo" and page["ask"] == "Pedir {m} minutos"


def test_the_page_has_an_english_text_for_everything_the_service_can_send():
    for name in Messages().group("page_"):
        if name in ("not_available", "no_limit_account", "later"):     # said by the tray, not shown on the page
            continue
        assert f"\n    {name}: " in MY_TIME_PAGE or f" {name}: " in MY_TIME_PAGE, name
    # ... and they are the same words
    assert 'left_today: "Left today"' in MY_TIME_PAGE and EN["page_left_today"] == "Left today"


def test_what_is_wrong_with_a_text_of_ones_own():
    usable, problems = check_overrides({
        "time_over": "Enough!", "warn_title": "{n} to go", "warn_title_one": "one to go", "tim_over": "x",
        "warn_daily": "{minutes} left", "rule_title": "{rule} {0}", "more_title": ["a"], "focus_on": None,
        "grace_logoff": "{why} bye in {seconds}s", "page_title": 7, "being_closed": "100 % {{closed}}"})
    assert usable == {"time_over": "Enough!", "warn_title": "{n} to go", "warn_title_one": "one to go",
                      "grace_logoff": "{why} bye in {seconds}s", "page_title": "7", "being_closed": "100 % {{closed}}"}
    text = " | ".join(problems)
    assert "'tim_over' is not the name of a text - did you mean 'time_over'?" in text
    assert "messages.warn_daily: {minutes} is not known for this text (it has: {n})" in text
    assert "messages.rule_title" in text and "messages.more_title must be text" in text and "messages.focus_on must be text" in text
    assert len(problems) == 5
    assert check_overrides(None) == ({}, []) and check_overrides("x")[1] == ["messages must be a mapping of a text's name to the text"]


# -- language: and messages: in config.yaml ---------------------------------------------------------------------------

LOCAL = """
device: {name: TestPC}
telemetry: {interval_seconds: 0}
language: de
messages:
  time_over: "Schluss für heute!"
  nonsense: "x"
time_limits:
  time_requests: {options: [15, 60]}
  users:
    - name: kevin
      daily_limit_minutes: 60
      warn_at_minutes: [5, 1]
      rules: [{name: YouTube, sites: [youtube.com], daily_limit_minutes: 1}]
"""


def test_the_configuration_takes_a_language_and_texts():
    cfg = Config.from_dict(yaml.safe_load(LOCAL))
    assert cfg.language == "de" and cfg.messages == {"time_over": "Schluss für heute!"}
    assert any("'nonsense' is not the name of a text" in w for w in cfg.warnings)
    assert Config.from_dict({}).language == "en" and Config.from_dict({"language": "HU"}).language == "hu"
    assert Config.from_dict({"language": "de-AT"}).language == "de" and Config.from_dict({"language": "fr_FR"}).language == "fr"
    with pytest.raises(ConfigError) as error:
        Config.from_dict({"language": "klingon"})
    assert "en, de, es, fr, hu" in str(error.value)


def test_a_day_in_german():
    sim = Sim(LOCAL, start=datetime(2026, 9, 28, 15, 0))
    sim.login()
    sim.show(name="notepad.exe")
    sim.run(55 * 60 + 5)
    notes = [(m["title"], m["message"]) for _s, m in sim.agents.messages("notify")]
    assert notes[-1] == ("Noch 5 Minuten", "Deine Computerzeit endet in etwa 5 Minuten. Bitte speichere deine Arbeit.")
    status = [m for _s, m in sim.agents.messages("status")][-1]
    assert status["text"] == "Heute noch 5 Min." and status["state"] == "warn"
    sim.run(4 * 60)
    assert [m["title"] for _s, m in sim.agents.messages("notify")][-1] == "Noch 1 Minute"
    sim.run(60)
    title, message = [(m["title"], m["message"]) for _s, m in sim.agents.messages("notify")][-1]
    assert title == "Die Zeit ist um"
    assert message == ("Du hast deine Computerzeit für heute aufgebraucht (1 Std. 00 Min.). "
                       "Du wirst in 60 Sekunden abgemeldet. Speichere jetzt deine Arbeit.")
    sim.run(65)
    assert [m["message"] for _s, m in sim.agents.messages("notify")][-1] == "Schluss für heute!"       # the family's own
    assert sim.state()["limiting_factor"] == "daily"                                # what Home Assistant gets stays as it is
    labels = sim.orch.my_time("kevin", sim.now)["labels"]
    assert labels["title"] == "Meine Zeit" and labels["use_code"] == "Code einlösen"


def test_rules_and_the_closes_in_the_language():
    sim = Sim(LOCAL, start=datetime(2026, 9, 28, 15, 0))
    sim.login()
    sim.show(name="chrome.exe", domain="youtube.com", url="https://youtube.com/", host="youtube.com", title="YouTube")
    sim.run(70)
    closed = sim.state()["activity_details"]["closed"][-1]
    assert closed["reason"] == "Deine tägliche Zeit für YouTube (1 Min.) ist aufgebraucht. Es wird geschlossen."
    assert sim.command(action="notify", user="kevin", message="Essen!")["ok"]
    assert [m["title"] for _s, m in sim.agents.messages("notify")][-1] == "Nachricht"


def test_the_agent_gets_the_menu_in_the_language_and_is_restarted_when_it_changes():
    german = Config.from_dict(yaml.safe_load(LOCAL))
    english = Config.from_dict(yaml.safe_load(LOCAL.replace("language: de", "language: en")))
    labels = agent_settings(german)["labels"]
    assert labels["time_request"] == "Um mehr Zeit bitten" and labels["closed"] == "Warum wurde es geschlossen?"
    assert agent_settings(english)["labels"] == TRAY_LABELS
    assert agent_settings(german) != agent_settings(english)           # which is what makes the agents start again
    json.dumps(agent_settings(german))
    cleaned = tray_labels(labels)
    assert request_label(15, cleaned) == "15 Minuten" and request_label(60, cleaned) == "1 Stunde"
    assert request_label(120, cleaned) == "2 Stunden" and request_label(1, cleaned) == "1 Minute"
    assert request_label(90) == "90 minutes" and request_label(60) == "1 hour" and request_label(1) == "1 minute"
    assert [label for _id, label in request_menu_items([15, 60], cleaned)] == ["15 Minuten", "1 Stunde"]
    assert request_label(15, {"minutes": "{nope}"}) == "15 minutes"    # a text that cannot be filled in: English


def test_a_reload_changes_the_language_of_what_is_said():
    sim = Sim(LOCAL, start=datetime(2026, 9, 28, 15, 0))
    sim.login()
    sim.show(name="notepad.exe")
    sim.run(10)
    assert [m for _s, m in sim.agents.messages("status")][-1]["text"].startswith("Heute noch")
    assert sim.orch.reload_config(Config.from_dict(yaml.safe_load(LOCAL.replace("language: de", "language: hu"))))["ok"]
    sim.run(10)
    assert [m for _s, m in sim.agents.messages("status")][-1]["text"] == "Ma még 59 perc van hátra"
    assert sim.orch.timekeeper.messages is sim.orch.messages and sim.orch.rules.messages is sim.orch.messages


# -- the warnings of the configuration ----------------------------------------------------------------------------------

WARNED = """
device: {name: TestPC}
telemetry: {interval_seconds: 0}
tim_limits: {}
api: {port: 47392.5}
time_limits:
  users:
    - name: kevin
      daily_limit_minuts: 60
      weekly_limit_minutes: off
      bedtime: "21:00"
      rules: [{name: Games, apps: [game.exe], bloked: true, blocked: true}]
"""


def test_what_a_load_warned_about_is_kept_with_the_configuration(caplog):
    with caplog.at_level(logging.WARNING, logger="pcmole.config"):
        cfg = Config.from_dict(yaml.safe_load(WARNED))
    text = "\n".join(cfg.warnings)
    assert "config.yaml: 'tim_limits' is not a setting and is ignored - did you mean 'time_limits'?" in text
    assert "user 'kevin': 'daily_limit_minuts' is not a setting and is ignored - did you mean 'daily_limit_minutes'?" in text
    assert "'bloked' is not a setting" in text and "a bedtime without a wake_time" in text
    assert "whole number" in text and "off / no / false" in text
    assert len(cfg.warnings) == len(set(cfg.warnings)) >= 6
    assert all("\n" not in w and len(w) <= 400 for w in cfg.warnings)
    assert {r.getMessage().split(":")[0] for r in caplog.records}        # ... and they still go to the log
    assert Config.from_dict({}).warnings == [] and logging.getLogger("pcmole.config").handlers == []


def test_the_warnings_are_collected_even_when_the_log_only_takes_errors():
    logger = logging.getLogger("pcmole.config")
    before = logger.level
    logger.setLevel(logging.ERROR)
    try:
        assert len(Config.from_dict(yaml.safe_load(WARNED)).warnings) >= 6
        assert logger.level == logging.ERROR
    finally:
        logger.setLevel(before)


def test_a_configuration_that_does_not_load_leaves_no_collector_behind():
    with pytest.raises(ConfigError):
        Config.from_dict({"mode": "neither"})
    assert logging.getLogger("pcmole.config").handlers == []


def test_home_assistant_gets_the_warnings():
    sim = Sim(WARNED)
    sim.login()
    sim.tick()
    assert sim.api.pc["config_warnings"] == len(sim.orch.cfg.warnings) >= 6
    details = sim.api.pc["config_warning_details"]
    assert any("daily_limit_minuts" in w for w in details["warnings"]) and "file" in details
    entity = next(e for e in sim.orch.api_entities()["entities"] if e["key"] == "config_warnings")
    assert (entity["value"], entity["attributes"], entity["category"]) == ("config_warnings", "config_warning_details", "diagnostic")
    fixed = WARNED.replace("tim_limits: {}\n", "").replace("daily_limit_minuts", "daily_limit_minutes") \
        .replace("bloked: true, ", "").replace("47392.5", "47392").replace("weekly_limit_minutes: off", "wake_time: '07:00'")
    assert sim.orch.reload_config(Config.from_dict(yaml.safe_load(fixed)))["ok"]
    sim.tick()
    assert sim.api.pc["config_warnings"] == 0 and sim.api.pc["config_warning_details"]["warnings"] == []


def write(tmp_path, text):
    path = tmp_path / "config.yaml"
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_check_config_lists_the_warnings_and_strict_fails_on_them(tmp_path, capsys):
    path = write(tmp_path, WARNED)
    assert cli.main(["check-config", "--config", path]) == 0
    out = capsys.readouterr().out
    assert "warning(s):" in out and "did you mean 'daily_limit_minutes'?" in out and "FAILED" not in out
    assert cli.main(["check-config", "--config", path, "--strict"]) == 1
    assert "FAILED (--strict)" in capsys.readouterr().out
    clean = write(tmp_path, "time_limits: {users: [{name: kevin, daily_limit_minutes: 60}]}\n")
    assert cli.main(["check-config", "--strict", "--config", clean]) == 0
    assert "no warnings" in capsys.readouterr().out
    workplace = write(tmp_path, "mode: workplace\nworkplace: {work_apps: [excel.exe]}\ntim_limits: {}\n")
    assert cli.main(["check-config", "--config", workplace, "--strict"]) == 1        # in either mode
    capsys.readouterr()
    assert cli.main(["check-config", "--config", write(tmp_path, "mode: neither\n"), "--strict"]) == 2


def test_the_example_configuration_has_no_warnings(capsys):
    assert cli.main(["check-config", "--config", os.path.join(ROOT, "config.example.yaml"), "--strict"]) == 0
    assert "no warnings" in capsys.readouterr().out


# -- a token that can be tried from the network ---------------------------------------------------------------------------

@pytest.mark.parametrize("api, ok", [
    ({"enabled": True, "host": "0.0.0.0", "token": "a" * 12}, True),
    ({"enabled": True, "host": "0.0.0.0", "token": "a" * 11}, False),
    ({"enabled": True, "host": "192.168.1.5", "token": "abcd"}, False),
    ({"enabled": True, "host": "0.0.0.0", "token": "a" * 32, "read_token": "short"}, False),
    ({"enabled": True, "host": "0.0.0.0", "token": "a" * 32, "admin_token": "b" * 11}, False),
    ({"enabled": True, "host": "0.0.0.0", "token": "a" * 32, "read_token": "b" * 12, "admin_token": "c" * 12}, True),
    ({"enabled": True, "host": "127.0.0.1", "token": "abcd"}, True),              # this PC only: as before
    ({"enabled": False, "host": "0.0.0.0", "token": "abcd"}, True),               # not served at all
])
def test_a_short_token_on_the_network_is_refused(api, ok):
    if ok:
        assert Config.from_dict({"api": api}).api.token == api["token"]
    else:
        with pytest.raises(ConfigError) as error:
            Config.from_dict({"api": api})
        assert "too short" in str(error.value) and "at least 12" in str(error.value)
        assert api["token"] not in str(error.value) or len(api["token"]) > 12     # the token itself is not repeated


def test_the_tokens_the_tools_make_are_long_enough(capsys):
    assert cli.main(["api-token"]) == 0
    out = capsys.readouterr().out
    token = next(line.split(":", 1)[1].strip().strip('"') for line in out.splitlines() if line.strip().startswith("token:"))
    assert len(token) >= 32
    Config.from_dict({"api": {"enabled": True, "host": "0.0.0.0", "token": token}})


# -- the JSON Schema of config.yaml -------------------------------------------------------------------------------------------

def check(schema, value, root, path="config"):
    """A small validator for what the schema uses; returns what is wrong, as a list of sentences."""
    problems = []
    if "$ref" in schema:
        return check(root["definitions"][schema["$ref"].rsplit("/", 1)[1]], value, root, path)
    if "anyOf" in schema:
        found = [check(option, value, root, path) for option in schema["anyOf"]]
        if all(found):   # none fits: say what is wrong with the form of the right kind
            return min(found, key=lambda problems: (any(p.startswith(f"{path}: is a") for p in problems), len(problems)))
        return problems
    if "enum" in schema and value not in schema["enum"]:
        problems.append(f"{path}: {value!r} is not one of {schema['enum']}")
    kinds = schema.get("type")
    if kinds:
        names = {dict: "object", list: "array", str: "string", bool: "boolean", int: "number", float: "number", type(None): "null"}
        if names[type(value)] not in ([kinds] if isinstance(kinds, str) else kinds):
            problems.append(f"{path}: is a {names[type(value)]}, not {kinds}")
            return problems
    if isinstance(value, dict):
        properties = schema.get("properties", {})
        extra = schema.get("additionalProperties", True)
        for key, item in value.items():
            if str(key) in properties:
                problems += check(properties[str(key)], item, root, f"{path}.{key}")
            elif extra is False:
                problems.append(f"{path}: '{key}' is not a setting")
            elif isinstance(extra, dict):
                problems += check(extra, item, root, f"{path}.{key}")
    if isinstance(value, list) and "items" in schema:
        for i, item in enumerate(value):
            problems += check(schema["items"], item, root, f"{path}[{i}]")
    return problems


def load_yaml(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def test_the_schema_in_the_repository_is_the_one_the_program_makes():
    with open(os.path.join(ROOT, "config.schema.json"), encoding="utf-8") as fh:
        assert fh.read() == schema_text(), "run: python -m pcmole schema --out config.schema.json"
    schema = build_schema()
    assert schema["$schema"].startswith("http://json-schema.org/draft-07") and schema["additionalProperties"] is False
    json.loads(schema_text())


def test_the_schema_knows_every_name_the_reader_knows():
    schema = build_schema()
    assert set(schema["properties"]) == set(TOP_LEVEL_KEYS)
    assert set(schema["definitions"]["user"]["properties"]) == set(USER_KEYS)
    assert set(schema["definitions"]["rule"]["properties"]) == set(RULE_KEYS)
    assert set(schema["properties"]["messages"]["properties"]) == set(EN)
    time_limits = schema["properties"]["time_limits"]["properties"]
    for name in ("users", "default_policy", "rules", "rewards", "breaks", "time_requests", "profiles", "profile_schedule",
                 "offline_codes", "my_time", "my_time_port", "watchdog_seconds", "parent_pin_hash", "tick_seconds"):
        assert name in time_limits, name
    assert "work_windows" not in schema["properties"]["workplace"]["properties"]      # the program's own, not the file's
    assert schema["properties"]["agent"]["properties"]["required"]["enum"][:3] == ["off", "lock", "logoff"]
    assert schema["properties"]["storage"]["properties"]["backups"]


def test_the_example_configuration_fits_the_schema():
    schema = build_schema()
    assert check(schema, load_yaml("config.example.yaml"), schema) == []


def test_every_configuration_of_the_tests_that_loads_fits_the_schema():
    schema = build_schema()
    for text in (LOCAL.replace("  nonsense: \"x\"\n", ""), WARNED.replace("tim_limits: {}\n", "")
                 .replace("daily_limit_minuts", "daily_limit_minutes").replace("bloked: true, ", "")):
        assert check(schema, yaml.safe_load(text), schema) == []
    many = yaml.safe_load("""
mode: workplace
language: hu
agent: {required: off}
workplace: {work_apps: [excel.exe], work_hours: {mon-fri: "08:00-17:00"}, my_data_port: 47399}
commands: {backup: "robocopy a b", wake: {command: "x.exe", run_as: user, user: kevin}}
apps: [{name: Notepad, launch: notepad.exe}]
storage: {backups: 0}
time_limits:
  offline_codes: {codes: {15: ABCDEFGHABCDEFGH}, valid_seconds: 90}
  profile_schedule: {holiday: ["2026-12-21..2027-01-04", sat]}
  profiles: {holiday: {daily_limit_minutes: 180, bedtime: "22:00"}}
  time_requests: false
  breaks: 20
  users:
    kevin: {daily_limit_minutes: {weekdays: 60, weekend: "2h"}, focus: [notepad.exe, khanacademy.org], breaks: true,
            rewards: {Chores: 15}, rules: {YouTube: {sites: youtube.com, daily_limit_minutes: 30}}}
    dad: {unlimited: yes}
""")
    Config.from_dict(many)
    assert check(schema, many, schema) == []


def test_the_schema_underlines_what_check_config_warns_about():
    schema = build_schema()
    problems = check(schema, yaml.safe_load(WARNED), schema)
    text = " | ".join(problems)
    assert "config: 'tim_limits' is not a setting" in text
    assert "'daily_limit_minuts' is not a setting" in text and "'bloked' is not a setting" in text
    assert check(schema, {"mode": "neither"}, schema) and check(schema, {"language": "klingon"}, schema)
    assert check(schema, {"messages": {"tim_over": "x"}}, schema) and check(schema, {"agent": {"required": "kill"}}, schema)
    assert check(schema, {"time_limits": {"users": [{"name": "kevin", "action": "explode"}]}}, schema)


def test_the_example_points_an_editor_at_the_schema():
    with open(os.path.join(ROOT, "config.example.yaml"), encoding="utf-8") as fh:
        first = fh.readline()
    assert first.startswith("# yaml-language-server: $schema=") and first.strip().endswith("/config.schema.json")
    assert build_schema()["$id"] in first


def test_the_schema_command(tmp_path, capsys):
    assert cli.main(["schema"]) == 0
    assert capsys.readouterr().out == schema_text()
    target = tmp_path / "schema.json"
    assert cli.main(["schema", "--out", str(target)]) == 0
    assert target.read_bytes() == schema_text().encode("utf-8")        # with plain line ends, whatever the PC's are


# -- the diagnostics bundle ---------------------------------------------------------------------------------------------------

SECRET_CONFIG = """
# the token is s3cr3t-token-in-a-comment
device: {name: TestPC}
api:
  enabled: true
  token: "everyday-token-1234567890"
  read_token: read-token-1234567890
  admin_token: admin-token-1234567890
  tls_cert: C:/ProgramData/PC Mole/api.pem
  tls_key: C:/ProgramData/PC Mole/api.key
updates: {github_token: ghp_abcdefghijklmnopqrstuvwxyz012345}
commands:
  backup: {command: "robocopy C:\\\\a \\\\\\\\nas\\\\b /user:me /pass:hunter2"}
apps:
  - {name: Game, launch: "game.exe --key=topsecret"}
time_limits:
  parent_pin: "4711"
  parent_pin_hash: "pbkdf2_sha256$200000$00112233445566778899aabbccddeeff$0000000000000000000000000000000000000000000000000000000000000000"
  offline_codes:
    valid_seconds: 90
    codes: {15: JBSWY3DPEHPK3PXPJBSWY3DP, 60: "KRSXG5CTMVRXEZLUKRSXG5CT"}
  users:
    - {name: kevin, daily_limit_minutes: 60}
"""
SECRETS = ("s3cr3t-token-in-a-comment", "everyday-token-1234567890", "read-token-1234567890", "admin-token-1234567890",
           "ghp_abcdefghijklmnopqrstuvwxyz012345", "hunter2", "topsecret", "4711", "00112233445566778899aabbccddeeff",
           "JBSWY3DPEHPK3PXPJBSWY3DP", "KRSXG5CTMVRXEZLUKRSXG5CT")


def test_the_configuration_goes_out_without_its_secrets():
    text = redact_config_text(SECRET_CONFIG)
    for secret in SECRETS:
        assert secret not in text, secret
    shown = yaml.safe_load(text)
    assert shown["api"]["token"] == REDACTED and shown["api"]["enabled"] is True
    assert shown["api"]["tls_key"] == "C:/ProgramData/PC Mole/api.key"          # where the key is, not the key
    assert shown["time_limits"]["users"] == [{"name": "kevin", "daily_limit_minutes": 60}]
    assert shown["time_limits"]["offline_codes"] == {"valid_seconds": 90, "codes": {15: REDACTED, 60: REDACTED}}
    assert shown["commands"]["backup"]["command"] == REDACTED and shown["apps"][0] == {"name": "Game", "launch": REDACTED}


def test_a_configuration_that_is_not_yaml_is_redacted_line_by_line():
    broken = SECRET_CONFIG + "\n  this is: [not yaml\n"
    with pytest.raises(yaml.YAMLError):
        yaml.safe_load(broken)
    text = redact_config_text(broken)
    for secret in SECRETS:
        assert secret not in text, secret
    assert "not valid YAML" in text and "daily_limit_minutes: 60" in text


def test_names_this_version_does_not_know_are_looked_at_too():
    shown = redact({"some": {"new_api_token": "A" * 40, "access_key": "B" * 32, "name": "C" * 40, "token_count": 5,
                             "password": "p", "secret": 12345}})
    assert shown == {"some": {"new_api_token": REDACTED, "access_key": REDACTED, "name": "C" * 40, "token_count": 5,
                              "password": REDACTED, "secret": REDACTED}}


def test_the_bundle(tmp_path):
    config = tmp_path / "data" / "config.yaml"
    logs = tmp_path / "data" / "logs"
    logs.mkdir(parents=True)
    config.write_text(SECRET_CONFIG + f"logging: {{path: '{logs.as_posix()}'}}\n", encoding="utf-8")
    (logs / "pcmole.log").write_text("first line\n" + "x" * 600_000 + "\nlast line\n", encoding="utf-8")
    (logs / "pcmole.log.1").write_text("older\n", encoding="utf-8")
    os.utime(logs / "pcmole.log.1", (1_700_000_000, 1_700_000_000))        # the newest log comes first
    (logs / "notes.txt").write_text("not a log\n", encoding="utf-8")
    target = tmp_path / "out.zip"
    names = build_bundle(str(target), str(config), check_config=lambda: print("config OK") or 0,
                         selftest=lambda: (_ for _ in ()).throw(SystemExit(1)), data_folder=str(tmp_path / "data"),
                         health=lambda cfg: {"ok": True, "port": cfg.api.port})
    assert names == ["about.json", "config.redacted.yaml", "config-warnings.txt", "check-config.txt", "selftest.txt",
                     "health.json", "logs/pcmole.log", "logs/pcmole.log.1", "data-folder.txt"]
    with zipfile.ZipFile(target) as bundle:
        everything = b"\n".join(bundle.read(name) for name in bundle.namelist()).decode("utf-8", "replace")
        assert json.loads(bundle.read("about.json"))["config"] == str(config)
        assert bundle.read("check-config.txt").decode() == "config OK\n\n(exit code: 0)\n"
        assert "(exit code: 1)" in bundle.read("selftest.txt").decode()
        log = bundle.read("logs/pcmole.log")
        assert len(log) < 530_000 and log.rstrip().endswith(b"last line") and b"first line" not in log and b"left out" in log
        assert "config.yaml" in bundle.read("data-folder.txt").decode()
    for secret in SECRETS:
        assert secret not in everything, secret


def test_a_bundle_for_a_configuration_that_does_not_load(tmp_path):
    config = tmp_path / "config.yaml"
    config.write_text("mode: neither\napi: {token: 'a-token-that-must-not-leak'}\n", encoding="utf-8")
    target = tmp_path / "out.zip"
    names = build_bundle(str(target), str(config), check_config=lambda: 2, selftest=lambda: 0)
    assert "health.json" not in names and "config-warnings.txt" in names
    with zipfile.ZipFile(target) as bundle:
        assert "does not load" in bundle.read("config-warnings.txt").decode()
        assert "a-token-that-must-not-leak" not in bundle.read("config.redacted.yaml").decode()
    missing = build_bundle(str(tmp_path / "none.zip"), str(tmp_path / "nowhere.yaml"), check_config=lambda: 2, selftest=lambda: 0)
    assert "config.redacted.yaml" in missing


def test_the_diagnostics_command(tmp_path, capsys, monkeypatch):
    config = write(tmp_path, SECRET_CONFIG.replace("enabled: true", "enabled: false"))
    monkeypatch.setattr(cli, "data_dir", lambda: str(tmp_path))
    target = tmp_path / "report.zip"
    assert cli.main(["diagnostics", "--config", config, "--out", str(target)]) == 0
    out = capsys.readouterr().out
    assert f"diagnostics written to {target}" in out and "look through the file before you send it" in out
    with zipfile.ZipFile(target) as bundle:
        assert "config OK" in bundle.read("check-config.txt").decode()
        assert "psutil" in bundle.read("selftest.txt").decode()
        assert json.loads(bundle.read("health.json")) == {"error": "the local API is switched off (api.enabled)"}
        everything = b"\n".join(bundle.read(name) for name in bundle.namelist()).decode("utf-8", "replace")
    for secret in SECRETS:
        assert secret not in everything, secret
    assert cli.main(["diagnostics", "--config", config, "--out", str(tmp_path / "no" / "such" / "folder" / "x.zip")]) == 2


# -- the secret for offline codes ----------------------------------------------------------------------------------------------

def test_the_offline_code_command(capsys):
    from pcmole import totp

    assert cli.main(["offline-code", "--minutes", "45"]) == 0
    out = capsys.readouterr().out
    line = next(l for l in out.splitlines() if l.strip().startswith("45:"))
    secret = line.split('"')[1]
    assert len(totp.decode_secret(secret)) == 20 and f"secret={secret}" in out and "PC%20Mole:%2B45%20min" in out
    cfg = Config.from_dict({"time_limits": {"offline_codes": {45: secret}}})
    assert cfg.time_limits.offline_codes.codes == {45: secret}
    assert cli.main(["offline-code"]) == 0
    assert capsys.readouterr().out.split('"')[1] != secret            # another one every time
    assert cli.main(["offline-code", "--minutes", "0"]) == 2
    capsys.readouterr()


def test_the_help_names_the_new_commands(capsys):
    assert cli.main(["help"]) == 0
    out = capsys.readouterr().out
    for command in ("check-config [--config] [--strict]", "schema [--out PATH]", "offline-code [--minutes N]",
                    "diagnostics [--out PATH]"):
        assert command in out, command
    # what follows one of our own commands is its argument, never a service command (R4-06)
    assert set(cli.OWN_COMMANDS) >= {"schema", "offline-code", "diagnostics", "check-config"}
