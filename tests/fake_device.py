"""A fake device that answers commands published through the MQTT mock."""

from collections.abc import Iterator
import json
from typing import Any

from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_mqtt_message,
)
from pytest_homeassistant_custom_component.typing import MqttMockHAClient

from homeassistant.core import HomeAssistant

from tests.replay import MODEL, SERIAL, device_messages

SERVICE_POST = f"dl/{MODEL}/{SERIAL}/device/service/post"
EVENT_POST = f"dl/{MODEL}/{SERIAL}/device/event/post"
SERVICE_SUB = f"dl/{MODEL}/{SERIAL}/device/service/sub"
ANSWERED = ("DEVICE_EXECUTE_SERVICE", "ATTR_SET_SERVICE", "WEIGHT_CLR_SERVICE")


def answer_commands(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    codes: Iterator[int],
    service_post: str = SERVICE_POST,
) -> list[dict[str, Any]]:
    """Answer every execute/set command with the next code; return what was sent."""
    sent: list[dict[str, Any]] = []

    async def publish(topic: str, payload: str, *args: Any, **kwargs: Any) -> None:
        data = json.loads(payload)
        sent.append(data)
        if data["cmd"] not in ANSWERED:
            return
        reply = {"cmd": data["cmd"], "msgId": data["msgId"], "code": next(codes)}
        hass.loop.call_soon(
            async_fire_mqtt_message, hass, service_post, json.dumps(reply)
        )

    mqtt_mock.async_publish.side_effect = publish
    return sent


async def setup_with_capture(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Set up the entry and replay the first capture."""
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    for _, topic, payload in device_messages():
        async_fire_mqtt_message(hass, topic, payload)
    await hass.async_block_till_done()


def commands(sent: list[dict[str, Any]], cmd: str) -> list[dict[str, Any]]:
    """Sent payloads of one command, without cmd/ts/msgId."""
    return [
        {k: v for k, v in message.items() if k not in ("cmd", "ts", "msgId")}
        for message in sent
        if message["cmd"] == cmd
    ]
