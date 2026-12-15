"""Settings: switches, selects, numbers."""

import json

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_mqtt_message,
)
from pytest_homeassistant_custom_component.typing import MqttMockHAClient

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
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from tests.fake_device import (
    EVENT_POST,
    SERVICE_POST,
    SERVICE_SUB,
    answer_commands,
    commands,
    setup_with_capture,
)
from tests.replay import FIXTURE_APP_SLEEP, load_capture


async def test_switch(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    await setup_with_capture(hass, config_entry)
    entity_id = "switch.luma_waste_cover_assist"
    assert hass.states.get(entity_id).state == STATE_OFF
    sent = answer_commands(hass, mqtt_mock, iter([0]))

    await hass.services.async_call(
        SWITCH_DOMAIN, SERVICE_TURN_ON, {ATTR_ENTITY_ID: entity_id}, blocking=True
    )
    await hass.async_block_till_done()

    assert commands(sent, "ATTR_SET_SERVICE") == [{"enableAdsorption": True}]
    assert hass.states.get(entity_id).state == STATE_ON
    # The full state is read back to confirm.
    assert [m["cmd"] for m in sent] == ["ATTR_SET_SERVICE", "ATTR_GET_SERVICE"]


async def test_switch_rejected(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    await setup_with_capture(hass, config_entry)
    entity_id = "switch.luma_child_lock"
    answer_commands(hass, mqtt_mock, iter([1001]))
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(
            SWITCH_DOMAIN, SERVICE_TURN_ON, {ATTR_ENTITY_ID: entity_id}, blocking=True
        )
    assert err.value.translation_key == "command_rejected"
    assert hass.states.get(entity_id).state == STATE_OFF


async def test_manual_odor_control_is_not_config(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    await setup_with_capture(hass, config_entry)
    sent = answer_commands(hass, mqtt_mock, iter([0]))
    await hass.services.async_call(
        SWITCH_DOMAIN,
        SERVICE_TURN_OFF,
        {ATTR_ENTITY_ID: "switch.luma_manual_odor_control"},
        blocking=True,
    )
    assert commands(sent, "ATTR_SET_SERVICE") == [{"manualDeodorizationSwitch": False}]


async def test_manual_odor_control_follows_the_run(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    """The timed shut-off ends the run without a manualDeodorizationSwitch push."""
    await setup_with_capture(hass, config_entry)
    entity_id = "switch.luma_manual_odor_control"
    answer_commands(hass, mqtt_mock, iter([0]))
    await hass.services.async_call(
        SWITCH_DOMAIN, SERVICE_TURN_ON, {ATTR_ENTITY_ID: entity_id}, blocking=True
    )
    push = {
        "cmd": "ATTR_PUSH_EVENT",
        "deodorizationStateOn": True,
        "actDeodorizationMode": "MANUAL",
        "msgId": "on",
    }
    async_fire_mqtt_message(hass, EVENT_POST, json.dumps(push))
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == STATE_ON

    push |= {"deodorizationStateOn": False, "msgId": "off"}
    async_fire_mqtt_message(hass, EVENT_POST, json.dumps(push))
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == STATE_OFF


async def test_select_nested_field(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    await setup_with_capture(hass, config_entry)
    entity_id = "select.luma_pet_recognition_sensitivity"
    assert hass.states.get(entity_id).state == "low"  # reidThreshold 0.75
    sent = answer_commands(hass, mqtt_mock, iter([0]))

    await hass.services.async_call(
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        {ATTR_ENTITY_ID: entity_id, ATTR_OPTION: "high"},
        blocking=True,
    )

    assert commands(sent, "ATTR_SET_SERVICE") == [{"petAlgo": {"reidThreshold": 0.55}}]
    assert hass.states.get(entity_id).state == "high"
    coordinator = config_entry.runtime_data
    # The other petAlgo values are kept.
    assert coordinator.data.get_field("petAlgo.detThreshold") == 0.4


async def test_select_states(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    await setup_with_capture(hass, config_entry)
    assert hass.states.get("select.luma_cleaning_mode").state == "auto"
    assert hass.states.get("select.luma_odor_control_mode").state == "smart"
    assert hass.states.get("select.luma_odor_control_fan_speed").state == "low"
    assert hass.states.get("select.luma_odor_control_shut_off_after").state == "5"
    assert hass.states.get("select.luma_night_vision").state == "black_white"


async def test_number_scaled(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    await setup_with_capture(hass, config_entry)
    entity_id = "number.luma_cleaning_delay"
    assert hass.states.get(entity_id).state == "3.0"  # autoDelaySec 180
    sent = answer_commands(hass, mqtt_mock, iter([0]))

    await hass.services.async_call(
        NUMBER_DOMAIN,
        SERVICE_SET_VALUE,
        {ATTR_ENTITY_ID: entity_id, ATTR_VALUE: 5},
        blocking=True,
    )

    assert commands(sent, "ATTR_SET_SERVICE") == [{"autoDelaySec": 300}]
    assert hass.states.get(entity_id).state == "5.0"


async def test_odor_control_after_cleaning_duration(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    await setup_with_capture(hass, config_entry)
    entity_id = "number.luma_odor_control_after_cleaning_duration"
    state = hass.states.get(entity_id)
    assert state.state == "2.0"  # durationAfterDeodorization 2
    assert (state.attributes["min"], state.attributes["max"]) == (2, 5)
    sent = answer_commands(hass, mqtt_mock, iter([0]))

    await hass.services.async_call(
        NUMBER_DOMAIN,
        SERVICE_SET_VALUE,
        {ATTR_ENTITY_ID: entity_id, ATTR_VALUE: 4},
        blocking=True,
    )

    assert commands(sent, "ATTR_SET_SERVICE") == [{"durationAfterDeodorization": 4}]
    assert hass.states.get(entity_id).state == "4.0"


async def test_volume(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    await setup_with_capture(hass, config_entry)
    assert hass.states.get("number.luma_volume").state == "39.0"


async def test_time_shown_in_local_time(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to("2026-12-13 12:00:00+00:00")
    await setup_with_capture(hass, config_entry)
    # sleepStartTimeUtc 02:00, cameraEndTimeUtc 21:04 in the capture.
    assert hass.states.get("time.luma_sleep_mode_start").state == "03:00:00"
    assert hass.states.get("time.luma_camera_active_until").state == "22:04:00"
    assert hass.states.get("select.luma_camera_active_hours").state == "custom"


async def test_set_time_sends_local_and_utc(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to("2026-07-01 12:00:00+00:00")  # summer: UTC+2
    await setup_with_capture(hass, config_entry)
    entity_id = "time.luma_odor_control_schedule_start"
    sent = answer_commands(hass, mqtt_mock, iter([0]))

    await hass.services.async_call(
        TIME_DOMAIN,
        SERVICE_SET_VALUE,
        {ATTR_ENTITY_ID: entity_id, ATTR_TIME: "08:30:00"},
        blocking=True,
    )

    assert commands(sent, "ATTR_SET_SERVICE") == [
        {"deodorizationStartTime": "08:30", "deodorizationStartTimeUtc": "06:30"}
    ]
    assert hass.states.get(entity_id).state == "08:30:00"


async def test_settings_changed_in_the_app(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    """Replay the app changing sleep mode; HA follows each accepted command."""
    await setup_with_capture(hass, config_entry)
    seen: list[tuple[str, str]] = []
    for _, topic, payload in load_capture(FIXTURE_APP_SLEEP):
        if not topic.startswith("dl/"):
            continue
        async_fire_mqtt_message(hass, topic, payload)
        await hass.async_block_till_done()
        current = (
            hass.states.get("switch.luma_sleep_mode").state,
            hass.states.get("select.luma_sleep_mode_hours").state,
        )
        if not seen or seen[-1] != current:
            seen.append(current)
    # Off, on with times, on all day (sleepModeType 1), off again.
    assert seen == [
        (STATE_OFF, "custom"),
        (STATE_ON, "custom"),
        (STATE_ON, "all_day"),
        (STATE_OFF, "all_day"),
    ]


async def test_app_setting_needs_accepting_reply(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    await setup_with_capture(hass, config_entry)
    entity_id = "switch.luma_child_lock"
    command = {"cmd": "ATTR_SET_SERVICE", "disableHardwareButton": True, "code": 0}
    for msg_id, code, expected in (("a", 1001, STATE_OFF), ("b", 0, STATE_ON)):
        async_fire_mqtt_message(
            hass, SERVICE_SUB, json.dumps(command | {"msgId": msg_id})
        )
        await hass.async_block_till_done()
        assert hass.states.get(entity_id).state == STATE_OFF
        reply = {"cmd": "ATTR_SET_SERVICE", "msgId": msg_id, "code": code}
        async_fire_mqtt_message(hass, SERVICE_POST, json.dumps(reply))
        await hass.async_block_till_done()
        assert hass.states.get(entity_id).state == expected


async def test_cloud_messages_do_not_mark_online(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    async_fire_mqtt_message(
        hass,
        SERVICE_SUB,
        json.dumps({"cmd": "ATTR_SET_SERVICE", "volume": 1, "msgId": "x"}),
    )
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.luma_connectivity").state == STATE_OFF
