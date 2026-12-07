"""Forwards state changes of selected entities via UDP to a Loxone Miniserver."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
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
    """Storage holding the last value sent and the settings per entity."""
    return Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}.last_sent")


@dataclass
class EntitySettings:
    """Per-entity settings, changed through the switch and number entities."""

    enabled: bool = True
    interval: int = 0  # seconds, 0 = no periodic resend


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
        # Former global resend interval: initial value for entities without settings.
        self._default_interval = int(
            options.get(CONF_REFRESH_INTERVAL, DEFAULT_REFRESH_INTERVAL)
        )
        self.settings: dict[str, EntitySettings] = {}
        self._transport: asyncio.DatagramTransport | None = None
        self._unsubs: list[Callable[[], None]] = []
        self._interval_unsubs: list[Callable[[], None]] = []
        self._store = last_sent_store(hass, entry_id)
        # Values were sent to this target; another Miniserver/prefix starts empty.
        self._target = f"{self.host}:{self.port}:{self.prefix}"
        self._last_sent: dict[str, str] = {}

    async def async_start(self) -> None:
        """Open the socket and start listening. Raises OSError if host is invalid."""
        stored = await self._store.async_load() or {}
        if stored.get("target") == self._target:
            values = stored.get("values", {})
            self._last_sent = {
                entity_id: str(values[entity_id])
                for entity_id in self.entities
                if entity_id in values
            }
        stored_settings = stored.get("settings", {})
        for entity_id in self.entities:
            raw = stored_settings.get(entity_id)
            if raw is None:
                self.settings[entity_id] = EntitySettings(interval=self._default_interval)
            else:
                self.settings[entity_id] = EntitySettings(
                    enabled=bool(raw.get("enabled", True)),
                    interval=int(raw.get("interval", 0)),
                )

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
        self._async_schedule_intervals()
        # Once HA is up: send values that changed while HA/the entry was down.
        self._unsubs.append(async_at_started(self.hass, self._async_send_changed))

    async def async_stop(self) -> None:
        """Stop listening, persist last values and close the socket."""
        self._async_cancel_intervals()
        while self._unsubs:
            self._unsubs.pop()()
        if self._transport is not None:
            self._transport.close()
            self._transport = None
        await self._store.async_save(self._data_to_save())

    @callback
    def _data_to_save(self) -> dict[str, Any]:
        return {
            "target": self._target,
            "values": dict(self._last_sent),
            "settings": {
                entity_id: {"enabled": s.enabled, "interval": s.interval}
                for entity_id, s in self.settings.items()
            },
        }

    @callback
    def _async_schedule_save(self) -> None:
        self._store.async_delay_save(self._data_to_save, SAVE_DELAY)

    # --- settings (called by the switch / number entities) -------------------

    @callback
    def async_set_enabled(self, entity_id: str, enabled: bool) -> None:
        """Turn sending for one entity on or off."""
        settings = self.settings[entity_id]
        if settings.enabled == enabled:
            return
        settings.enabled = enabled
        self._async_schedule_save()
        self._async_schedule_intervals()
        if enabled:
            # Catch up on changes made while sending was off.
            self.async_send_entity(entity_id, force=False)

    @callback
    def async_set_interval(self, entity_id: str, interval: int) -> None:
        """Set the periodic resend interval of one entity (0 = off)."""
        settings = self.settings[entity_id]
        if settings.interval == interval:
            return
        settings.interval = interval
        self._async_schedule_save()
        self._async_schedule_intervals()

    @callback
    def _async_cancel_intervals(self) -> None:
        while self._interval_unsubs:
            self._interval_unsubs.pop()()

    @callback
    def _async_schedule_intervals(self) -> None:
        """One timer per distinct interval, sending all its entities together."""
        self._async_cancel_intervals()
        if self._transport is None:
            return
        groups: dict[int, list[str]] = {}
        for entity_id, s in self.settings.items():
            if s.enabled and s.interval > 0:
                groups.setdefault(s.interval, []).append(entity_id)
        for interval, entity_ids in groups.items():

            async def _resend(_now: Any, entity_ids: list[str] = entity_ids) -> None:
                await self._async_send_entities(entity_ids, force=True)

            self._interval_unsubs.append(
                async_track_time_interval(
                    self.hass,
                    _resend,
                    timedelta(seconds=interval),
                    name=f"status2udp resend {interval}s",
                )
            )

    # --- sending -------------------------------------------------------------

    @callback
    def _async_state_changed(self, event: Event[EventStateChangedData]) -> None:
        new_state = event.data["new_state"]
        if new_state is None or not self.settings[new_state.entity_id].enabled:
            return
        value = state_to_value(new_state.state)
        if value is None:
            return
        self._send(new_state.entity_id, value)

    async def _async_send_changed(self, *_: Any) -> None:
        """Send every value that differs from the last one sent."""
        await self._async_send_entities(
            [e for e in self.entities if self.settings[e].enabled], force=False
        )

    async def _async_send_entities(self, entity_ids: list[str], force: bool) -> None:
        for entity_id in entity_ids:
            if self.async_send_entity(entity_id, force=force):
                await asyncio.sleep(BULK_SEND_DELAY)

    @callback
    def current_value(self, entity_id: str) -> str | None:
        """Value that would be sent for the entity's current state, if any."""
        state = self.hass.states.get(entity_id)
        if state is None:
            return None
        return state_to_value(state.state)

    @callback
    def async_send_entity(self, entity_id: str, force: bool) -> bool:
        """Send the current state of one entity. Returns True if sent."""
        value = self.current_value(entity_id)
        if value is None:
            return False
        return self._send(entity_id, value, force=force)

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
        if not force and self._last_sent.get(entity_id) == value:
            return False
        if not self.send_raw(entity_id, value):
            return False
        self._last_sent[entity_id] = value
        self._async_schedule_save()
        return True
