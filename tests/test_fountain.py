"""Dockstream 2 Cordless fountain (PLWF116), replayed from captures."""

from datetime import UTC, date, datetime, timedelta
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_mqtt_message,
)
from pytest_homeassistant_custom_component.typing import MqttMockHAClient

from homeassistant.components.button import DOMAIN as BUTTON_DOMAIN, SERVICE_PRESS
from homeassistant.components.number import (
    ATTR_VALUE,
    DOMAIN as NUMBER_DOMAIN,
    SERVICE_SET_VALUE,
)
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
    STATE_UNKNOWN,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er

from custom_components.petlibro_mqtt.const import CONF_MODEL, CONF_SERIAL, DOMAIN
from custom_components.petlibro_mqtt.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.petlibro_mqtt.models import plwf116
from custom_components.petlibro_mqtt.protocol import DeviceState, WaterScale
from tests.fake_device import answer_commands, commands
from tests.replay import (
    FIXTURE_FOUNTAIN,
    FIXTURE_FOUNTAIN_UPDATE,
    FIXTURE_FOUNTAIN_WATER,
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
    await hass.config.async_set_time_zone("Europe/Berlin")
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
    # The fountain has 27 Dec: its reminder starts 3 days before the filter
    # is due on 30 Dec, as the app counts.
    filter_due = hass.states.get("sensor.dockstream_filter_replacement_due")
    assert filter_due is not None
    assert filter_due.state == "2026-12-29T23:00:00+00:00"
    assert filter_due.attributes["reminder_from"] == "2026-12-26T23:00:00+00:00"
    assert _state(hass, "switch.dockstream_pump") == STATE_ON
    assert _state(hass, "switch.dockstream_light") == STATE_ON
    assert _state(hass, "switch.dockstream_filter_reminder_light") == STATE_ON
    assert _state(hass, "select.dockstream_pump_mode") == "pet_sensing"
    assert _state(hass, "select.dockstream_light_hours") == "always"
    # 1790 g on the scale: 1162 g of water, above the app's 1032 g.
    assert _state(hass, "sensor.dockstream_water") == "1162"
    level = hass.states.get("sensor.dockstream_water_level")
    assert level is not None
    assert level.state == "ok"
    # lackWater from the cloud's DEVICE_CONFIG_SYNC, not its lowWater 1100.
    assert level.attributes == level.attributes | {
        "low_water": 1032,
        "pump_stop": 850,
    }
    assert _state(hass, "binary_sensor.dockstream_water_low") == STATE_OFF
    assert _state(hass, "number.dockstream_filter_replacement_interval") == "14"
    assert _state(hass, "number.dockstream_low_water_threshold") == "1032.0"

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
    assert platforms == {
        "sensor",
        "binary_sensor",
        "button",
        "number",
        "switch",
        "select",
        "time",
    }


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


def _scale(weight: int, ts: int) -> str:
    sample = {"weightPercent": 60, "weight": weight, "radarDetected": False}
    event = {
        "cmd": "WATER_CAP_EVENT",
        "msgId": f"scale{ts}",
        "batchIndex": 0,
        "totalBatches": 1,
        "content": [sample | {"ts": ts}],
    }
    return json.dumps(event)


# When the light changed, by the hms of the capture's last message at that
# time (the scale is the newest sample, see docs/protocol-fountain.md).
_WATER_STEPS = {
    "09:59:02": ("2315", "1687", "ok"),
    "10:03:43": ("0", None, None),  # container lifted
    "10:24:27": ("1353", "725", "too_low"),
    "10:26:13": ("1583", "955", "low"),
    "10:35:05": ("635", "7", "too_low"),  # the empty container
    "10:56:27": ("1336", "708", "too_low"),  # 700 g poured in, pump off
    "10:59:02": ("1481", "853", "low"),  # pump running again
    "11:06:53": ("1651", "1023", "low"),  # yellow light
    "11:13:04": ("1474", "846", "too_low"),  # pump off
    "11:18:17": ("1502", "874", "low"),
    "11:21:43": ("1662", "1034", "ok"),  # light off
    "11:29:24": ("1662", "1034", "low"),  # threshold raised to 1200
    "11:30:20": ("1662", "1034", "ok"),  # back to 1032
}


async def test_water_level_as_the_fountain_shows_it(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient
) -> None:
    """Every light seen on the fountain, replayed: off, yellow, red."""
    # The first capture gives lowWater 1032 and lackWater 850.
    await _setup(hass)
    with FIXTURE_FOUNTAIN_WATER.open(encoding="utf-8") as file:
        records = [json.loads(line) for line in file]
    seen = set()
    for index, record in enumerate(records):
        async_fire_mqtt_message(hass, record["topic"], json.dumps(record["payload"]))
        hms = record["hms"]
        if hms not in _WATER_STEPS or (
            index + 1 < len(records) and records[index + 1]["hms"] == hms
        ):
            continue
        await hass.async_block_till_done()
        weight, water, level = _WATER_STEPS[hms]
        assert _state(hass, "sensor.dockstream_weight_on_scale") == weight, hms
        expected = (water, level) if water else ("unknown", "unknown")
        actual = (
            _state(hass, "sensor.dockstream_water"),
            _state(hass, "sensor.dockstream_water_level"),
        )
        assert actual == expected, hms
        low = _state(hass, "binary_sensor.dockstream_water_low")
        assert low == (
            STATE_UNKNOWN if level is None else STATE_ON if level != "ok" else STATE_OFF
        ), hms
        seen.add(hms)
    assert seen == set(_WATER_STEPS)


async def test_water_used_today(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, freezer: FrozenDateTimeFactory
) -> None:
    """Of the water level tests only the 40 g taken out step by step count;
    no full day yet, so no estimate how long the water lasts."""
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to("2026-12-18 12:00:00+00:00")
    await _setup(hass, FIXTURE_FOUNTAIN_WATER)
    used = hass.states.get("sensor.dockstream_water_used_today")
    assert used is not None
    assert used.state == "40"
    assert used.attributes["state_class"] == "total"
    assert used.attributes["last_reset"] == "2026-12-18T00:00:00+01:00"
    assert _state(hass, "sensor.dockstream_water_lasts") == "unknown"
    for key in ("water_drunk_today", "water_evaporated_today", "drinks_today"):
        sensor = hass.states.get(f"sensor.dockstream_{key}")
        assert sensor is not None
        assert sensor.attributes["state_class"] == "total"
        assert sensor.attributes["last_reset"] == "2026-12-18T00:00:00+01:00"
        # Taken out while filling it: neither drunk nor evaporated.
        assert sensor.state == "0"
    last = hass.states.get("sensor.dockstream_last_drink")
    assert last is not None
    assert last.state == "unknown"
    assert last.attributes["amount"] is None


def test_days_the_water_lasts() -> None:
    water = WaterScale(
        weight=2228,
        sample_ts=1797580000000,
        history={
            "2026-12-12": 500,
            "2026-12-13": 6,
            "2026-12-14": 6,
            "2026-12-15": 100,
            "2026-12-16": 200,
            "2026-12-17": 300,
        },
        started="2026-12-12",
    )
    state = DeviceState(water=water, day_of=lambda ms: "2026-12-18")
    # 1600 g of water, 750 g until the pump stops, 200 g a day (the last
    # three full days).
    assert plwf116.water_days_left(state) == 3.8
    state.attributes["lackWater"] = 1000
    assert plwf116.water_days_left(state) == 3.0
    water.weight = 1400
    assert plwf116.water_days_left(state) == 0
    # Only the first, partial day so far.
    water.history = {"2026-12-12": 500}
    assert plwf116.water_days_left(state) is None
    assert plwf116.water_days_left(DeviceState(water=WaterScale(weight=1628))) is None


async def test_pump_stop_threshold_from_the_cloud(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient
) -> None:
    """lackWater comes only in DEVICE_CONFIG_SYNC; its lowWater is ignored."""
    await _setup(hass)
    async_fire_mqtt_message(hass, EVENT_POST, _scale(1528, 1797450000000))
    await hass.async_block_till_done()
    # 900 g of water: above the pump stop at 850 g.
    assert _state(hass, "sensor.dockstream_water_level") == "low"

    sync = {
        "cmd": "DEVICE_CONFIG_SYNC",
        "msgId": "sync",
        "lowWater": 1100,
        "lackWater": 950,
    }
    service_sub = f"dl/{FOUNTAIN_MODEL}/{FOUNTAIN_SERIAL}/device/service/sub"
    async_fire_mqtt_message(hass, service_sub, json.dumps(sync))
    await hass.async_block_till_done()
    level = hass.states.get("sensor.dockstream_water_level")
    assert level is not None
    assert level.state == "too_low"
    assert level.attributes["low_water"] == 1032
    assert level.attributes["pump_stop"] == 950


async def test_water_low(hass: HomeAssistant, mqtt_mock: MqttMockHAClient) -> None:
    await _setup(hass)
    entity_id = "binary_sensor.dockstream_water_low"

    async_fire_mqtt_message(hass, EVENT_POST, _scale(1600, 1797450000000))
    await hass.async_block_till_done()
    assert _state(hass, entity_id) == STATE_ON

    # Threshold lowered from Home Assistant: sent alone, shown at once.
    sent = answer_commands(hass, mqtt_mock, iter([0]), SERVICE_POST)
    await hass.services.async_call(
        NUMBER_DOMAIN,
        SERVICE_SET_VALUE,
        {
            ATTR_ENTITY_ID: "number.dockstream_low_water_threshold",
            ATTR_VALUE: 900,
        },
        blocking=True,
    )
    assert commands(sent, "ATTR_SET_SERVICE") == [{"lowWater": 900}]
    assert _state(hass, "number.dockstream_low_water_threshold") == "900.0"
    assert _state(hass, entity_id) == STATE_OFF

    # Container lifted: the scale says nothing about the water.
    async_fire_mqtt_message(hass, EVENT_POST, _scale(0, 1797450001000))
    await hass.async_block_till_done()
    assert _state(hass, entity_id) == STATE_UNKNOWN
    assert _state(hass, "sensor.dockstream_water") == "unknown"


async def test_filter_reset(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, freezer: FrozenDateTimeFactory
) -> None:
    """The due date is computed as the app did in the capture."""
    await hass.config.async_set_time_zone("Europe/Berlin")
    # The reset in the capture: 16 Dec 19:05:59 local time.
    freezer.move_to("2026-12-16 18:05:59+00:00")
    await _setup(hass)
    sent = answer_commands(hass, mqtt_mock, iter([0, 0]), SERVICE_POST)

    await hass.services.async_call(
        BUTTON_DOMAIN,
        SERVICE_PRESS,
        {ATTR_ENTITY_ID: "button.dockstream_reset_filter"},
        blocking=True,
    )
    await hass.services.async_call(
        NUMBER_DOMAIN,
        SERVICE_SET_VALUE,
        {
            ATTR_ENTITY_ID: "number.dockstream_filter_replacement_interval",
            ATTR_VALUE: 30,
        },
        blocking=True,
    )
    await hass.services.async_call(
        BUTTON_DOMAIN,
        SERVICE_PRESS,
        {ATTR_ENTITY_ID: "button.dockstream_reset_filter"},
        blocking=True,
    )

    assert commands(sent, "ATTR_SET_SERVICE") == [
        # 14 days, what the app sent: 27 Dec 00:00 local time.
        {"filterNextReplacementTimestamp": 1798326000000},
        # 30 days: 12 Jan 00:00 local time, due on 15 Jan.
        {"filterNextReplacementTimestamp": 1799708400000},
    ]
    assert _state(hass, "sensor.dockstream_filter_replacement_due") == (
        "2027-01-14T23:00:00+00:00"
    )


@pytest.mark.parametrize(
    ("reset", "days", "sent"),
    [
        # Every date the app sent to the fountain (docs/protocol-fountain.md).
        (date(2026, 12, 16), 14, "2026-12-27"),
        (date(2026, 12, 18), 14, "2026-12-29"),
        (date(2026, 12, 18), 16, "2026-12-31"),
        (date(2026, 12, 18), 20, "2027-01-04"),
    ],
)
async def test_filter_date_as_the_app_sends_it(
    hass: HomeAssistant, reset: date, days: int, sent: str
) -> None:
    await hass.config.async_set_time_zone("Europe/Berlin")
    reminder = plwf116.filter_reminder_from(reset, days)
    assert reminder.isoformat() == f"{sent}T00:00:00+01:00"
    state = DeviceState(
        attributes={"filterNextReplacementTimestamp": int(reminder.timestamp()) * 1000}
    )
    due = plwf116.filter_due(state)
    assert due is not None
    assert due.date() == reset + timedelta(days=days)


async def test_filter_interval_is_kept(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient
) -> None:
    """Kept in Home Assistant: usable before the fountain is heard, and
    still there after a reload."""
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    entity_id = "number.dockstream_filter_replacement_interval"
    assert _state(hass, entity_id) == "14"

    await hass.services.async_call(
        NUMBER_DOMAIN,
        SERVICE_SET_VALUE,
        {ATTR_ENTITY_ID: entity_id, ATTR_VALUE: 21},
        blocking=True,
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert _state(hass, entity_id) == "21"


async def test_last_restart(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, freezer: FrozenDateTimeFactory
) -> None:
    """The first start event of a boot counts: 0.3.62 sends a second one
    with "other" right after it, before the first heartbeat."""
    freezer.move_to("2026-12-16 18:00:00+00:00")
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    for ts, topic, payload in load_capture(FIXTURE_FOUNTAIN_UPDATE):
        freezer.move_to(datetime.fromtimestamp(ts, UTC))
        async_fire_mqtt_message(hass, topic, payload)
        await hass.async_block_till_done()
    restart = hass.states.get("sensor.dockstream_last_restart")
    assert restart is not None
    # The last boot arrived at 19:33:02 local time (its own ts is 2.7 min
    # earlier, before the clock was set).
    assert restart.state == "2026-12-16T18:33:02+00:00"
    assert restart.attributes["reason"] == "powerCycle:0x80000"


async def test_a_boot_after_heartbeats_counts_on_its_own(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient
) -> None:
    await _setup(hass)
    # The first capture's last boot: "other", after earlier boots with
    # heartbeats in between.
    restart = hass.states.get("sensor.dockstream_last_restart")
    assert restart is not None
    assert restart.attributes["reason"] == "other"


async def test_calibrate_scale(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient
) -> None:
    """Only with the container lifted, as in the app."""
    await _setup(hass)
    sent = answer_commands(hass, mqtt_mock, iter([0, 1]), SERVICE_POST)
    button = {ATTR_ENTITY_ID: "button.dockstream_calibrate_scale"}
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(
            BUTTON_DOMAIN, SERVICE_PRESS, button, blocking=True
        )
    assert err.value.translation_key == "calibrate_container_on"
    assert commands(sent, "WEIGHT_CLR_SERVICE") == []

    async_fire_mqtt_message(hass, EVENT_POST, _scale(0, 1797450000000))
    await hass.async_block_till_done()
    await hass.services.async_call(BUTTON_DOMAIN, SERVICE_PRESS, button, blocking=True)
    assert commands(sent, "WEIGHT_CLR_SERVICE") == [{"threshold": 550}]

    # Refused: said so.
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(
            BUTTON_DOMAIN, SERVICE_PRESS, button, blocking=True
        )
    assert err.value.translation_key == "command_rejected"


async def test_network_errors_in_the_diagnostics(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient
) -> None:
    """What went wrong while the fountain was away, newest 20."""
    entry = await _setup(hass)
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    log = diagnostics["device_log"]
    assert len(log) == 20
    assert {entry["type"] for entry in log} == {"NET_CONNECT_ERR"}
    assert {entry["event"] for entry in log} >= {"WIFI_CONNECT_ERR"}
    assert all(entry["time"].startswith("2026-12-16T") for entry in log)
    assert FOUNTAIN_SERIAL not in repr(diagnostics)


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
