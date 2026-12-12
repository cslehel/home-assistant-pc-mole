"""A PC that still runs PC Link (what PC Mole was called before 0.7.0) is not set up: its
entities carry other unique ids, and taken as they are they would all be made a second time."""
from __future__ import annotations

import json

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.pcmole.api import PcmoleOutdatedError, from_pc_link

from conftest import make_catalog
from test_api import _client, _Response
from test_entities import setup_entry


def pc_link_catalog() -> dict:
    """The catalog as PC Link 0.6.x sent it."""
    return json.loads(json.dumps(make_catalog()).replace("pcmole_", "pclink_"))


def test_a_pc_link_catalog_is_recognised() -> None:
    assert from_pc_link(pc_link_catalog())
    assert not from_pc_link(make_catalog())
    assert not from_pc_link({"entities": []}) and not from_pc_link({}) and not from_pc_link(None)
    assert not from_pc_link({"entities": [{"key": "pclink_update"}, "pclink_", {"unique_id": None}]})


async def test_the_client_reports_pc_link_as_outdated() -> None:
    client, _ = _client({"/api/entities": _Response(200, json.dumps(pc_link_catalog()).encode())})
    with pytest.raises(PcmoleOutdatedError, match="PC Link"):
        await client.entities()
    client, _ = _client({"/api/entities": _Response(200, json.dumps(make_catalog()).encode())})
    assert (await client.entities())["entities"]


async def test_a_pushed_pc_link_catalog_changes_nothing(hass: HomeAssistant, fake_client, entry_data) -> None:
    entry = await setup_entry(hass, entry_data)
    registry = er.async_get(hass)
    before = sorted(e.unique_id for e in er.async_entries_for_config_entry(registry, entry.entry_id))
    assert before and all(not uid.startswith("pclink_") for uid in before)
    ws = fake_client.instances[-1].ws
    ws.push({"type": "entities", **pc_link_catalog()})
    await hass.async_block_till_done()
    assert sorted(e.unique_id for e in er.async_entries_for_config_entry(registry, entry.entry_id)) == before
    assert hass.states.get("sensor.testpc_cpu_usage") is not None
