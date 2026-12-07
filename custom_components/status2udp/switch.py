"""Switch per forwarded entity: turn sending on or off."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import Status2UdpConfigEntry
from .entity import Status2UdpEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: Status2UdpConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    bridge = entry.runtime_data
    async_add_entities(
        Status2UdpEnabledSwitch(entry, bridge, entity_id) for entity_id in bridge.entities
    )


class Status2UdpEnabledSwitch(Status2UdpEntity, SwitchEntity):
    """On: changes of the entity are sent to Loxone."""

    _kind = "enabled"
    _attr_entity_category = EntityCategory.CONFIG

    @property
    def is_on(self) -> bool:
        return self.bridge.settings[self.source_entity_id].enabled

    async def async_turn_on(self, **kwargs: Any) -> None:
        self.bridge.async_set_enabled(self.source_entity_id, True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        self.bridge.async_set_enabled(self.source_entity_id, False)
        self.async_write_ha_state()
