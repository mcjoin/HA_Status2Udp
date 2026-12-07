"""End-to-end tests: config flow, UDP sending, options, template download."""

import asyncio
import xml.etree.ElementTree as ET

import pytest

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.setup import async_setup_component

DOMAIN = "status2udp"


class Receiver(asyncio.DatagramProtocol):
    def __init__(self):
        self.queue: asyncio.Queue[bytes] = asyncio.Queue()

    def datagram_received(self, data, addr):
        self.queue.put_nowait(data)


@pytest.fixture
async def receiver():
    loop = asyncio.get_running_loop()
    transport, proto = await loop.create_datagram_endpoint(
        Receiver, local_addr=("127.0.0.1", 0)
    )
    proto.port = transport.get_extra_info("sockname")[1]
    yield proto
    transport.close()


async def _drain(proto, timeout=0.5):
    out = []
    try:
        while True:
            out.append(await asyncio.wait_for(proto.queue.get(), timeout))
    except TimeoutError:
        return out


async def _setup(hass: HomeAssistant, port: int):
    hass.states.async_set("sensor.temp", "21.5", {"unit_of_measurement": "°C", "friendly_name": "Temp"})
    hass.states.async_set("binary_sensor.door", "off", {"friendly_name": "Tür"})
    assert await async_setup_component(hass, "http", {})

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "user"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"entities": []}
    )
    assert result["errors"] == {"entities": "no_entities"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"entities": ["sensor.temp", "binary_sensor.door"]}
    )
    assert result["step_id"] == "miniserver"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"name": "Mein HA", "host": "127.0.0.1", "port": port, "prefix": "ha/"},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY, result
    await hass.async_block_till_done()
    return result["result"]


async def test_flow_and_sending(hass: HomeAssistant, receiver) -> None:
    entry = await _setup(hass, receiver.port)
    assert entry.state is config_entries.ConfigEntryState.LOADED
    assert entry.title == "Mein HA"

    initial = await _drain(receiver)
    assert sorted(initial) == [b"ha/binary_sensor.door=0", b"ha/sensor.temp=21.5"]

    hass.states.async_set("binary_sensor.door", "on")
    hass.states.async_set("sensor.temp", "21.5", {"unit_of_measurement": "°C", "x": 1})  # attr only
    hass.states.async_set("sensor.temp", "unavailable")
    hass.states.async_set("sensor.temp", "22")
    hass.states.async_set("sensor.other", "5")  # not selected
    await hass.async_block_till_done()
    assert await _drain(receiver) == [b"ha/binary_sensor.door=1", b"ha/sensor.temp=22"]

    # Same value as last sent -> nothing, also across unavailable and "22.0".
    hass.states.async_set("sensor.temp", "unavailable")
    hass.states.async_set("sensor.temp", "22")
    hass.states.async_set("sensor.temp", "22.0")
    hass.states.async_set("binary_sensor.door", "off")
    await hass.async_block_till_done()
    assert await _drain(receiver) == [b"ha/binary_sensor.door=0"]


async def test_reload_sends_only_changes(hass: HomeAssistant, receiver) -> None:
    entry = await _setup(hass, receiver.port)
    assert len(await _drain(receiver)) == 2

    # Reload without changes -> nothing is sent again.
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert await _drain(receiver) == []

    # Change while unloaded -> only that value is sent after setup.
    assert await hass.config_entries.async_unload(entry.entry_id)
    hass.states.async_set("sensor.temp", "19")
    hass.states.async_set("binary_sensor.door", "unavailable")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert await _drain(receiver) == [b"ha/sensor.temp=19"]


def _control(hass: HomeAssistant, entry, source: str, kind: str) -> str:
    from homeassistant.helpers import entity_registry as er

    platform = {"enabled": "switch", "interval": "number", "send": "button"}[kind]
    entity_id = er.async_get(hass).async_get_entity_id(
        platform, DOMAIN, f"{entry.entry_id}|{source}|{kind}"
    )
    assert entity_id, (source, kind)
    return entity_id


async def test_refresh_interval_resends_entity(hass: HomeAssistant, receiver) -> None:
    from datetime import timedelta

    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    entry = await _setup(hass, receiver.port)
    await _drain(receiver)
    number = _control(hass, entry, "sensor.temp", "interval")
    assert hass.states.get(number).state == "0"

    await hass.services.async_call(
        "number", "set_value", {"entity_id": number, "value": 60}, blocking=True
    )
    assert hass.states.get(number).state == "60"
    assert await _drain(receiver) == []

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=61))
    await hass.async_block_till_done()
    assert await _drain(receiver) == [b"ha/sensor.temp=21.5"]

    # Setting survives a reload.
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(number).state == "60"


async def test_legacy_global_interval_becomes_default(hass: HomeAssistant, receiver) -> None:
    entry = await _setup(hass, receiver.port)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "refresh_interval": 300}
    )
    await hass.async_block_till_done()
    # Settings already stored -> unchanged; a newly added entity gets 300.
    assert hass.states.get(_control(hass, entry, "sensor.temp", "interval")).state == "0"
    hass.states.async_set("sensor.new", "1")
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "entities": ["sensor.temp", "sensor.new"]}
    )
    await hass.async_block_till_done()
    assert hass.states.get(_control(hass, entry, "sensor.new", "interval")).state == "300"


async def test_enabled_switch_and_send_button(hass: HomeAssistant, receiver) -> None:
    from homeassistant.exceptions import HomeAssistantError

    entry = await _setup(hass, receiver.port)
    await _drain(receiver)
    switch = _control(hass, entry, "binary_sensor.door", "enabled")
    button = _control(hass, entry, "binary_sensor.door", "send")
    assert hass.states.get(switch).state == "on"
    assert hass.states.get(switch).name == "Mein HA Tür sending"

    await hass.services.async_call("switch", "turn_off", {"entity_id": switch}, blocking=True)
    hass.states.async_set("binary_sensor.door", "on")
    hass.states.async_set("sensor.temp", "23")
    await hass.async_block_till_done()
    assert await _drain(receiver) == [b"ha/sensor.temp=23"]

    # Button sends even when switched off and unchanged.
    await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
    await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
    assert await _drain(receiver) == [b"ha/binary_sensor.door=1", b"ha/binary_sensor.door=1"]

    # Switching on again only sends if the value differs from the last one sent.
    hass.states.async_set("binary_sensor.door", "off")
    await hass.async_block_till_done()
    await hass.services.async_call("switch", "turn_on", {"entity_id": switch}, blocking=True)
    assert await _drain(receiver) == [b"ha/binary_sensor.door=0"]

    # Switch state survives a reload.
    await hass.services.async_call("switch", "turn_off", {"entity_id": switch}, blocking=True)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(switch).state == "off"

    hass.states.async_set("binary_sensor.door", "unavailable")
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
    assert await _drain(receiver) == []


async def test_duplicate_aborts_with_error(hass: HomeAssistant, receiver) -> None:
    await _setup(hass, receiver.port)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"entities": ["sensor.temp"]}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"name": "x", "host": "127.0.0.1", "port": receiver.port, "prefix": ""},
    )
    assert result["errors"] == {"base": "already_configured"}


async def test_options_entities(hass: HomeAssistant, receiver) -> None:
    entry = await _setup(hass, receiver.port)
    await _drain(receiver)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "entities"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"entities": ["sensor.temp"]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options["entities"] == ["sensor.temp"]
    assert entry.options["host"] == "127.0.0.1"

    assert await _drain(receiver) == []  # nothing changed -> nothing resent
    hass.states.async_set("binary_sensor.door", "on")
    hass.states.async_set("sensor.temp", "23")
    await hass.async_block_till_done()
    assert await _drain(receiver) == [b"ha/sensor.temp=23"]

    # Controls of the removed entity are gone from the registry.
    from homeassistant.helpers import entity_registry as er

    sources = {
        e.unique_id.split("|")[1]
        for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    }
    assert sources == {"sensor.temp"}


async def test_template_download(hass: HomeAssistant, hass_client_no_auth, receiver) -> None:
    entry = await _setup(hass, receiver.port)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "loxone_template"}
    )
    assert result["step_id"] == "loxone_template"
    url = result["description_placeholders"]["url"]
    assert "authSig=" in url
    link = result["description_placeholders"]["link"]
    assert 'target="_blank"' in link and f'href="{url}"' in link
    assert ">VIU_Mein_HA.xml</a>" in link

    client = await hass_client_no_auth()
    unsigned = await client.get(url.split("?")[0])
    assert unsigned.status == 401

    resp = await client.get(url)
    assert resp.status == 200
    assert 'filename="VIU_Mein_HA.xml"' in resp.headers["Content-Disposition"]
    root = ET.fromstring(await resp.read())
    assert root.get("Title") == "Mein HA"
    assert root.get("Port") == str(receiver.port)
    checks = {c.get("Check"): c.get("Analog") for c in root}
    assert checks == {r"ha/sensor.temp=\v": "true", r"ha/binary_sensor.door=\v": "false"}

    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_actions(hass: HomeAssistant, receiver) -> None:
    entry = await _setup(hass, receiver.port)
    await _drain(receiver)

    # Repeated values are always sent (no dedupe for actions).
    for _ in range(2):
        await hass.services.async_call(
            DOMAIN, "send_switch", {"name": "licht", "state": True}, blocking=True
        )
    await hass.services.async_call(
        DOMAIN, "send_switch", {"name": "licht", "state": "off"}, blocking=True
    )
    await hass.services.async_call(
        DOMAIN,
        "send_value",
        {"config_entry_id": entry.entry_id, "name": "pv", "value": 1234.5},
        blocking=True,
    )
    assert await _drain(receiver) == [
        b"ha/licht=1",
        b"ha/licht=1",
        b"ha/licht=0",
        b"ha/pv=1234.5",
    ]

    loop = asyncio.get_running_loop()
    start = loop.time()
    await hass.services.async_call(
        DOMAIN, "send_pulse", {"name": "klingel", "duration": 200}, blocking=True
    )
    assert loop.time() - start >= 0.2
    assert await _drain(receiver) == [b"ha/klingel=1", b"ha/klingel=0"]


async def test_action_validation(hass: HomeAssistant, receiver) -> None:
    import voluptuous as vol

    from homeassistant.exceptions import ServiceValidationError

    entry = await _setup(hass, receiver.port)
    await _drain(receiver)

    with pytest.raises(vol.Invalid):
        await hass.services.async_call(
            DOMAIN, "send_value", {"name": "a=b", "value": "1"}, blocking=True
        )
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            "send_switch",
            {"config_entry_id": "nope", "name": "x", "state": True},
            blocking=True,
        )

    await hass.config_entries.async_unload(entry.entry_id)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "send_switch", {"name": "x", "state": True}, blocking=True
        )
    assert await _drain(receiver) == []
