"""Buttons: commands, replies, errors."""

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
from homeassistant.const import ATTR_ENTITY_ID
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
    assert err.value.translation_placeholders["code"] == "2039"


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
