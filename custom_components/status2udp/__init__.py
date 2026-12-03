"""Status2UDP: send Home Assistant states via UDP to a Loxone Miniserver."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .bridge import Status2UdpBridge, last_sent_store
from .const import DOMAIN
from .download import LoxoneTemplateView
from .services import async_setup_services

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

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
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: Status2UdpConfigEntry) -> bool:
    """Unload a config entry."""
    await entry.runtime_data.async_stop()
    return True


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Delete the stored last values when the entry is removed."""
    await last_sent_store(hass, entry.entry_id).async_remove()


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload when options (entities / Miniserver settings) change."""
    await hass.config_entries.async_reload(entry.entry_id)
