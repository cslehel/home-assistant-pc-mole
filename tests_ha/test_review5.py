"""What followed the fourth review on the Home Assistant side: states that carry only what
changed, the pause that ends by itself, and repairs for what a PC reports that needs a person."""
from __future__ import annotations

import json
import os

import pytest
import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.pcmole.api import PcmoleClient
from custom_components.pcmole.const import (ATTENTION_ISSUES, DOMAIN, ISSUE_ADMIN, ISSUE_SERVICE, ISSUE_TAMPER, PC_TRIGGERS,
                                            USER_TRIGGERS, issue_id)
from custom_components.pcmole.coordinator import merge_users

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


async def setup_entry(hass: HomeAssistant, entry_data) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, unique_id="testpc", title="TestPC", data=entry_data)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def connected(client):
    client.ws.push({"type": "hello", "writable": True, "status": client.health_doc})


def copy(value):
    return json.loads(json.dumps(value))


# -- states that carry only what changed ------------------------------------------------------------------

def test_a_whole_state_replaces_and_a_partial_one_is_put_over_what_is_known():
    known = {"kevin": {"used": 1}, "anna": {"used": 2}}
    assert merge_users(known, {"users": {"kevin": {"used": 5}}}) == {"kevin": {"used": 5}}
    partial = {"partial": True, "users": {"kevin": {"used": 5}}, "users_all": ["kevin", "anna"]}
    assert merge_users(known, partial) == {"kevin": {"used": 5}, "anna": {"used": 2}}
    assert known == {"kevin": {"used": 1}, "anna": {"used": 2}}                    # what was known is not changed in place
    assert merge_users(known, {"partial": True, "users": {}, "users_all": ["anna"]}) == {"anna": {"used": 2}}
    assert merge_users(known, {"partial": True, "users": {"tom": {"used": 0}}, "users_all": ["kevin", "anna", "tom"]}) == \
        {"kevin": {"used": 1}, "anna": {"used": 2}, "tom": {"used": 0}}
    assert merge_users(known, {"partial": True, "users": {"kevin": {"used": 9}}}) == {"kevin": {"used": 9}, "anna": {"used": 2}}
    assert merge_users(known, {"partial": "yes", "users": {}}) == {}               # only a real "true" makes it partial


def test_the_connection_asks_for_changes_only():
    client = PcmoleClient(None, "192.168.1.50", 47392, "secret")
    assert client.ws_url == "ws://192.168.1.50:47392/api/ws?delta=1"


async def test_partial_states_update_the_entities_they_name(hass: HomeAssistant, fake_client, entry_data) -> None:
    await setup_entry(hass, entry_data)
    client = fake_client.instances[-1]
    coordinator = next(iter(hass.data[DOMAIN].values()))
    connected(client)
    pc, users = copy(client.pc_state), copy(client.user_state)
    users["anna"] = {"user": "anna", "name": "anna", "managed": False, "status": "active", "logged_in": True, "sessions": []}
    client.ws.push({"type": "state", "pc": pc, "users": users})
    await hass.async_block_till_done()
    assert hass.states.get("sensor.testpc_kevin_time_remaining").state == "42.4"
    assert hass.states.get("sensor.testpc_cpu_usage").state == "12.5"

    # only kevin changed: no pc part, anna is not in the message and stays as she was
    kevin = {**users["kevin"], "remaining_minutes": 30.0}
    client.ws.push({"type": "state", "partial": True, "users": {"kevin": kevin}, "users_all": ["kevin", "anna"]})
    await hass.async_block_till_done()
    assert hass.states.get("sensor.testpc_kevin_time_remaining").state == "30.0"
    assert hass.states.get("sensor.testpc_cpu_usage").state == "12.5"
    assert coordinator.users["anna"]["status"] == "active" and coordinator.ws_connected

    # nothing changed at all: the message still counts as a sign of life
    before = coordinator._last_push
    client.ws.push({"type": "state", "partial": True, "users": {}, "users_all": ["kevin", "anna"]})
    await hass.async_block_till_done()
    assert coordinator._last_push >= before and set(coordinator.users) == {"kevin", "anna"}

    # the pc part alone, and a user who is gone
    client.ws.push({"type": "state", "partial": True, "pc": {**pc, "cpu_percent": 50.0}, "users": {}, "users_all": ["kevin"]})
    await hass.async_block_till_done()
    assert hass.states.get("sensor.testpc_cpu_usage").state == "50.0" and set(coordinator.users) == {"kevin"}
    assert hass.states.get("sensor.testpc_kevin_time_remaining").state == "30.0"

    # the whole state once a minute is what it always was
    client.ws.push({"type": "state", "pc": pc, "users": {"kevin": {**kevin, "remaining_minutes": 12.0}}})
    await hass.async_block_till_done()
    assert hass.states.get("sensor.testpc_kevin_time_remaining").state == "12.0"
    assert hass.states.get("sensor.testpc_cpu_usage").state == "12.5"


# -- the pause that ends by itself ----------------------------------------------------------------------------

async def test_the_pause_action_takes_minutes_or_a_time(hass: HomeAssistant, fake_client, entry_data) -> None:
    await setup_entry(hass, entry_data)
    client = fake_client.instances[-1]
    call = hass.services.async_call
    await call(DOMAIN, "block", {"user": "kevin"}, blocking=True)
    await call(DOMAIN, "block", {"user": "kevin", "minutes": 45}, blocking=True)
    await call(DOMAIN, "block", {"user": "kevin", "until": "18:30:00", "pin": "1234"}, blocking=True)
    assert client.commands == [{"action": "block", "user": "kevin"},
                               {"action": "block", "user": "kevin", "minutes": 45.0},
                               {"action": "block", "user": "kevin", "until": "18:30:00", "pin": "1234"}]
    for bad in ({"user": "kevin", "minutes": 0}, {"user": "kevin", "minutes": 10 ** 6}, {"user": "kevin", "minutes": "soon"}):
        with pytest.raises(vol.Invalid):
            await call(DOMAIN, "block", bad, blocking=True)


def test_the_pause_action_is_described_in_every_file():
    import yaml

    with open(os.path.join(ROOT, "custom_components", "pcmole", "services.yaml"), encoding="utf-8") as fh:
        fields = yaml.safe_load(fh)["block"]["fields"]
    assert list(fields) == ["device_id", "user", "minutes", "until", "pin"] and "time" in fields["until"]["selector"]
    for name in ("strings.json", os.path.join("translations", "en.json")):
        with open(os.path.join(ROOT, "custom_components", "pcmole", name), encoding="utf-8") as fh:
            described = json.load(fh)["services"]["block"]["fields"]
        assert set(described) == set(fields) and "ends" in described["until"]["description"]


# -- repairs for what needs a person ------------------------------------------------------------------------------

def issue(hass, kind, entry):
    return ir.async_get(hass).async_get_issue(DOMAIN, issue_id(kind, entry.entry_id))


async def test_a_service_problem_is_a_repair_until_it_is_over(hass: HomeAssistant, fake_client, entry_data) -> None:
    entry = await setup_entry(hass, entry_data)
    client = fake_client.instances[-1]
    connected(client)
    pc, users = copy(client.pc_state), copy(client.user_state)
    client.ws.push({"type": "state", "pc": pc, "users": users})
    await hass.async_block_till_done()
    assert all(issue(hass, kind, entry) is None for kind in ATTENTION_ISSUES)

    broken = {**pc, "degraded": True, "config_problem": "C:\\ProgramData\\PC Mole\\config.yaml could not be loaded (mode must be parental "
                                                        "or workplace); the configuration from before stays in force",
              "health": {"database": "ok", "failing_steps": {}, "not_started": {}}}
    client.ws.push({"type": "state", "pc": broken, "users": users})
    await hass.async_block_till_done()
    found = issue(hass, ISSUE_SERVICE, entry)
    assert found is not None and found.severity == ir.IssueSeverity.ERROR and found.is_fixable is False
    assert found.translation_key == "service_problem" and found.translation_placeholders["name"] == "TestPC"
    assert "could not be loaded" in found.translation_placeholders["reason"]

    # another reason: the repair says the new one
    other = {**pc, "degraded": True, "config_problem": None,
             "health": {"database": "cannot be opened (unable to open database file): running from memory",
                        "failing_steps": {"rules": "KeyError: 'x'"}, "not_started": {"local API": "port in use"}}}
    client.ws.push({"type": "state", "pc": other, "users": users})
    await hass.async_block_till_done()
    reason = issue(hass, ISSUE_SERVICE, entry).translation_placeholders["reason"]
    assert reason == ("the database cannot be opened (unable to open database file): running from memory; "
                      "rules fails; local API could not start")

    client.ws.push({"type": "state", "pc": pc, "users": users})
    await hass.async_block_till_done()
    assert issue(hass, ISSUE_SERVICE, entry) is None


async def test_an_administrator_and_tampering_are_repairs(hass: HomeAssistant, fake_client, entry_data) -> None:
    entry = await setup_entry(hass, entry_data)
    client = fake_client.instances[-1]
    connected(client)
    pc, users = copy(client.pc_state), copy(client.user_state)
    flagged = copy(users)
    flagged["kevin"].update(tamper=True, tamper_reason="agent_killed", name="Kevin")
    admin = {**pc, "admin_account": True, "admin_account_details": {"accounts": ["kevin", "anna"], "checked": "2026-12-14T15:00:00"}}
    client.ws.push({"type": "state", "pc": admin, "users": flagged})
    await hass.async_block_till_done()
    accounts = issue(hass, ISSUE_ADMIN, entry)
    assert accounts.severity == ir.IssueSeverity.WARNING and accounts.translation_placeholders == {"name": "TestPC", "accounts": "kevin, anna"}
    tamper = issue(hass, ISSUE_TAMPER, entry)
    assert tamper.translation_placeholders == {"name": "TestPC", "users": "Kevin (agent_killed)"}
    assert issue(hass, ISSUE_SERVICE, entry) is None

    # raised once, not again with every state
    registry = ir.async_get(hass)
    created = tamper.created
    client.ws.push({"type": "state", "pc": admin, "users": flagged})
    await hass.async_block_till_done()
    assert registry.async_get_issue(DOMAIN, issue_id(ISSUE_TAMPER, entry.entry_id)).created == created

    # a parent cleared the warning, the account was made a standard one
    client.ws.push({"type": "state", "pc": {**pc, "admin_account": False, "admin_account_details": {"accounts": []}}, "users": users})
    await hass.async_block_till_done()
    assert issue(hass, ISSUE_ADMIN, entry) is None and issue(hass, ISSUE_TAMPER, entry) is None


async def test_a_partial_state_keeps_and_clears_them_too(hass: HomeAssistant, fake_client, entry_data) -> None:
    entry = await setup_entry(hass, entry_data)
    client = fake_client.instances[-1]
    connected(client)
    pc, users = copy(client.pc_state), copy(client.user_state)
    flagged = copy(users)
    flagged["kevin"].update(tamper=True, tamper_reason="clock_changed")
    client.ws.push({"type": "state", "pc": pc, "users": flagged})
    await hass.async_block_till_done()
    assert issue(hass, ISSUE_TAMPER, entry) is not None
    client.ws.push({"type": "state", "partial": True, "users": {}, "users_all": ["kevin"]})       # nothing changed
    await hass.async_block_till_done()
    assert issue(hass, ISSUE_TAMPER, entry) is not None
    client.ws.push({"type": "state", "partial": True, "users": {"kevin": users["kevin"]}, "users_all": ["kevin"]})
    await hass.async_block_till_done()
    assert issue(hass, ISSUE_TAMPER, entry) is None


async def test_deleting_the_pc_takes_its_repairs_along(hass: HomeAssistant, fake_client, entry_data) -> None:
    entry = await setup_entry(hass, entry_data)
    client = fake_client.instances[-1]
    connected(client)
    pc, users = copy(client.pc_state), copy(client.user_state)
    client.ws.push({"type": "state", "pc": {**pc, "degraded": True, "health": {}}, "users": users})
    await hass.async_block_till_done()
    assert issue(hass, ISSUE_SERVICE, entry).translation_placeholders["reason"] == "see the service's log"
    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert all(ir.async_get(hass).async_get_issue(DOMAIN, issue_id(kind, entry.entry_id)) is None for kind in ATTENTION_ISSUES)


def test_the_repairs_and_the_new_triggers_have_their_texts():
    for name in ("strings.json", os.path.join("translations", "en.json")):
        with open(os.path.join(ROOT, "custom_components", "pcmole", name), encoding="utf-8") as fh:
            texts = json.load(fh)
        for kind, placeholders in ((ISSUE_SERVICE, ("{name}", "{reason}")), (ISSUE_ADMIN, ("{name}", "{accounts}")),
                                   (ISSUE_TAMPER, ("{name}", "{users}"))):
            entry = texts["issues"][kind]
            assert entry["title"] and all(p in entry["description"] for p in placeholders), kind
            assert "fix_flow" not in entry                           # nothing to fix from Home Assistant: what to do is said
        triggers = texts["device_automation"]["trigger_type"]
        for kind in ("blocklist_changed", "rules_changed", "agent_required", "offline_code_used", "offline_code_refused",
                     "pcmole_update_available"):
            assert kind in triggers and kind in (*USER_TRIGGERS, *PC_TRIGGERS), kind
