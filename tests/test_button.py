"""Buttons: commands, replies, errors."""

import asyncio
import contextlib
from datetime import timedelta
import json
from typing import Any
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_mqtt_message,
    async_fire_time_changed,
)
from pytest_homeassistant_custom_component.typing import MqttMockHAClient

from homeassistant.components.button import DOMAIN as BUTTON_DOMAIN, SERVICE_PRESS
from homeassistant.const import ATTR_ENTITY_ID, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from tests.fake_device import (
    EVENT_POST,
    SERVICE_POST,
    answer_commands,
    setup_with_capture,
)
from tests.replay import MODEL, SERIAL

_device = answer_commands
_setup = setup_with_capture


async def _press(hass: HomeAssistant, entity_id: str) -> None:
    await hass.services.async_call(
        BUTTON_DOMAIN, SERVICE_PRESS, {ATTR_ENTITY_ID: entity_id}, blocking=True
    )


def _actions(sent: list[dict[str, Any]]) -> list[str]:
    return [m["action"] for m in sent if m["cmd"] == "DEVICE_EXECUTE_SERVICE"]


@pytest.mark.parametrize(
    ("entity_id", "action"),
    [
        ("button.luma_clean", "CLEAN"),
        ("button.luma_level_litter", "LEVELING"),
        ("button.luma_empty_all_litter", "EMPTY"),
    ],
)
async def test_action_buttons(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    config_entry: MockConfigEntry,
    entity_id: str,
    action: str,
) -> None:
    await _setup(hass, config_entry)
    sent = _device(hass, mqtt_mock, iter([0]))
    await _press(hass, entity_id)
    assert _actions(sent) == [action]


async def test_rejected(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    await _setup(hass, config_entry)
    _device(hass, mqtt_mock, iter([2039]))
    with pytest.raises(HomeAssistantError) as err:
        await _press(hass, "button.luma_clean")
    assert err.value.translation_key == "command_rejected"
    assert err.value.translation_placeholders == {
        "command": "CLEAN",
        "code": "2039",
        "detail": "",
    }


async def test_second_reply_is_ignored(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    """The Luma can answer a CLEAN with 0 and then 2058; the first one counts."""
    await _setup(hass, config_entry)
    sent = _device(hass, mqtt_mock, iter([0]))
    await _press(hass, "button.luma_clean")
    late = {"cmd": "DEVICE_EXECUTE_SERVICE", "msgId": sent[-1]["msgId"], "code": 2058}
    async_fire_mqtt_message(hass, SERVICE_POST, json.dumps(late))
    await hass.async_block_till_done()


async def test_no_reply(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    await _setup(hass, config_entry)
    with (
        patch("custom_components.petlibro_mqtt.coordinator.COMMAND_TIMEOUT", 0.05),
        pytest.raises(HomeAssistantError) as err,
    ):
        await _press(hass, "button.luma_clean")
    assert err.value.translation_key == "no_reply"


def _fire_running(hass: HomeAssistant, action: str) -> None:
    async_fire_mqtt_message(
        hass,
        EVENT_POST,
        json.dumps(
            {
                "cmd": "DEVICE_EXECUTE_EVENT",
                "execStep": "EXECUTE_START",
                "action": action,
                "deviceAction": action,
                "msgId": f"start-{action}",
            }
        ),
    )


async def test_cancel_running_action(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    await _setup(hass, config_entry)
    _fire_running(hass, "LEVELING")
    await hass.async_block_till_done()
    sent = _device(hass, mqtt_mock, iter([0]))
    await _press(hass, "button.luma_cancel_current_operation")
    assert _actions(sent) == ["STOP_LEVELING"]


async def test_cancel_unknown_action_tries_all(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    await _setup(hass, config_entry)
    _fire_running(hass, "SOMETHING")
    await hass.async_block_till_done()
    sent = _device(hass, mqtt_mock, iter([2039, 0]))
    await _press(hass, "button.luma_cancel_current_operation")
    assert _actions(sent) == ["STOP_CLEAN", "STOP_EMPTY"]


async def test_cancel_when_idle(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    await _setup(hass, config_entry)
    sent = _device(hass, mqtt_mock, iter([]))
    with pytest.raises(HomeAssistantError) as err:
        await _press(hass, "button.luma_cancel_current_operation")
    assert err.value.translation_key == "nothing_to_cancel"
    assert _actions(sent) == []


async def test_state_requested_when_device_returns(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Coming back online asks for the full state again."""
    await _setup(hass, config_entry)
    sent = _device(hass, mqtt_mock, iter([]))
    freezer.tick(timedelta(minutes=6))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    async_fire_mqtt_message(
        hass,
        f"dl/{MODEL}/{SERIAL}/device/heart/post",
        '{"cmd":"HEARTBEAT","rssi":-50,"msgId":"back"}',
    )
    await hass.async_block_till_done()
    assert [m["cmd"] for m in sent] == ["ATTR_GET_SERVICE"]


def _push(hass: HomeAssistant, **fields: Any) -> None:
    async_fire_mqtt_message(
        hass,
        EVENT_POST,
        json.dumps({"cmd": "ATTR_PUSH_EVENT", "msgId": f"push-{fields}", **fields}),
    )


async def test_start_refused_without_current_state(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    """After a restart the saved state is not enough to start the drum."""
    await _setup(hass, config_entry)
    assert await hass.config_entries.async_reload(config_entry.entry_id)
    await hass.async_block_till_done()
    # Not heard from since the reload: the buttons are unavailable, and the
    # coordinator (cards, automations through it) refuses a start too.
    assert hass.states.get("button.luma_clean").state == STATE_UNAVAILABLE
    coordinator = config_entry.runtime_data
    sent = _device(hass, mqtt_mock, iter([0, 0, 0]))
    with pytest.raises(HomeAssistantError) as err:
        await coordinator.async_execute("CLEAN")
    assert err.value.translation_key == "state_unknown"
    assert _actions(sent) == []
    # A stop is still tried, with every STOP_* (the saved action may be old).
    await coordinator.async_cancel()
    assert _actions(sent) == ["STOP_CLEAN"]
    # Once the device is heard from, the start works.
    _push(hass, rssi=-50)
    await hass.async_block_till_done()
    await _press(hass, "button.luma_clean")
    assert _actions(sent) == ["STOP_CLEAN", "CLEAN"]


async def test_start_refused_with_cat_inside(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    await _setup(hass, config_entry)
    _push(hass, weightPottyPetState=True)
    await hass.async_block_till_done()
    sent = _device(hass, mqtt_mock, iter([0]))
    for entity_id in (
        "button.luma_clean",
        "button.luma_level_litter",
        "button.luma_empty_all_litter",
    ):
        with pytest.raises(HomeAssistantError) as err:
            await _press(hass, entity_id)
        assert err.value.translation_key == "cat_inside"
    assert _actions(sent) == []
    _push(hass, weightPottyPetState=False)
    await hass.async_block_till_done()
    await _press(hass, "button.luma_clean")
    assert _actions(sent) == ["CLEAN"]


async def test_start_refused_while_running(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    await _setup(hass, config_entry)
    _fire_running(hass, "LEVELING")
    await hass.async_block_till_done()
    sent = _device(hass, mqtt_mock, iter([0]))
    with pytest.raises(HomeAssistantError) as err:
        await _press(hass, "button.luma_clean")
    assert err.value.translation_key == "operation_running"
    # The stop is not held back by the start checks.
    await _press(hass, "button.luma_cancel_current_operation")
    assert _actions(sent) == ["STOP_LEVELING"]


async def test_starts_need_the_bin(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    await _setup(hass, config_entry)
    _push(hass, rubbishInplaceState=False)
    await hass.async_block_till_done()
    sent = _device(hass, mqtt_mock, iter([0]))
    # The device refuses every start without the bin, leveling too.
    for entity_id in (
        "button.luma_clean",
        "button.luma_empty_all_litter",
        "button.luma_level_litter",
    ):
        with pytest.raises(HomeAssistantError) as err:
            await _press(hass, entity_id)
        assert err.value.translation_key == "waste_bin_missing"
    assert _actions(sent) == []
    _push(hass, rubbishInplaceState=True)
    await hass.async_block_till_done()
    await _press(hass, "button.luma_level_litter")
    assert _actions(sent) == ["LEVELING"]


async def test_one_start_at_a_time_and_cancel_does_not_wait(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    await _setup(hass, config_entry)
    with patch("custom_components.petlibro_mqtt.coordinator.COMMAND_TIMEOUT", 5):
        # The device does not answer the first press.
        first = asyncio.ensure_future(_press(hass, "button.luma_clean"))
        for _ in range(20):
            await asyncio.sleep(0)
        assert not first.done()
        with pytest.raises(HomeAssistantError) as err:
            await _press(hass, "button.luma_empty_all_litter")
        assert err.value.translation_key == "command_pending"
        # Cancel answers at once instead of queueing behind the press.
        async with asyncio.timeout(1):
            with pytest.raises(HomeAssistantError) as err:
                await _press(hass, "button.luma_cancel_current_operation")
        assert err.value.translation_key == "nothing_to_cancel"
        assert not first.done()
        first.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await first


async def test_failed_stop_does_not_mark_the_regular_end_as_stopped(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    """A refused STOP must not make the clean's normal end look stopped."""
    await _setup(hass, config_entry)
    before = hass.states.get("sensor.luma_last_cleaning").state
    _fire_running(hass, "CLEAN")
    await hass.async_block_till_done()
    _device(hass, mqtt_mock, iter([2039]))
    with pytest.raises(HomeAssistantError) as err:
        await _press(hass, "button.luma_cancel_current_operation")
    assert err.value.translation_key == "command_rejected"
    # The clean runs on and ends normally.
    async_fire_mqtt_message(
        hass,
        EVENT_POST,
        json.dumps(
            {
                "cmd": "DEVICE_EXECUTE_EVENT",
                "execStep": "EXECUTE_END",
                "action": "CLEAN",
                "deviceAction": "CLEAN",
                "execTime": 1_797_400_000_000,
                "msgId": "end-clean",
            }
        ),
    )
    await hass.async_block_till_done()
    after = hass.states.get("sensor.luma_last_cleaning").state
    assert after != before
    assert after.startswith("2026-12-16")


async def test_stop_without_answer_is_forgotten(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    await _setup(hass, config_entry)
    _fire_running(hass, "CLEAN")
    await hass.async_block_till_done()
    coordinator = config_entry.runtime_data
    with (
        patch("custom_components.petlibro_mqtt.coordinator.COMMAND_TIMEOUT", 0.05),
        pytest.raises(HomeAssistantError),
    ):
        await coordinator.async_cancel()
    assert not coordinator.data._stop_requested


async def test_commands_without_broker_are_not_queued(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    """Not sent at all, so it cannot run after the broker is back."""
    await _setup(hass, config_entry)
    coordinator = config_entry.runtime_data
    coordinator._async_mqtt_connection_changed(False)
    mqtt_mock.async_publish.reset_mock()
    with pytest.raises(HomeAssistantError) as err:
        await coordinator.async_set({"enableSound": True})
    assert err.value.translation_key == "broker_disconnected"
    assert mqtt_mock.async_publish.call_count == 0


async def test_commands_go_with_qos_0_and_replies_match_the_command(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    await _setup(hass, config_entry)
    coordinator = config_entry.runtime_data
    sent = _device(hass, mqtt_mock, iter([0]))
    original = mqtt_mock.async_publish.side_effect

    async def publish(topic: str, payload: str, qos: int = 0, *args, **kwargs):
        if qos != 0:
            raise AssertionError(f"QoS {qos} for {topic}")
        # A reply with the same msgId but for another command first: no match.
        msg_id = json.loads(payload)["msgId"]
        async_fire_mqtt_message(
            hass,
            SERVICE_POST,
            json.dumps({"cmd": "ATTR_SET_SERVICE", "msgId": msg_id, "code": 1}),
        )
        await original(topic, payload, qos, *args, **kwargs)

    mqtt_mock.async_publish.side_effect = publish
    await coordinator.async_execute("CLEAN")
    assert _actions(sent) == ["CLEAN"]
