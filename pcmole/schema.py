"""A JSON Schema for config.yaml, made from what the configuration reader itself knows.

With the ``yaml-language-server`` comment at the top of the configuration an editor
completes setting names and underlines a misspelt one while it is typed - the same
mistake ``check-config`` reports after the fact.  The names come from the dataclasses
of ``pcmole/config.py`` and its lists of settings (``TOP_LEVEL_KEYS``, ``USER_KEYS``,
``RULE_KEYS``), so the schema cannot fall behind the reader: ``config.schema.json`` in
the repository is this module's output, and a test holds the two against each other.

Values are described loosely on purpose.  Many settings take more than one form (a
limit is a number, ``"2h"``, ``unlimited`` or a mapping per day), and the reader is the
judge of those; the schema is about names, and about the handful of settings that
only take one of a few words.
"""
from __future__ import annotations

from dataclasses import MISSING, fields, is_dataclass
from typing import Any

from . import config as c
from .messages import EN, languages

SCHEMA_ID = "https://raw.githubusercontent.com/cslehel/home-assistant-pc-mole/main/config.schema.json"

# settings that take one of a few words: (section, name) -> the words
ENUMS: dict[tuple[str, str], list[Any]] = {
    ("time_limits", "block_method"): ["logon_hours", "disable_account", "logoff_only"],
    ("activity", "url_method"): ["uia", "title", "off"],
    ("activity", "group_sites_by"): ["registrable", "host"],
    ("multiseat", "mode"): ["auto", "aster", "hydra", "off"],
    ("multiseat", "lock_fallback"): ["logoff", "none"],
    ("agent", "required"): ["off", "lock", "logoff", False],   # (an unquoted off is YAML's false)
    ("hardware_sensors", "backend"): ["auto", "lhm", "lhm_http", "none"],
    ("screenshots", "format"): ["jpeg", "png"],
    ("user", "action"): ["logoff", "lock", "shutdown"],
    ("rule", "action"): ["close", "warn"],
    ("focus", "action"): ["close", "warn"],
    ("command", "run_as"): ["system", "user"],
}
# fields a dataclass has for the program's own use, not for the file
INTERNAL = {"WorkplaceConfig": {"work_windows"}}


def _of_default(default: Any) -> dict[str, Any]:
    """The loosest schema a value of the kind of ``default`` satisfies (YAML's yes / "5" / 5.0
    are all read, so a number may be written as text and the like)."""
    if isinstance(default, bool):
        return {"type": ["boolean", "string"]}
    if isinstance(default, (int, float)):
        return {"type": ["number", "string"]}
    if isinstance(default, str):
        return {"type": ["string", "number", "boolean", "null"]}
    if isinstance(default, list):
        return {"type": ["array", "string", "number"]}
    if isinstance(default, dict):
        return {"type": "object"}
    return {}


def _section(cls: Any, where: str, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    properties: dict[str, Any] = {}
    for f in fields(cls):
        if f.name in INTERNAL.get(cls.__name__, ()):
            continue
        default = f.default if f.default is not MISSING else (f.default_factory() if f.default_factory is not MISSING else None)
        if is_dataclass(default):
            continue   # (given its own schema by the caller, in ``extra``)
        prop = _of_default(default)
        words = ENUMS.get((where, f.name))
        if words:
            prop = {"enum": words}
        properties[f.name] = prop
    properties.update(extra or {})
    # (a section whose settings are all commented out is read as nothing at all: null)
    return {"type": ["object", "null"], "properties": dict(sorted(properties.items())), "additionalProperties": False}


def _names(keys: Any, where: str, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    """An object whose settings are a list of names the reader goes through one by one."""
    properties: dict[str, Any] = {}
    for name in sorted(keys):
        words = ENUMS.get((where, name))
        properties[name] = {"enum": words} if words else {}
    properties.update(extra or {})
    return {"type": "object", "properties": properties, "additionalProperties": False}


def _list_or_mapping(item: dict[str, Any]) -> dict[str, Any]:
    """Written as a list of entries, or as a mapping of name to entry (both are read)."""
    return {"anyOf": [{"type": "array", "items": {"anyOf": [item, {"type": "string"}]}},
                      {"type": "object", "additionalProperties": {"anyOf": [item, {"type": ["string", "number", "null"]}]}}]}


def build_schema() -> dict[str, Any]:
    rule = _names(c.RULE_KEYS, "rule")
    rules = _list_or_mapping({"$ref": "#/definitions/rule"})
    focus = _section(c.FocusConfig, "focus", {"schedule": {}})   # (hours as text, or a mapping per day)
    breaks = {"anyOf": [_section(c.BreakConfig, "breaks"), {"type": ["boolean", "number"]}]}
    reward = _section(c.RewardConfig, "reward")
    profile = _names(c.PROFILE_KEYS, "profile")
    profile_schedule = {"type": "object", "additionalProperties": {"type": ["array", "string"]}}
    user = _names(c.USER_KEYS, "user", {
        "rules": rules,
        "focus": {"anyOf": [{"$ref": "#/definitions/focus"}, {"type": "array"}]},
        "breaks": breaks,
        "rewards": _list_or_mapping({"$ref": "#/definitions/reward"}),
        "profiles": {"type": "object", "additionalProperties": {"$ref": "#/definitions/profile"}},
        "profile_schedule": profile_schedule,
    })
    default_policy = {"$ref": "#/definitions/user"}
    offline_codes = {"type": "object", "properties": {"codes": {"type": "object"}, "valid_seconds": {"type": "number"}},
                     "additionalProperties": {"type": "string"}}
    time_limits = _section(c.TimeLimitsConfig, "time_limits", {
        "users": {"anyOf": [{"type": "array", "items": {"anyOf": [{"$ref": "#/definitions/user"}, {"type": "string"}]}},
                            {"type": "object", "additionalProperties": {"anyOf": [{"$ref": "#/definitions/user"},
                                                                                  {"type": "null"}]}}]},
        "default_policy": default_policy,
        "rules": rules,
        "rewards": _list_or_mapping({"$ref": "#/definitions/reward"}),
        "breaks": breaks,
        "time_requests": {"anyOf": [_section(c.TimeRequestsConfig, "time_requests"), {"type": "boolean"}]},
        "profiles": {"type": "object", "additionalProperties": {"$ref": "#/definitions/profile"}},
        "profile_schedule": profile_schedule,
        "offline_codes": offline_codes,
    })
    command = _section(c.CustomCommand, "command")
    app = _section(c.AppLauncher, "app")
    sections = {
        "device": _section(c.DeviceConfig, "device"), "telemetry": _section(c.TelemetryConfig, "telemetry"),
        "hardware_sensors": _section(c.HardwareSensorsConfig, "hardware_sensors"),
        "time_limits": time_limits, "activity": _section(c.ActivityConfig, "activity"),
        "agent": _section(c.AgentConfig, "agent"), "multiseat": _section(c.MultiseatConfig, "multiseat"),
        "storage": _section(c.StorageConfig, "storage"), "logging": _section(c.LoggingConfig, "logging"),
        "power": _section(c.PowerConfig, "power"), "windows_update": _section(c.WindowsUpdateConfig, "windows_update"),
        "screenshots": _section(c.ScreenshotsConfig, "screenshots"), "updates": _section(c.UpdatesConfig, "updates"),
        "api": _section(c.ApiConfig, "api"), "fleet": _section(c.FleetConfig, "fleet"),
        "commands": _list_or_mapping(command), "apps": _list_or_mapping(app),
        "mode": {"enum": list(c.MODES)},
        "workplace": _section(c.WorkplaceConfig, "workplace"),
        "language": {"enum": languages()},
        "messages": {"type": "object", "properties": {name: {"type": "string"} for name in sorted(EN)},
                     "additionalProperties": False},
    }
    missing = set(c.TOP_LEVEL_KEYS) - set(sections)
    if missing:   # a section the reader knows and this module does not: fail loudly, not silently
        raise RuntimeError(f"schema.py does not describe: {', '.join(sorted(missing))}")
    return {
        "$schema": "http://json-schema.org/draft-07/schema#",
        "$id": SCHEMA_ID,
        "title": "PC Mole configuration (config.yaml)",
        "description": "Generated by 'pcmole schema' from the settings the configuration reader knows. "
                       "It is about names: what a value may be is decided by 'pcmole check-config'.",
        "type": "object",
        "properties": dict(sorted(sections.items())),
        "additionalProperties": False,
        "definitions": {"rule": rule, "focus": focus, "reward": reward, "profile": profile, "user": user},
    }


def schema_text() -> str:
    import json

    return json.dumps(build_schema(), indent=2, sort_keys=False) + "\n"
