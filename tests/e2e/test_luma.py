"""Luma end to end, over a real broker: discovery, state, time answers, a
command, losing the broker, unload."""

from unittest.mock import patch

from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.components.button import DOMAIN as BUTTON_DOMAIN, SERVICE_PRESS
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_ENTITY_ID, STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr, entity_registry as er

from custom_components.petlibro_mqtt.const import DOMAIN
from tests.e2e.harness import FakeDevice, LocalBroker, until
from tests.replay import FIXTURE, MODEL, SERIAL


def _entity(hass: HomeAssistant, platform: str, key: str) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(
        platform, DOMAIN, f"{SERIAL}_{key}"
    )
    assert entity_id is not None, key
    return entity_id


def _state(hass: HomeAssistant, entity_id: str) -> str | None:
    state = hass.states.get(entity_id)
    return state.state if state else None


async def test_luma_end_to_end(
    hass: HomeAssistant, broker: LocalBroker, mqtt_entry: MockConfigEntry
) -> None:
    device = FakeDevice(broker.port, MODEL, SERIAL)
    await device.connect()
    try:
        # Discovered from its heartbeat, set up from the confirmation.
        await until(
            lambda: bool(hass.config_entries.flow.async_progress_by_handler(DOMAIN)),
            every=device.heartbeat,
        )
        flow = hass.config_entries.flow.async_progress_by_handler(DOMAIN)[0]
        result = await hass.config_entries.flow.async_configure(flow["flow_id"], {})
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
        entry = hass.config_entries.async_entries(DOMAIN)[0]
        assert entry.state is ConfigEntryState.LOADED

        # Online once heard; Home Assistant then asks for the full state.
        online = _entity(hass, "binary_sensor", "online")
        await until(lambda: _state(hass, online) == STATE_ON, every=device.heartbeat)
        await device.wait_for(lambda _, p: p.get("cmd") == "ATTR_GET_SERVICE")

        await device.play(FIXTURE)
        await until(lambda: _state(hass, _entity(hass, "sensor", "activity")) == "idle")
        registry_device = dr.async_get(hass).async_get_device_by_identifier(
            (DOMAIN, SERIAL), entry.entry_id
        )
        assert registry_device is not None
        assert registry_device.sw_version == "1.0.21"

        # Its time request is answered locally (no cloud here).
        await device.publish(device.topic("ntp"), {"cmd": "NTP", "ts": 1797191000000})
        topic, answer = await device.wait_for(lambda t, _: t.endswith("/ntp/sub"))
        assert answer["cmd"] == "NTP"
        assert answer["code"] == 0

        # A command reaches the device and its answer comes back.
        await hass.services.async_call(
            BUTTON_DOMAIN,
            SERVICE_PRESS,
            {ATTR_ENTITY_ID: _entity(hass, "button", "clean")},
            blocking=True,
        )
        assert device.commands("DEVICE_EXECUTE_SERVICE") == [{"action": "CLEAN"}]

        # The broker goes away: offline at once, not after minutes.
        await broker.stop()
        await until(lambda: _state(hass, online) == STATE_OFF)
        # Back: Home Assistant reconnects, the device too, online again.
        with patch(
            "homeassistant.components.mqtt.client.RECONNECT_INTERVAL_SECONDS", 0.2
        ):
            await broker.start()
            await device.disconnect()
            await device.connect()
            await until(
                lambda: _state(hass, online) == STATE_ON,
                timeout=30,
                every=device.heartbeat,
            )

        assert await hass.config_entries.async_unload(entry.entry_id)
        assert entry.state is ConfigEntryState.NOT_LOADED
    finally:
        await device.disconnect()
