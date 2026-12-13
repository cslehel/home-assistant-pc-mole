"""The sign-in hours on the Home Assistant side: a "sign-in from" and a "sign-out at" time entity
per limited user (today's start and end; setting one sets every day's on the PC), and the
``pcmole.set_sign_in_hours`` action (both ends, or neither for the PC's configured hours)."""
from __future__ import annotations

import json
from datetime import time

import pytest
import voluptuous as vol
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.pcmole.const import DOMAIN, PLATFORMS
from custom_components.pcmole.time import parse_time

from conftest import make_catalog
from test_rollup import add_pc, rollup_device, several_pcs

START, END = "time.testpc_kevin_sign_in_from", "time.testpc_kevin_sign_out_at"


async def setup_entry(hass: HomeAssistant, entry_data) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, unique_id="testpc", title="TestPC", data=entry_data)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _time(key: str, name: str, **spec) -> dict:
    return {"unique_id": f"pcmole_testpc_user_kevin_{key}", "key": f"user_kevin_{key}", "platform": "time",
            "name": f"kevin {name}", "value": key, "category": "config", "command": f"user_kevin_{key}",
            "source": "user", "user": "kevin", **spec}


async def with_sign_in_hours(hass: HomeAssistant, fake_client, entry_data, start, end):
    await setup_entry(hass, entry_data)
    client = fake_client.instances[-1]
    catalog = make_catalog()
    catalog["entities"] += [
        _time("sign_in_from", "sign-in from", icon="mdi:clock-start"),
        _time("sign_out_at", "sign-out at", icon="mdi:clock-end", attributes="sign_in_details",
              unrecorded_attributes=["remaining_minutes", "within"]),
    ]
    users = json.loads(json.dumps(client.user_state))
    users["kevin"].update(sign_in_from=start, sign_out_at=end, sign_in_details={
        "today": f"{start}-{end}" if start else None, "within": True, "remaining_minutes": 42, "source": "config",
        "schedule": {"mon": f"{start}-{end}" if start else "any"}})
    client.ws.push({"type": "hello", "writable": True, "status": client.health_doc})
    client.ws.push({"type": "entities", **catalog})
    client.ws.push({"type": "state", "pc": client.pc_state, "users": users})
    await hass.async_block_till_done()
    return client, users


def test_the_time_platform_is_set_up():
    assert Platform.TIME in PLATFORMS


@pytest.mark.parametrize(("raw", "value"), [
    ("07:30", time(7, 30)), ("07:30:00", time(7, 30)), ("00:00", time(0, 0)), (" 20:05 ", time(20, 5)),
    (time(6, 15), time(6, 15)), (None, None), ("", None), ("soon", None), ("25:00", None), (720, None),
])
def test_what_the_pc_sends_as_a_time(raw, value):
    assert parse_time(raw) == value


async def test_the_entities_show_and_set_the_sign_in_hours(hass: HomeAssistant, fake_client, entry_data) -> None:
    client, users = await with_sign_in_hours(hass, fake_client, entry_data, "07:00", "20:00")
    assert hass.states.get(START).state == "07:00:00"
    end = hass.states.get(END)
    assert end.state == "20:00:00" and end.attributes["source"] == "config" and end.attributes["today"] == "07:00-20:00"
    await hass.services.async_call("time", "set_value", {"entity_id": START, "time": "06:30:00"}, blocking=True)
    assert client.commands[-1] == {"action": "set", "entity": "user_kevin_sign_in_from", "value": "06:30:00"}
    assert hass.states.get(START).state == "06:30:00"          # shown until the PC's next state
    users["kevin"].update(sign_in_from="06:30")
    client.ws.push({"type": "state", "pc": client.pc_state, "users": users})
    await hass.async_block_till_done()
    assert hass.states.get(START).state == "06:30:00"
    await hass.services.async_call("time", "set_value", {"entity_id": END, "time": "21:15"}, blocking=True)
    assert client.commands[-1] == {"action": "set", "entity": "user_kevin_sign_out_at", "value": "21:15:00"}


async def test_without_sign_in_hours_the_entities_are_unknown(hass: HomeAssistant, fake_client, entry_data) -> None:
    client, _users = await with_sign_in_hours(hass, fake_client, entry_data, None, None)
    assert hass.states.get(START).state == "unknown" and hass.states.get(END).state == "unknown"
    await hass.services.async_call("time", "set_value", {"entity_id": END, "time": "20:00:00"}, blocking=True)
    assert client.commands[-1]["value"] == "20:00:00"


async def test_a_refusal_is_shown_and_the_value_stays(hass: HomeAssistant, fake_client, entry_data) -> None:
    client, _users = await with_sign_in_hours(hass, fake_client, entry_data, "07:00", "20:00")
    client.refuse = "parent pin required"
    with pytest.raises(HomeAssistantError, match="parent pin required"):
        await hass.services.async_call("time", "set_value", {"entity_id": END, "time": "23:00:00"}, blocking=True)
    assert hass.states.get(END).state == "20:00:00"


async def test_the_set_sign_in_hours_action(hass: HomeAssistant, fake_client, entry_data) -> None:
    await setup_entry(hass, entry_data)
    client = fake_client.instances[-1]
    call = hass.services.async_call
    await call(DOMAIN, "set_sign_in_hours", {"user": "kevin", "start": "07:00:00", "end": "20:00:00", "pin": "1234"},
               blocking=True)
    await call(DOMAIN, "set_sign_in_hours", {"user": "kevin", "start": "16:00", "end": "01:00"}, blocking=True)
    await call(DOMAIN, "set_sign_in_hours", {"user": "kevin"}, blocking=True)     # back to the PC's configuration
    assert client.commands == [
        {"action": "set_sign_in_hours", "user": "kevin", "hours": "07:00-20:00", "pin": "1234"},
        {"action": "set_sign_in_hours", "user": "kevin", "hours": "16:00-01:00"},
        {"action": "set_sign_in_hours", "user": "kevin"},
    ]
    for half in ({"start": "07:00:00"}, {"end": "20:00:00"}):     # one end alone is no sign-in hours
        with pytest.raises(vol.Invalid):
            await call(DOMAIN, "set_sign_in_hours", {"user": "kevin", **half}, blocking=True)
    with pytest.raises(vol.Invalid):
        await call(DOMAIN, "set_sign_in_hours", {"user": "kevin", "start": "soon", "end": "20:00"}, blocking=True)
    with pytest.raises(vol.Invalid):
        await call(DOMAIN, "set_sign_in_hours", {"start": "07:00", "end": "20:00"}, blocking=True)   # no user
    assert len(client.commands) == 3


async def test_the_action_goes_to_every_pc_through_the_all_pcs_device(hass: HomeAssistant, fake_client, entry_data) -> None:
    with several_pcs(fake_client):
        await add_pc(hass, "192.168.1.50")
        await add_pc(hass, "192.168.1.51")
        rollup = rollup_device(hass)
        await hass.services.async_call(DOMAIN, "set_sign_in_hours", {"device_id": rollup.id, "user": "kevin",
                                                                     "start": "07:00", "end": "20:00"}, blocking=True)
        assert [c.commands[-1] for c in fake_client.instances] == [
            {"action": "set_sign_in_hours", "user": "kevin", "hours": "07:00-20:00"}] * 2
