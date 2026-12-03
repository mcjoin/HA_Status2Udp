"""Forwards state changes of selected entities via UDP to a Loxone Miniserver."""

from __future__ import annotations

import asyncio
from datetime import timedelta
import logging
from typing import Any

from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store

from .const import (
    BULK_SEND_DELAY,
    CONF_ENTITIES,
    CONF_PREFIX,
    CONF_REFRESH_INTERVAL,
    DEFAULT_PORT,
    DEFAULT_PREFIX,
    DEFAULT_REFRESH_INTERVAL,
    DOMAIN,
)
from .values import build_message, state_to_value

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1
SAVE_DELAY = 10  # seconds


def last_sent_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    """Storage holding the last value sent per entity."""
    return Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}.last_sent")


class _UdpProtocol(asyncio.DatagramProtocol):
    """Send-only protocol; only logs errors (e.g. ICMP port unreachable)."""

    def error_received(self, exc: Exception) -> None:
        _LOGGER.debug("UDP error: %s", exc)


class Status2UdpBridge:
    """Listens for state changes and sends changed values as UDP packets."""

    def __init__(self, hass: HomeAssistant, entry_id: str, options: dict[str, Any]) -> None:
        self.hass = hass
        self.host: str = options[CONF_HOST]
        self.port: int = int(options.get(CONF_PORT, DEFAULT_PORT))
        self.prefix: str = options.get(CONF_PREFIX, DEFAULT_PREFIX)
        self.entities: list[str] = list(options.get(CONF_ENTITIES, []))
        self.refresh_interval = int(
            options.get(CONF_REFRESH_INTERVAL, DEFAULT_REFRESH_INTERVAL)
        )
        self._transport: asyncio.DatagramTransport | None = None
        self._unsubs: list[Any] = []
        self._store = last_sent_store(hass, entry_id)
        # Values were sent to this target; another Miniserver/prefix starts empty.
        self._target = f"{self.host}:{self.port}:{self.prefix}"
        self._last_sent: dict[str, str] = {}

    async def async_start(self) -> None:
        """Open the socket and start listening. Raises OSError if host is invalid."""
        stored = await self._store.async_load()
        if stored and stored.get("target") == self._target:
            values = stored.get("values", {})
            self._last_sent = {
                entity_id: str(values[entity_id])
                for entity_id in self.entities
                if entity_id in values
            }

        loop = asyncio.get_running_loop()
        self._transport, _ = await loop.create_datagram_endpoint(
            _UdpProtocol, remote_addr=(self.host, self.port)
        )

        if self.entities:
            self._unsubs.append(
                async_track_state_change_event(
                    self.hass, self.entities, self._async_state_changed
                )
            )
        if self.refresh_interval > 0:
            self._unsubs.append(
                async_track_time_interval(
                    self.hass,
                    self._async_refresh,
                    timedelta(seconds=self.refresh_interval),
                    name="status2udp refresh",
                )
            )
        # Once HA is up: send values that changed while HA/the entry was down.
        self._unsubs.append(async_at_started(self.hass, self._async_send_changed))

    async def async_stop(self) -> None:
        """Stop listening, persist last values and close the socket."""
        while self._unsubs:
            self._unsubs.pop()()
        if self._transport is not None:
            self._transport.close()
            self._transport = None
        await self._store.async_save(self._data_to_save())

    @callback
    def _data_to_save(self) -> dict[str, Any]:
        return {"target": self._target, "values": dict(self._last_sent)}

    @callback
    def _async_state_changed(self, event: Event[EventStateChangedData]) -> None:
        new_state = event.data["new_state"]
        if new_state is None:
            return
        value = state_to_value(new_state.state)
        if value is None:
            return
        self._send(new_state.entity_id, value)

    async def _async_send_changed(self, *_: Any) -> None:
        """Send every value that differs from the last one sent."""
        await self._async_send_all(force=False)

    async def _async_refresh(self, *_: Any) -> None:
        """Periodic resend of all values (optional, sends unchanged values too)."""
        await self._async_send_all(force=True)

    async def _async_send_all(self, force: bool) -> None:
        for entity_id in self.entities:
            state = self.hass.states.get(entity_id)
            if state is None:
                continue
            value = state_to_value(state.state)
            if value is None:
                continue
            if self._send(entity_id, value, force=force):
                await asyncio.sleep(BULK_SEND_DELAY)

    @callback
    def send_raw(self, name: str, value: str) -> bool:
        """Send PREFIX + name = value unconditionally (actions). Returns True if sent."""
        if self._transport is None:
            return False
        payload = build_message(self.prefix, name, value)
        try:
            self._transport.sendto(payload)
        except OSError as err:
            _LOGGER.warning("Sending to %s:%s failed: %s", self.host, self.port, err)
            return False
        _LOGGER.debug("Sent %s to %s:%s", payload, self.host, self.port)
        return True

    @callback
    def _send(self, entity_id: str, value: str, force: bool = False) -> bool:
        """Send a value unless it equals the last value sent. Returns True if sent."""
        if self._transport is None:
            return False
        if not force and self._last_sent.get(entity_id) == value:
            return False
        if not self.send_raw(entity_id, value):
            return False
        self._last_sent[entity_id] = value
        self._store.async_delay_save(self._data_to_save, SAVE_DELAY)
        return True
