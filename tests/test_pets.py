"""Pet list from the cloud's PET_PROFILE_SERVICE."""

import itertools
import json

from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_mqtt_message,
)
from pytest_homeassistant_custom_component.typing import MqttMockHAClient

from homeassistant.core import HomeAssistant

from custom_components.petlibro_mqtt.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.petlibro_mqtt.protocol import (
    DeviceState,
    Pet,
    parse_message,
    pets_from_profile,
)
from tests.fake_device import setup_with_capture
from tests.replay import MODEL, SERIAL

SERVICE_SUB = f"dl/{MODEL}/{SERIAL}/device/service/sub"
SERVICE_POST = f"dl/{MODEL}/{SERIAL}/device/service/post"
SENSOR = "sensor.luma_pets"


_MSG_IDS = itertools.count()


def _profile(*pets: dict) -> str:
    # A fresh msgId each time: identical messages are dropped as duplicates.
    return json.dumps(
        {
            "pets": list(pets),
            "code": 0,
            "cmd": "PET_PROFILE_SERVICE",
            "ts": 1,
            "msgId": f"c0ffee{next(_MSG_IDS)}",
        }
    )


CAT_A = {"id": 1000001, "name": "Cat A", "embeddings": []}
CAT_B = {"id": 1000002, "name": "Cat B", "embeddings": [[0.1, 0.2], [0.3, 0.4]]}


def test_parse_profile() -> None:
    message = parse_message(SERVICE_SUB, _profile(CAT_A, CAT_B, {"name": "no id"}))
    assert pets_from_profile(message) == (
        Pet(1000001, "Cat A", 0),
        Pet(1000002, "Cat B", 2),
    )


def test_parse_empty_profile() -> None:
    assert pets_from_profile(parse_message(SERVICE_SUB, _profile())) == ()


def test_ignore_other_messages() -> None:
    # The device's acknowledgement carries no list.
    ack = parse_message(
        SERVICE_POST, json.dumps({"cmd": "PET_PROFILE_SERVICE", "code": 0})
    )
    assert pets_from_profile(ack) is None
    other = parse_message(SERVICE_SUB, json.dumps({"cmd": "ATTR_GET_SERVICE"}))
    assert pets_from_profile(other) is None


def test_pets_survive_storage() -> None:
    state = DeviceState(pets=(Pet(1000001, "Cat A", 3),))
    restored = DeviceState.from_dict(json.loads(json.dumps(state.as_dict())))
    assert restored.pets == state.pets
    assert DeviceState.from_dict({}).pets is None


async def test_pets_sensor(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    await setup_with_capture(hass, config_entry)
    assert hass.states.get(SENSOR).state == "unknown"

    async_fire_mqtt_message(hass, SERVICE_SUB, _profile(CAT_A))
    await hass.async_block_till_done()
    assert hass.states.get(SENSOR).state == "1"

    async_fire_mqtt_message(hass, SERVICE_SUB, _profile(CAT_A, CAT_B))
    await hass.async_block_till_done()
    state = hass.states.get(SENSOR)
    assert state.state == "2"
    assert state.attributes["pets"] == [
        {"id": 1000001, "name": "Cat A", "reference_features": 0},
        {"id": 1000002, "name": "Cat B", "reference_features": 2},
    ]

    diagnostics = await async_get_config_entry_diagnostics(hass, config_entry)
    assert diagnostics["pets"] == {"count": 2, "with_reference_features": 1}
    assert "Cat A" not in json.dumps(diagnostics, default=str)


async def test_pets_restored_after_reload(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    await setup_with_capture(hass, config_entry)
    async_fire_mqtt_message(hass, SERVICE_SUB, _profile(CAT_A, CAT_B))
    await hass.async_block_till_done()

    assert await hass.config_entries.async_reload(config_entry.entry_id)
    await hass.async_block_till_done()
    # The device is unavailable until heard from again, but the list is kept.
    coordinator = config_entry.runtime_data
    assert [pet.name for pet in coordinator.data.pets] == ["Cat A", "Cat B"]
