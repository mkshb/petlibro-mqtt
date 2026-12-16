"""Dockstream 2 Cordless fountain (PLWF116), replayed from captures."""

from datetime import date
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from freezegun.api import FrozenDateTimeFactory
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_mqtt_message,
)
from pytest_homeassistant_custom_component.typing import MqttMockHAClient

from homeassistant.components.select import (
    ATTR_OPTION,
    DOMAIN as SELECT_DOMAIN,
    SERVICE_SELECT_OPTION,
)
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.components.time import ATTR_TIME, DOMAIN as TIME_DOMAIN
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er

from custom_components.petlibro_mqtt.const import CONF_MODEL, CONF_SERIAL, DOMAIN
from custom_components.petlibro_mqtt.models import plwf116
from custom_components.petlibro_mqtt.protocol import DeviceState
from tests.fake_device import answer_commands, commands
from tests.replay import (
    FIXTURE_FOUNTAIN,
    FIXTURE_FOUNTAIN_UPDATE,
    FOUNTAIN_MODEL,
    FOUNTAIN_SERIAL,
    load_capture,
)

SERVICE_POST = f"dl/{FOUNTAIN_MODEL}/{FOUNTAIN_SERIAL}/device/service/post"
EVENT_POST = f"dl/{FOUNTAIN_MODEL}/{FOUNTAIN_SERIAL}/device/event/post"
SERIAL_2 = "WF0402030000CAFEF00D"


def _entry(hass: HomeAssistant, serial: str = FOUNTAIN_SERIAL) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=f"Dockstream {serial[-4:]}",
        unique_id=serial,
        data={CONF_MODEL: FOUNTAIN_MODEL, CONF_SERIAL: serial},
    )
    entry.add_to_hass(hass)
    return entry


async def _setup(hass: HomeAssistant, *fixtures: Path) -> MockConfigEntry:
    """Set up a fountain and replay what it and the cloud sent."""
    fixtures = fixtures or (FIXTURE_FOUNTAIN,)
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    for fixture in fixtures:
        for _, topic, payload in load_capture(fixture):
            async_fire_mqtt_message(hass, topic, payload)
        await hass.async_block_till_done()
    return entry


def _state(hass: HomeAssistant, entity_id: str) -> str:
    state = hass.states.get(entity_id)
    assert state is not None, entity_id
    return state.state


async def test_state_after_the_capture(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient
) -> None:
    entry = await _setup(hass)
    # Last part of the capture: taken off the dock, water taken out.
    assert _state(hass, "sensor.dockstream_weight_on_scale") == "1790"
    assert _state(hass, "sensor.dockstream_battery") == "100"
    assert _state(hass, "sensor.dockstream_battery_state") == "discharging"
    assert _state(hass, "binary_sensor.dockstream_power_supply") == STATE_OFF
    assert _state(hass, "binary_sensor.dockstream_water_container_removed") == (
        STATE_OFF
    )
    assert _state(hass, "sensor.dockstream_last_seen_at_the_fountain") == (
        "2026-12-16T18:15:25+00:00"
    )
    assert _state(hass, "sensor.dockstream_filter_replacement_due") == (
        "2026-12-26T23:00:00+00:00"
    )
    assert _state(hass, "switch.dockstream_pump") == STATE_ON
    assert _state(hass, "switch.dockstream_light") == STATE_ON
    assert _state(hass, "switch.dockstream_filter_reminder_light") == STATE_ON
    assert _state(hass, "select.dockstream_pump_mode") == "pet_sensing"
    assert _state(hass, "select.dockstream_light_hours") == "always"

    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, FOUNTAIN_SERIAL), entry.entry_id
    )
    assert device is not None
    assert device.sw_version == "0.3.29"
    assert device.model_id == FOUNTAIN_MODEL
    # Nothing of the litter box: no actions, no camera, no visits.
    platforms = {
        e.domain
        for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    }
    assert platforms == {"sensor", "binary_sensor", "switch", "select", "time"}


async def test_state_request_answer(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient
) -> None:
    """The fountain answers ATTR_GET_SERVICE on event/post with its state."""
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    sent = [
        json.loads(call.args[1])
        for call in mqtt_mock.async_publish.call_args_list
        if call.args[0].endswith("/device/service/sub")
    ]
    request = next(m for m in sent if m["cmd"] == "ATTR_GET_SERVICE")
    answer = {
        "cmd": "ATTR_GET_SERVICE",
        "msgId": request["msgId"],
        "code": 0,
        "ts": 1797447168000,
        "powerType": 3,
        "electricQuantity": 100,
        "batteryState": "CHARGING",
        "lightSwitch": True,
        "lightAgingType": 1,
    }
    async_fire_mqtt_message(hass, EVENT_POST, json.dumps(answer))
    await hass.async_block_till_done()
    assert _state(hass, "sensor.dockstream_battery") == "100"
    assert _state(hass, "binary_sensor.dockstream_power_supply") == STATE_ON
    assert _state(hass, "switch.dockstream_light") == STATE_ON
    assert _state(hass, "select.dockstream_light_hours") == "always"


async def test_update_to_0_3_62(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient
) -> None:
    entry = await _setup(hass, FIXTURE_FOUNTAIN, FIXTURE_FOUNTAIN_UPDATE)
    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, FOUNTAIN_SERIAL), entry.entry_id
    )
    assert device is not None and device.sw_version == "0.3.62"
    assert _state(hass, "binary_sensor.dockstream_power_supply") == STATE_ON
    assert _state(hass, "sensor.dockstream_battery_state") == "charging"


async def test_container_lifted(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient
) -> None:
    await _setup(hass)
    sample = {"weightPercent": 10, "weight": 0, "radarDetected": True}
    event = {
        "cmd": "WATER_CAP_EVENT",
        "msgId": "lifted",
        "batchIndex": 0,
        "totalBatches": 1,
        "content": [sample | {"ts": 1797450000000}],
    }
    async_fire_mqtt_message(hass, EVENT_POST, json.dumps(event))
    await hass.async_block_till_done()
    assert _state(hass, "binary_sensor.dockstream_water_container_removed") == (
        STATE_ON
    )
    assert _state(hass, "sensor.dockstream_weight_on_scale") == "0"


async def test_pump_is_inverted(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient
) -> None:
    await _setup(hass)
    sent = answer_commands(hass, mqtt_mock, iter([0, 0]), SERVICE_POST)
    await hass.services.async_call(
        SWITCH_DOMAIN,
        SERVICE_TURN_OFF,
        {ATTR_ENTITY_ID: "switch.dockstream_pump"},
        blocking=True,
    )
    assert _state(hass, "switch.dockstream_pump") == STATE_OFF
    await hass.services.async_call(
        SWITCH_DOMAIN,
        SERVICE_TURN_ON,
        {ATTR_ENTITY_ID: "switch.dockstream_pump"},
        blocking=True,
    )
    assert commands(sent, "ATTR_SET_SERVICE") == [
        {"waterStopSwitch": True},
        {"waterStopSwitch": False},
    ]
    assert _state(hass, "switch.dockstream_pump") == STATE_ON


async def test_switch_reported_as_number(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient
) -> None:
    """filterLedSwitch comes as 0/1 in pushes, the app sends a bool."""
    await _setup(hass)
    sent = answer_commands(hass, mqtt_mock, iter([0]), SERVICE_POST)
    await hass.services.async_call(
        SWITCH_DOMAIN,
        SERVICE_TURN_OFF,
        {ATTR_ENTITY_ID: "switch.dockstream_filter_reminder_light"},
        blocking=True,
    )
    assert commands(sent, "ATTR_SET_SERVICE") == [{"filterLedSwitch": False}]
    push = {"cmd": "ATTR_PUSH_EVENT", "msgId": "led", "filterLedSwitch": 1}
    async_fire_mqtt_message(hass, EVENT_POST, json.dumps(push))
    await hass.async_block_till_done()
    assert _state(hass, "switch.dockstream_filter_reminder_light") == STATE_ON


async def test_pump_mode_sends_its_timings(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient
) -> None:
    """As the app does: the timings it knows go along with the mode."""
    await _setup(hass)
    sent = answer_commands(hass, mqtt_mock, iter([0]), SERVICE_POST)
    await hass.services.async_call(
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        {ATTR_ENTITY_ID: "select.dockstream_pump_mode", ATTR_OPTION: "continuous"},
        blocking=True,
    )
    assert commands(sent, "ATTR_SET_SERVICE") == [
        {
            "useWaterType": 0,
            "useWaterInterval": 15,
            "useWaterDuration": 15,
            "sensingWaterDuration": 45,
        }
    ]
    assert _state(hass, "select.dockstream_pump_mode") == "continuous"


async def test_light_window(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, freezer: FrozenDateTimeFactory
) -> None:
    """A time is sent with the other end, the length and the light mode."""
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to("2026-12-16 20:00:00+00:00")
    await _setup(hass)
    # The app's last window: 08:00-21:00 local (07:00-20:00 UTC).
    assert _state(hass, "time.dockstream_light_start") == "08:00:00"
    assert _state(hass, "time.dockstream_light_end") == "21:00:00"
    sent = answer_commands(hass, mqtt_mock, iter([0, 0]), SERVICE_POST)

    await hass.services.async_call(
        TIME_DOMAIN,
        "set_value",
        {ATTR_ENTITY_ID: "time.dockstream_light_end", ATTR_TIME: "22:30"},
        blocking=True,
    )
    await hass.services.async_call(
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        {ATTR_ENTITY_ID: "select.dockstream_light_hours", ATTR_OPTION: "schedule"},
        blocking=True,
    )

    window = {
        "lightingStartTime": "08:00",
        "lightingStartTimeUtc": "07:00",
        "lightingEndTime": "22:30",
        "lightingEndTimeUtc": "21:30",
        "lightingTimes": 870,
    }
    assert commands(sent, "ATTR_SET_SERVICE") == [
        {"lightAgingType": 1} | window,
        {"lightAgingType": 2, "lightSwitch": True} | window,
    ]
    assert _state(hass, "time.dockstream_light_end") == "22:30:00"
    assert _state(hass, "select.dockstream_light_hours") == "schedule"


async def test_two_fountains(hass: HomeAssistant, mqtt_mock: MqttMockHAClient) -> None:
    """Two fountains of one model keep their own state and names."""
    first = await _setup(hass)
    second = _entry(hass, SERIAL_2)
    assert await hass.config_entries.async_setup(second.entry_id)
    await hass.async_block_till_done()
    topic = f"dl/{FOUNTAIN_MODEL}/{SERIAL_2}/device/event/post"
    push = {"cmd": "ATTR_PUSH_EVENT", "msgId": "p2", "electricQuantity": 42}
    async_fire_mqtt_message(hass, topic, json.dumps(push))
    await hass.async_block_till_done()

    assert _state(hass, "sensor.dockstream_battery") == "100"
    assert _state(hass, "sensor.dockstream_f00d_battery") == "42"
    assert first.runtime_data.serial != second.runtime_data.serial
    assert second.runtime_data.data.water.weight is None


def test_payloads_without_a_known_state() -> None:
    """Before the state is known only the setting itself is sent."""
    tz, day = ZoneInfo("Europe/Berlin"), date(2026, 12, 16)
    empty = DeviceState()
    assert plwf116._pump_mode_payload(empty, 2, tz, day) == {"useWaterType": 2}
    assert plwf116._light_mode_payload(empty, 2, tz, day) == {"lightAgingType": 2}
    changed = {"lightingEndTime": "21:00", "lightingEndTimeUtc": "20:00"}
    assert plwf116._light_time_payload(empty, changed, tz, day) == changed
    assert plwf116._window_minutes("07:00", "07:00") == 24 * 60
    assert plwf116._window_minutes("22:00", "06:00") == 8 * 60
    assert plwf116._window_minutes(None, "06:00") is None


def test_values_the_device_does_not_send() -> None:
    state = DeviceState(
        attributes={
            "powerType": 1,
            "batteryState": "UNKNOWN",
            "lightSwitch": "yes",
            "filterNextReplacementTimestamp": 0,
        }
    )
    assert plwf116._plugged_in(state) is None
    assert plwf116._battery_state(state) is None
    assert plwf116._flag("lightSwitch")(state) is None
    assert (
        plwf116._ms_to_datetime(state.attributes["filterNextReplacementTimestamp"])
        is None
    )
