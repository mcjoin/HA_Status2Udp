"""Button per forwarded entity: send the current state now."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import Status2UdpConfigEntry
from .const import DOMAIN
from .entity import Status2UdpEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: Status2UdpConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    bridge = entry.runtime_data
    async_add_entities(
        Status2UdpSendButton(entry, bridge, entity_id) for entity_id in bridge.entities
    )


class Status2UdpSendButton(Status2UdpEntity, ButtonEntity):
    """Send the current value, even if unchanged or sending is switched off."""

    _kind = "send"

    async def async_press(self) -> None:
        if self.bridge.current_value(self.source_entity_id) is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="no_value",
                translation_placeholders={"entity_id": self.source_entity_id},
            )
        if not self.bridge.async_send_entity(self.source_entity_id, force=True):
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="send_failed",
                translation_placeholders={
                    "host": self.bridge.host,
                    "port": str(self.bridge.port),
                },
            )
