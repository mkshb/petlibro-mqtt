"""Setup, entities and state handling, driven by the capture."""

from datetime import timedelta
import json
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_mqtt_message,
    async_fire_time_changed,
)
from pytest_homeassistant_custom_component.typing import MqttMockHAClient

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from custom_components.petlibro_mqtt.const import DOMAIN
from custom_components.petlibro_mqtt.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.petlibro_mqtt.protocol.visits import PetVisits
from tests.replay import MODEL, SERIAL, device_messages


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED


async def _replay(hass: HomeAssistant) -> None:
    for _, topic, payload in device_messages():
        async_fire_mqtt_message(hass, topic, payload)
    await hass.async_block_till_done()


async def test_setup_subscribes_device_topics(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    await _setup(hass, config_entry)
    topics = [call.args[0] for call in mqtt_mock.async_subscribe.call_args_list]
    assert f"dl/{MODEL}/{SERIAL}/device/+/post" in topics
    assert f"dl/{MODEL}/{SERIAL}/device/service/sub" in topics
    # The full state is requested once at start.
    mqtt_mock.async_publish.assert_called_once()
    topic, payload = mqtt_mock.async_publish.call_args.args[:2]
    assert topic == f"dl/{MODEL}/{SERIAL}/device/service/sub"
    assert json.loads(payload)["cmd"] == "ATTR_GET_SERVICE"


async def test_unavailable_until_device_is_heard(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    await _setup(hass, config_entry)
    assert hass.states.get("sensor.luma_activity").state == STATE_UNAVAILABLE
    assert hass.states.get("binary_sensor.luma_connectivity").state == STATE_OFF


async def test_retained_message_is_not_a_sign_of_life(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    """A broker marks only stored messages as retained: old by definition."""
    await _setup(hass, config_entry)
    heartbeat = json.dumps({"cmd": "HEARTBEAT", "msgId": "h1", "rssi": -40})
    topic = f"dl/{MODEL}/{SERIAL}/device/heart/post"
    async_fire_mqtt_message(hass, topic, heartbeat, retain=True)
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.luma_connectivity").state == STATE_OFF
    async_fire_mqtt_message(hass, topic, heartbeat)
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.luma_connectivity").state == STATE_ON


async def test_replay_capture(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    await _setup(hass, config_entry)
    await _replay(hass)

    assert hass.states.get("binary_sensor.luma_connectivity").state == STATE_ON
    assert hass.states.get("sensor.luma_activity").state == "idle"
    assert hass.states.get("sensor.luma_last_cleaning").state.startswith("20")
    assert hass.states.get("sensor.luma_filter_replacement_due").state.startswith("20")
    assert hass.states.get("sensor.luma_wi_fi_signal").state.startswith("-")
    assert hass.states.get("binary_sensor.luma_door").state == STATE_OFF
    assert hass.states.get("binary_sensor.luma_waste_bin_missing").state == STATE_OFF
    assert hass.states.get("binary_sensor.luma_low_litter").state == STATE_ON
    paused = hass.states.get("binary_sensor.luma_automatic_cleaning_paused")
    assert paused.state == STATE_OFF
    assert paused.attributes["reason_codes"] == []

    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, SERIAL), config_entry.entry_id
    )
    assert device is not None
    assert device.sw_version == "1.0.21"
    assert device.hw_version == "0.9"
    assert device.model_id == MODEL


async def test_live_updates(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    await _setup(hass, config_entry)
    await _replay(hass)
    topic = f"dl/{MODEL}/{SERIAL}/device/event/post"

    async_fire_mqtt_message(
        hass,
        topic,
        '{"cmd":"DEVICE_EXECUTE_EVENT","execStep":"EXECUTE_START",'
        '"action":"CLEAN","deviceAction":"CLEAN","msgId":"a"}',
    )
    async_fire_mqtt_message(
        hass, topic, '{"cmd":"ATTR_PUSH_EVENT","doorState":"OPEN","msgId":"b"}'
    )
    await hass.async_block_till_done()
    assert hass.states.get("sensor.luma_activity").state == "cleaning"
    assert hass.states.get("binary_sensor.luma_door").state == STATE_ON

    async_fire_mqtt_message(
        hass, topic, '{"cmd":"ATTR_PUSH_EVENT","cleanUpPoint":0,"msgId":"c","ts":5}'
    )
    await hass.async_block_till_done()
    assert hass.states.get("sensor.luma_activity").state == "idle"


async def test_short_device_pause_is_hidden(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    await _setup(hass, config_entry)
    await _replay(hass)
    topic = f"dl/{MODEL}/{SERIAL}/device/event/post"
    event = '{"cmd":"DEVICE_EXECUTE_EVENT","action":"CLEAN","deviceAction":"CLEAN",'

    async_fire_mqtt_message(hass, topic, event + '"execStep":"EXECUTE_START"}')
    async_fire_mqtt_message(hass, topic, event + '"execStep":"EXECUTE_SUSPEND"}')
    await hass.async_block_till_done()
    assert hass.states.get("sensor.luma_activity").state == "cleaning"

    freezer.tick(timedelta(seconds=0.2))
    async_fire_mqtt_message(hass, topic, event + '"execStep":"EXECUTE_RESUME"}')
    await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=3))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.luma_activity").state == "cleaning"

    # A pause that lasts is shown once the grace period is over.
    async_fire_mqtt_message(
        hass, topic, event + '"execStep":"EXECUTE_SUSPEND","execTime":2}'
    )
    await hass.async_block_till_done()
    assert hass.states.get("sensor.luma_activity").state == "cleaning"
    freezer.tick(timedelta(seconds=2.5))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.luma_activity").state == "paused"


async def test_other_serial_is_ignored(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    await _setup(hass, config_entry)
    async_fire_mqtt_message(
        hass,
        f"dl/{MODEL}/LB0000000000000000/device/heart/post",
        '{"cmd":"HEARTBEAT","rssi":-50,"msgId":"x"}',
    )
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.luma_connectivity").state == STATE_OFF


async def test_goes_offline(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    await _setup(hass, config_entry)
    await _replay(hass)
    assert hass.states.get("sensor.luma_activity").state == "idle"

    freezer.tick(timedelta(minutes=6))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.luma_activity").state == STATE_UNAVAILABLE
    assert hass.states.get("binary_sensor.luma_connectivity").state == STATE_OFF

    async_fire_mqtt_message(
        hass,
        f"dl/{MODEL}/{SERIAL}/device/heart/post",
        '{"cmd":"HEARTBEAT","rssi":-50,"msgId":"later"}',
    )
    await hass.async_block_till_done()
    assert hass.states.get("sensor.luma_activity").state == "idle"
    assert hass.states.get("sensor.luma_wi_fi_signal").state == "-50"


async def test_state_survives_reload(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    await _setup(hass, config_entry)
    await _replay(hass)
    last_clean = hass.states.get("sensor.luma_last_cleaning").state

    assert await hass.config_entries.async_reload(config_entry.entry_id)
    await hass.async_block_till_done()

    # The saved state is not live: live values wait for the device, values
    # that stay true offline (a date) show the saved value at once.
    assert hass.states.get("sensor.luma_activity").state == STATE_UNAVAILABLE
    assert hass.states.get("binary_sensor.luma_door").state == STATE_UNAVAILABLE
    assert hass.states.get("binary_sensor.luma_connectivity").state == STATE_OFF
    assert hass.states.get("sensor.luma_last_cleaning").state == last_clean
    # The first message from the device: everything live again.
    async_fire_mqtt_message(
        hass,
        f"dl/{MODEL}/{SERIAL}/device/heart/post",
        json.dumps({"cmd": "HEARTBEAT", "msgId": "after-reload", "rssi": -40}),
    )
    await hass.async_block_till_done()
    assert hass.states.get("sensor.luma_activity").state == "idle"
    assert hass.states.get("binary_sensor.luma_door").state == STATE_OFF


async def test_broker_loss_makes_the_device_offline_at_once(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    await _setup(hass, config_entry)
    await _replay(hass)
    last_clean = hass.states.get("sensor.luma_last_cleaning").state
    assert hass.states.get("binary_sensor.luma_connectivity").state == STATE_ON
    coordinator = config_entry.runtime_data
    coordinator._async_mqtt_connection_changed(False)
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.luma_connectivity").state == STATE_OFF
    assert hass.states.get("sensor.luma_activity").state == STATE_UNAVAILABLE
    assert hass.states.get("sensor.luma_last_cleaning").state == last_clean
    assert not coordinator.live
    # Back: a state request goes out; online with the next message.
    mqtt_mock.async_publish.reset_mock()
    coordinator._async_mqtt_connection_changed(True)
    await hass.async_block_till_done()
    topics = [call.args[0] for call in mqtt_mock.async_publish.call_args_list]
    assert f"dl/{MODEL}/{SERIAL}/device/service/sub" in topics
    assert hass.states.get("binary_sensor.luma_connectivity").state == STATE_OFF
    async_fire_mqtt_message(
        hass,
        f"dl/{MODEL}/{SERIAL}/device/heart/post",
        json.dumps({"cmd": "HEARTBEAT", "msgId": "back", "rssi": -40}),
    )
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.luma_connectivity").state == STATE_ON


async def test_unload(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    await _setup(hass, config_entry)
    assert await hass.config_entries.async_unload(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.NOT_LOADED


async def test_diagnostics_redacted(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    await _setup(hass, config_entry)
    await _replay(hass)
    diagnostics = await async_get_config_entry_diagnostics(hass, config_entry)
    text = repr(diagnostics)
    assert SERIAL not in text
    assert diagnostics["online"] is True
    assert diagnostics["activity"] == "idle"
    assert diagnostics["state"]["attributes"]["wifiSsid"] == "**REDACTED**"


async def test_diagnostics_keep_only_harmless_text(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    """Free text in fields not known yet is redacted; enums and numbers stay."""
    await _setup(hass, config_entry)
    await _replay(hass)
    coordinator = config_entry.runtime_data
    secrets = [
        "Familie Muster WLAN",
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJl",
        "https://bucket.example/upload?X-Amz-Signature=abc",
        "/media/nas/private/petlibro",
        "mqtt.home.lan",
    ]
    coordinator.data.attributes.update(
        newNameField=secrets[0],
        somethingLikeAToken=secrets[1],
        nested={"url": secrets[2], "level": 3, "mode": "AUTO"},
    )
    hass.config_entries.async_update_entry(
        config_entry,
        options={**config_entry.options, "recording": {"folder": secrets[3]}},
    )
    mqtt_entry = MockConfigEntry(
        domain="mqtt", data={"broker": secrets[4], "port": 1883}
    )
    mqtt_entry.add_to_hass(hass)
    coordinator.data.visits[1000003] = PetVisits(count=1, day="2026-12-16")
    diagnostics = await async_get_config_entry_diagnostics(hass, config_entry)
    text = repr(diagnostics)
    for secret in secrets:
        assert secret not in text
    assert "1000003" not in text
    attributes = diagnostics["state"]["attributes"]
    assert attributes["deviceExecState"] == "NORMAL"
    assert attributes["nested"] == {"url": "**REDACTED**", "level": 3, "mode": "AUTO"}
    assert diagnostics["broker"]["host"] == "**REDACTED**"


async def test_time_request_answered_without_relay(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Without the cloud the integration answers the device's time request."""
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to("2026-12-13 08:00:00+00:00")
    await _setup(hass, config_entry)
    mqtt_mock.async_publish.reset_mock()
    request = {"cmd": "NTP", "seq": 1, "ts": 1797148800000, "msgId": "req-1"}
    async_fire_mqtt_message(
        hass, f"dl/{MODEL}/{SERIAL}/device/ntp/post", json.dumps(request)
    )
    await hass.async_block_till_done()
    mqtt_mock.async_publish.assert_called_once()
    topic, payload = mqtt_mock.async_publish.call_args.args[:2]
    assert topic == f"dl/{MODEL}/{SERIAL}/device/ntp/sub"
    answer = json.loads(payload)
    assert answer["msgId"] == "req-1"
    assert answer["code"] == 0
    assert answer["timezoneOffsetSeconds"] == 3600
    assert answer["nextDSTTransitionTs"] == 1806195600000


async def test_a_message_the_state_cannot_take_is_logged_not_raised(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    config_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await _setup(hass, config_entry)
    topic = f"dl/{MODEL}/{SERIAL}/device/heart/post"
    with patch(
        "custom_components.petlibro_mqtt.coordinator.DeviceState.apply",
        side_effect=RuntimeError("boom"),
    ):
        for number in range(3):
            async_fire_mqtt_message(
                hass, topic, json.dumps({"cmd": "HEARTBEAT", "msgId": f"b{number}"})
            )
            await hass.async_block_till_done()
    # Logged once (rate limited), without the payload.
    assert caplog.text.count("could not use a HEARTBEAT message") == 1
    async_fire_mqtt_message(
        hass, topic, json.dumps({"cmd": "HEARTBEAT", "msgId": "ok"})
    )
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.luma_connectivity").state == STATE_ON
