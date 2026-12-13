"""Times of day (a user's sign-in hours: sign-in from, sign-out at)."""
from __future__ import annotations

from datetime import time
from typing import Optional

from homeassistant.components.time import TimeEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .entity import PcmoleEntity, async_setup_platform_entities


def parse_time(raw: object) -> Optional[time]:
    """``"07:30"`` (or ``"07:30:00"``) as the PC sends it -> 07:30; anything else (None: not set) -> None."""
    if isinstance(raw, time):
        return raw
    if not isinstance(raw, str):
        return None
    try:
        return time.fromisoformat(raw.strip())
    except ValueError:
        return None


class PcmoleTime(PcmoleEntity, TimeEntity):
    @property
    def native_value(self) -> Optional[time]:
        return parse_time(self.value)

    async def async_set_value(self, value: time) -> None:
        await self.async_send(value.strftime("%H:%M:%S"), shown=value.strftime("%H:%M"))


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    async_setup_platform_entities(hass, entry, async_add_entities, "time", PcmoleTime)
