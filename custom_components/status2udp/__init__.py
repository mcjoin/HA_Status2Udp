"""Status2UDP: send Home Assistant states via UDP to a Loxone Miniserver."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv, entity_registry as er
from homeassistant.helpers.typing import ConfigType

from .bridge import Status2UdpBridge, last_sent_store
from .const import DOMAIN
from .download import LoxoneTemplateView
from .entity import source_from_unique_id
from .services import async_setup_services

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

PLATFORMS = [Platform.BUTTON, Platform.NUMBER, Platform.SWITCH]

type Status2UdpConfigEntry = ConfigEntry[Status2UdpBridge]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the template download view and the actions once."""
    hass.http.register_view(LoxoneTemplateView())
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: Status2UdpConfigEntry) -> bool:
    """Set up a Miniserver connection from a config entry."""
    bridge = Status2UdpBridge(hass, entry.entry_id, dict(entry.options))
    try:
        await bridge.async_start()
    except OSError as err:
        await bridge.async_stop()
        raise ConfigEntryNotReady(
            f"Cannot open UDP socket to {bridge.host}:{bridge.port}: {err}"
        ) from err

    entry.runtime_data = bridge
    _async_remove_stale_entities(hass, entry, bridge.entities)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


def _async_remove_stale_entities(
    hass: HomeAssistant, entry: ConfigEntry, entities: list[str]
) -> None:
    """Remove control entities of entities that are no longer forwarded."""
    registry = er.async_get(hass)
    for reg_entry in er.async_entries_for_config_entry(registry, entry.entry_id):
        if source_from_unique_id(reg_entry.unique_id) not in entities:
            registry.async_remove(reg_entry.entity_id)


async def async_unload_entry(hass: HomeAssistant, entry: Status2UdpConfigEntry) -> bool:
    """Unload a config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.async_stop()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Delete the stored last values when the entry is removed."""
    await last_sent_store(hass, entry.entry_id).async_remove()


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload when options (entities / Miniserver settings) change."""
    await hass.config_entries.async_reload(entry.entry_id)
