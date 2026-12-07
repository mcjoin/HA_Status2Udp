"""Number per forwarded entity: periodic resend interval (0 = off)."""

from __future__ import annotations

from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import Status2UdpConfigEntry
from .entity import Status2UdpEntity

MAX_INTERVAL = 86400  # seconds


async def async_setup_entry(
    hass: HomeAssistant,
    entry: Status2UdpConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    bridge = entry.runtime_data
    async_add_entities(
        Status2UdpIntervalNumber(entry, bridge, entity_id) for entity_id in bridge.entities
    )


class Status2UdpIntervalNumber(Status2UdpEntity, NumberEntity):
    """Resend the value every N seconds, even if unchanged. 0 = only changes."""

    _kind = "interval"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_device_class = NumberDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS
    _attr_native_min_value = 0
    _attr_native_max_value = MAX_INTERVAL
    _attr_native_step = 1
    _attr_mode = NumberMode.BOX

    @property
    def native_value(self) -> int:
        return self.bridge.settings[self.source_entity_id].interval

    async def async_set_native_value(self, value: float) -> None:
        self.bridge.async_set_interval(self.source_entity_id, int(value))
        self.async_write_ha_state()
