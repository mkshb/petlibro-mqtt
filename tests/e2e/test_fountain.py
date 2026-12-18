"""Dockstream 2 Cordless end to end, over a real broker; and its cloud relay
against a fake cloud with TLS."""

from pathlib import Path
from unittest.mock import patch

from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.components.button import DOMAIN as BUTTON_DOMAIN, SERVICE_PRESS
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_TURN_OFF,
    STATE_OFF,
    STATE_ON,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.petlibro_mqtt.const import (
    CONF_ADVANCED,
    CONF_CLOUD_HOST,
    CONF_CLOUD_KEY_PINS,
    CONF_CLOUD_RELAY,
    CONF_DEVICE_PASSWORD,
    CONF_DEVICE_USERNAME,
    CONF_MODEL,
    CONF_SERIAL,
    DOMAIN,
)
from tests.e2e.harness import (
    FakeDevice,
    LocalBroker,
    MqttPeer,
    make_tls,
    until,
)
from tests.replay import (
    FIXTURE_FOUNTAIN,
    FIXTURE_FOUNTAIN_UPDATE,
    FIXTURE_FOUNTAIN_WATER,
    FOUNTAIN_MODEL,
    FOUNTAIN_SERIAL,
)


def _entity(hass: HomeAssistant, platform: str, key: str) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(
        platform, DOMAIN, f"{FOUNTAIN_SERIAL}_{key}"
    )
    assert entity_id is not None, key
    return entity_id


def _state(hass: HomeAssistant, entity_id: str) -> str | None:
    state = hass.states.get(entity_id)
    return state.state if state else None


async def _add_fountain(
    hass: HomeAssistant, options: dict | None = None
) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Dockstream BEEF",
        unique_id=FOUNTAIN_SERIAL,
        data={CONF_MODEL: FOUNTAIN_MODEL, CONF_SERIAL: FOUNTAIN_SERIAL},
        options=options or {},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_fountain_end_to_end(
    hass: HomeAssistant, broker: LocalBroker, mqtt_entry: MockConfigEntry
) -> None:
    await _add_fountain(hass)
    device = FakeDevice(broker.port, FOUNTAIN_MODEL, FOUNTAIN_SERIAL)
    await device.connect()
    try:
        online = _entity(hass, "binary_sensor", "online")
        await until(lambda: _state(hass, online) == STATE_ON, every=device.heartbeat)
        for fixture in (
            FIXTURE_FOUNTAIN,
            FIXTURE_FOUNTAIN_UPDATE,
            FIXTURE_FOUNTAIN_WATER,
        ):
            await device.play(fixture)

        # The last of the water level tests: 1661 g on the scale, light off.
        amount = _entity(hass, "sensor", "water_amount")
        await until(lambda: _state(hass, amount) == "1033")
        assert _state(hass, _entity(hass, "sensor", "water_level")) == "ok"
        assert _state(hass, _entity(hass, "sensor", "water_used_today")) is not None

        # Pump off: the setting reaches the fountain, its push comes back.
        pump = _entity(hass, "switch", "pump")
        await hass.services.async_call(
            SWITCH_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: pump}, blocking=True
        )
        assert {"waterStopSwitch": True} in device.commands("ATTR_SET_SERVICE")
        await until(lambda: _state(hass, pump) == STATE_OFF)

        # Filter reset: the date goes to the fountain.
        await hass.services.async_call(
            BUTTON_DOMAIN,
            SERVICE_PRESS,
            {ATTR_ENTITY_ID: _entity(hass, "button", "filter_reset")},
            blocking=True,
        )
        assert any(
            "filterNextReplacementTimestamp" in fields
            for fields in device.commands("ATTR_SET_SERVICE")
        )

        # Calibration with the container lifted.
        await device.publish(
            device.topic("event"),
            {
                "cmd": "WATER_CAP_EVENT",
                "msgId": "lifted",
                "batchIndex": 0,
                "totalBatches": 1,
                "content": [
                    {
                        "weightPercent": 10,
                        "weight": 0,
                        "radarDetected": True,
                        "ts": 1797600000000,
                    }
                ],
            },
        )
        removed = _entity(hass, "binary_sensor", "water_container_removed")
        await until(lambda: _state(hass, removed) == STATE_ON)
        await hass.services.async_call(
            BUTTON_DOMAIN,
            SERVICE_PRESS,
            {ATTR_ENTITY_ID: _entity(hass, "button", "calibrate_scale")},
            blocking=True,
        )
        assert device.commands("WEIGHT_CLR_SERVICE") == [{"threshold": 550}]
    finally:
        await device.disconnect()


async def test_fountain_relay_end_to_end(
    hass: HomeAssistant,
    broker: LocalBroker,
    mqtt_entry: MockConfigEntry,
    tmp_path: Path,
) -> None:
    """Device ↔ local broker ↔ relay ↔ cloud (TLS, pinned key)."""
    tls = make_tls(tmp_path)
    cloud = LocalBroker(tls=tls)
    await cloud.start()
    device = FakeDevice(broker.port, FOUNTAIN_MODEL, FOUNTAIN_SERIAL)
    app = MqttPeer(
        port=cloud.port,
        client_id="cloud",
        subscriptions=[f"dl/{FOUNTAIN_MODEL}/{FOUNTAIN_SERIAL}/device/+/post"],
        cafile=tls.cert,
    )
    try:
        with patch("custom_components.petlibro_mqtt.cloud_mqtt.CLOUD_PORT", cloud.port):
            await _add_fountain(
                hass,
                {
                    CONF_CLOUD_RELAY: True,
                    CONF_DEVICE_USERNAME: "device-user",
                    CONF_DEVICE_PASSWORD: "device-pass",
                    CONF_ADVANCED: {
                        CONF_CLOUD_HOST: "localhost",
                        CONF_CLOUD_KEY_PINS: tls.pin,
                    },
                },
            )
            relay = _entity(hass, "sensor", "cloud_relay")
            await until(lambda: _state(hass, relay) == "connected", timeout=20)
            await app.connect()
            await device.connect()
            online = _entity(hass, "binary_sensor", "online")
            await until(
                lambda: _state(hass, online) == STATE_ON, every=device.heartbeat
            )

            # Up: what the fountain sends reaches the cloud.
            await device.play(FIXTURE_FOUNTAIN)
            await app.wait_for(
                lambda t, p: (
                    t.endswith("/event/post") and p.get("cmd") == "ATTR_PUSH_EVENT"
                )
            )

            # Down: the app turns the light off; the fountain gets it, Home
            # Assistant shows it, and the fountain's answer goes up again.
            light = _entity(hass, "switch", "light")
            app_command = {
                "cmd": "ATTR_SET_SERVICE",
                "msgId": "from-the-app",
                "ts": 1797600000000,
                "lightSwitch": False,
            }
            await app.publish(
                f"dl/{FOUNTAIN_MODEL}/{FOUNTAIN_SERIAL}/device/service/sub",
                app_command,
            )
            await device.wait_for(lambda _, p: p.get("msgId") == "from-the-app")
            await until(lambda: _state(hass, light) == STATE_OFF)
            await app.wait_for(
                lambda t, p: (
                    t.endswith("/service/post") and p.get("msgId") == "from-the-app"
                )
            )

            # A setting from Home Assistant: it reaches the fountain, the
            # answer goes to the cloud too. Home Assistant then asks for the
            # full state; that answer stays local (the cloud would ask again).
            pump = _entity(hass, "switch", "pump")
            await hass.services.async_call(
                SWITCH_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: pump}, blocking=True
            )
            _, request = await device.wait_for(
                lambda _, p: p.get("cmd") == "ATTR_GET_SERVICE"
            )
            set_by_ha = device.commands("ATTR_SET_SERVICE")
            assert {"waterStopSwitch": True} in set_by_ha
            await app.wait_for(
                lambda t, p: (
                    t.endswith("/event/post")
                    and p.get("cmd") == "ATTR_PUSH_EVENT"
                    and p.get("waterStopSwitch") is True
                )
            )
            # Something the fountain sends after its answer still goes up,
            # so the answer had its chance.
            await device.heartbeat()
            await app.wait_for(lambda t, _: t.endswith("/heart/post"))
            assert not [
                p for _, p in app.received if p.get("msgId") == request["msgId"]
            ]
    finally:
        await device.disconnect()
        await app.disconnect()
        for entry in hass.config_entries.async_entries(DOMAIN):
            await hass.config_entries.async_unload(entry.entry_id)
        await cloud.stop()
