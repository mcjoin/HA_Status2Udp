"""Base entity: one control entity per forwarded entity and kind."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, split_entity_id
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity

from .bridge import Status2UdpBridge
from .const import DOMAIN


def unique_id(entry_id: str, source_entity_id: str, kind: str) -> str:
    """Unique ID of a control entity; parsed back by source_from_unique_id."""
    return f"{entry_id}|{source_entity_id}|{kind}"


def source_from_unique_id(value: str) -> str | None:
    """Forwarded entity_id a control entity belongs to, if the ID is ours."""
    parts = value.split("|")
    return parts[1] if len(parts) == 3 else None


def source_name(hass: HomeAssistant, entity_id: str) -> str:
    """Friendly name of the forwarded entity, falling back to its object id."""
    state = hass.states.get(entity_id)
    if state is not None and state.name:
        return state.name
    return split_entity_id(entity_id)[1]


class Status2UdpEntity(Entity):
    """Control entity for one forwarded entity, grouped on the Miniserver device."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _kind: str

    def __init__(
        self, entry: ConfigEntry, bridge: Status2UdpBridge, source_entity_id: str
    ) -> None:
        self.bridge = bridge
        self.source_entity_id = source_entity_id
        self._attr_unique_id = unique_id(entry.entry_id, source_entity_id, self._kind)
        self._attr_translation_key = self._kind
        self._attr_translation_placeholders = {
            "entity": source_name(bridge.hass, source_entity_id)
        }
        self._attr_extra_state_attributes = {"source_entity_id": source_entity_id}
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Loxone",
            model="Miniserver (UDP)",
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=f"http://{bridge.host}",
        )
