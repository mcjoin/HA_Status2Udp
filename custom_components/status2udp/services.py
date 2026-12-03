"""Actions to send computed values (without an entity) to a Loxone Miniserver."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import voluptuous as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv

from .const import DOMAIN

if TYPE_CHECKING:
    from .bridge import Status2UdpBridge

ATTR_CONFIG_ENTRY_ID = "config_entry_id"
ATTR_NAME = "name"
ATTR_STATE = "state"
ATTR_VALUE = "value"
ATTR_DURATION = "duration"

SERVICE_SEND_SWITCH = "send_switch"
SERVICE_SEND_PULSE = "send_pulse"
SERVICE_SEND_VALUE = "send_value"

DEFAULT_PULSE_DURATION = 500  # ms
MAX_PULSE_DURATION = 600_000  # ms


def _key(value: str) -> str:
    """Name used in the packet: PREFIX + name + "=" + value."""
    value = cv.string(value).strip()
    if not value:
        raise vol.Invalid("name must not be empty")
    if "=" in value or "\\" in value or any(c.isspace() for c in value):
        raise vol.Invalid("name must not contain '=', '\\' or whitespace")
    return value


def _value(value: object) -> str:
    value = cv.string(value)
    if "\n" in value or "\r" in value:
        raise vol.Invalid("value must not contain line breaks")
    return value


_BASE = {
    vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
    vol.Required(ATTR_NAME): _key,
}

SEND_SWITCH_SCHEMA = vol.Schema({**_BASE, vol.Required(ATTR_STATE): cv.boolean})
SEND_PULSE_SCHEMA = vol.Schema(
    {
        **_BASE,
        vol.Optional(ATTR_DURATION, default=DEFAULT_PULSE_DURATION): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=MAX_PULSE_DURATION)
        ),
    }
)
SEND_VALUE_SCHEMA = vol.Schema({**_BASE, vol.Required(ATTR_VALUE): _value})


def _get_bridge(hass: HomeAssistant, call: ServiceCall) -> Status2UdpBridge:
    """Resolve the Miniserver: given config entry, or the only loaded one."""
    entry_id = call.data.get(ATTR_CONFIG_ENTRY_ID)
    if entry_id:
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.domain != DOMAIN:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="entry_not_found",
                translation_placeholders={"entry_id": entry_id},
            )
        if entry.state is not ConfigEntryState.LOADED:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="entry_not_loaded",
                translation_placeholders={"title": entry.title},
            )
        return entry.runtime_data

    loaded = hass.config_entries.async_loaded_entries(DOMAIN)
    if len(loaded) == 1:
        return loaded[0].runtime_data
    raise ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key="no_entry" if not loaded else "entry_required",
    )


def _send(bridge: Status2UdpBridge, name: str, value: str) -> None:
    if not bridge.send_raw(name, value):
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="send_failed",
            translation_placeholders={"host": bridge.host, "port": str(bridge.port)},
        )


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions of the integration."""

    async def send_switch(call: ServiceCall) -> None:
        bridge = _get_bridge(hass, call)
        _send(bridge, call.data[ATTR_NAME], "1" if call.data[ATTR_STATE] else "0")

    async def send_pulse(call: ServiceCall) -> None:
        bridge = _get_bridge(hass, call)
        name = call.data[ATTR_NAME]
        _send(bridge, name, "1")
        try:
            await asyncio.sleep(call.data[ATTR_DURATION] / 1000)
        except asyncio.CancelledError:
            # Release the pulse even if the automation is stopped while waiting.
            bridge.send_raw(name, "0")
            raise
        _send(bridge, name, "0")

    async def send_value(call: ServiceCall) -> None:
        bridge = _get_bridge(hass, call)
        _send(bridge, call.data[ATTR_NAME], call.data[ATTR_VALUE])

    hass.services.async_register(
        DOMAIN, SERVICE_SEND_SWITCH, send_switch, schema=SEND_SWITCH_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_SEND_PULSE, send_pulse, schema=SEND_PULSE_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_SEND_VALUE, send_value, schema=SEND_VALUE_SCHEMA
    )
