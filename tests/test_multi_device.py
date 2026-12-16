"""Several devices of one model, and the Pets entry across them."""

from collections.abc import Callable
import itertools
import json
from typing import Any
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_mqtt_message,
    async_fire_time_changed,
)
from pytest_homeassistant_custom_component.typing import MqttMockHAClient

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.petlibro_mqtt import async_remove_config_entry_device
from custom_components.petlibro_mqtt.cloud_mqtt import CloudStatus
from custom_components.petlibro_mqtt.const import (
    CONF_CLOUD_RELAY,
    CONF_DEVICE_PASSWORD,
    CONF_DEVICE_USERNAME,
    CONF_ENTRY_TYPE,
    CONF_MODEL,
    CONF_SERIAL,
    DOMAIN,
    ENTRY_TYPE_PETS,
)
from tests.replay import MODEL, SERIAL, device_messages

SERIAL_2 = "LB0102030000CAFEF00D"
_MSG_IDS = itertools.count()

CAT_A = {"id": 1000001, "name": "Cat A", "embeddings": []}
CAT_B = {"id": 1000002, "name": "Cat B", "embeddings": [[0.1], [0.2]]}


def _heartbeat(serial: str) -> tuple[str, str]:
    return (
        f"dl/{MODEL}/{serial}/device/heart/post",
        json.dumps({"cmd": "HEARTBEAT", "msgId": f"h{next(_MSG_IDS)}", "ts": 1}),
    )


def _profile(serial: str, *pets: dict) -> tuple[str, str]:
    return (
        f"dl/{MODEL}/{serial}/device/service/sub",
        json.dumps(
            {
                "pets": list(pets),
                "code": 0,
                "cmd": "PET_PROFILE_SERVICE",
                "msgId": f"p{next(_MSG_IDS)}",
            }
        ),
    )


async def _fire(hass: HomeAssistant, *messages: tuple[str, str]) -> None:
    for topic, payload in messages:
        async_fire_mqtt_message(hass, topic, payload)
    await hass.async_block_till_done()


def _device_entry(hass: HomeAssistant, serial: str, **options: Any) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=f"Luma {serial[-4:]}",
        unique_id=serial,
        data={CONF_MODEL: MODEL, CONF_SERIAL: serial},
        options=options,
    )
    entry.add_to_hass(hass)
    return entry


def _pets_entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Pets",
        unique_id=ENTRY_TYPE_PETS,
        data={CONF_ENTRY_TYPE: ENTRY_TYPE_PETS},
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
def luma_1(config_entry: MockConfigEntry) -> MockConfigEntry:
    """The capture's Luma, set up first."""
    return config_entry


@pytest.fixture
def luma_2(hass: HomeAssistant, luma_1: MockConfigEntry) -> MockConfigEntry:
    """A second Luma, added after the first."""
    return _device_entry(hass, SERIAL_2)


async def _setup_all(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Load the integration: every entry of the domain comes up."""
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def test_two_lumas_are_independent(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    luma_1: MockConfigEntry,
    luma_2: MockConfigEntry,
    device_registry: dr.DeviceRegistry,
) -> None:
    await _setup_all(hass, luma_1)
    # The second device of a model gets the end of its serial number.
    first = device_registry.async_get_device_by_identifier(
        (DOMAIN, SERIAL), luma_1.entry_id
    )
    second = device_registry.async_get_device_by_identifier(
        (DOMAIN, SERIAL_2), luma_2.entry_id
    )
    assert first.name == "Luma"
    assert second.name == "Luma F00D"

    # Only the first one talks.
    for _, topic, payload in device_messages():
        async_fire_mqtt_message(hass, topic, payload)
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.luma_connectivity").state == "on"
    assert hass.states.get("binary_sensor.luma_f00d_connectivity").state == "off"
    assert hass.states.get("sensor.luma_f00d_activity").state == "unavailable"

    await _fire(hass, _heartbeat(SERIAL_2))
    assert hass.states.get("binary_sensor.luma_f00d_connectivity").state == "on"


async def test_pets_entry_is_offered_once(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, luma_1: MockConfigEntry
) -> None:
    await _setup_all(hass, luma_1)
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)

    await _fire(hass, _heartbeat(SERIAL), _profile(SERIAL, CAT_A))
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert len(flows) == 1
    assert flows[0]["context"]["source"] == config_entries.SOURCE_INTEGRATION_DISCOVERY

    result = await hass.config_entries.flow.async_configure(flows[0]["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_ENTRY_TYPE: ENTRY_TYPE_PETS}
    await hass.async_block_till_done()
    assert hass.states.get("sensor.cat_a_last_visit_luma").state == "unknown"
    assert hass.states.get("sensor.cat_a_last_visit").state == "unknown"

    # Not offered again.
    await _fire(hass, _profile(SERIAL, CAT_A, CAT_B))
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    # No options for the Pets entry.
    pets = hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, ENTRY_TYPE_PETS)
    assert not pets.supports_options


async def test_one_device_per_pet_across_lumas(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    luma_1: MockConfigEntry,
    luma_2: MockConfigEntry,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
) -> None:
    pets_entry = _pets_entry(hass)
    await _setup_all(hass, luma_1)
    await _fire(
        hass,
        _heartbeat(SERIAL),
        _heartbeat(SERIAL_2),
        _profile(SERIAL, CAT_A),
        _profile(SERIAL_2, CAT_A, CAT_B),
    )
    devices = dr.async_entries_for_config_entry(device_registry, pets_entry.entry_id)
    assert sorted(device.name for device in devices) == ["Cat A", "Cat B"]
    # Cat A: sensors from both Lumas plus the summaries, on one device.
    assert hass.states.get("sensor.cat_a_last_visit_luma").state == "unknown"
    assert hass.states.get("sensor.cat_a_last_visit_luma_f00d").state == "unknown"
    assert hass.states.get("sensor.cat_a_visits_today").state == "0"
    assert hass.states.get("sensor.cat_b_recognition_features_luma_f00d").state == "2"
    assert hass.states.get("sensor.cat_b_last_visit_luma") is None
    cat_a = device_registry.async_get_device_by_identifier(
        (DOMAIN, "pet_1000001"), pets_entry.entry_id
    )
    # 4 summaries + 8 sensors from each Luma.
    assert len(er.async_entries_for_device(entity_registry, cat_a.id)) == 20

    # Cat A unbound from the second Luma: only that Luma's sensors go.
    await _fire(hass, _profile(SERIAL_2, CAT_B))
    assert entity_registry.async_get("sensor.cat_a_last_visit_luma_f00d") is None
    assert hass.states.get("sensor.cat_a_last_visit_luma").state == "unknown"

    # A bound pet cannot be deleted by hand.
    assert not await async_remove_config_entry_device(hass, pets_entry, cat_a)

    # Cat B unbound everywhere: its device goes.
    await _fire(hass, _profile(SERIAL_2))
    assert (
        device_registry.async_get_device_by_identifier(
            (DOMAIN, "pet_1000002"), pets_entry.entry_id
        )
        is None
    )
    assert (
        entity_registry.async_get("sensor.cat_b_recognition_features_luma_f00d") is None
    )

    # Renamed in the app.
    await _fire(hass, _profile(SERIAL, {**CAT_A, "name": "Cat A2"}))
    cat_a = device_registry.async_get_device_by_identifier(
        (DOMAIN, "pet_1000001"), pets_entry.entry_id
    )
    assert cat_a.name == "Cat A2"


def _event(serial: str, payload: dict) -> tuple[str, str]:
    return (
        f"dl/{MODEL}/{serial}/device/event/post",
        json.dumps({**payload, "msgId": f"e{next(_MSG_IDS)}"}),
    )


def _visit(serial: str, pet_id: int, start_ms: int, duration: int) -> tuple[str, str]:
    return _event(
        serial,
        {
            "cmd": "PET_POTTY_EVENT",
            "startTime": start_ms,
            "duration": duration,
            "petId": pet_id,
            "petImgId": "x_full.jpg",
            "videoState": 6,
        },
    )


def _detection(serial: str, ts_ms: int, grams: float) -> tuple[str, str]:
    return _event(
        serial,
        {
            "cmd": "AI_DETECTION_EVENTS",
            "ts": ts_ms,
            "results": [{"type": "cat", "obsWeight": grams, "reidScore": 70}],
        },
    )


async def test_visits_per_pet(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    luma_1: MockConfigEntry,
    luma_2: MockConfigEntry,
    freezer,
) -> None:
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to("2026-12-15 20:00:00+01:00")
    _pets_entry(hass)
    await _setup_all(hass, luma_1)
    start = int(dt_util.parse_datetime("2026-12-15T19:00:00+01:00").timestamp() * 1000)
    await _fire(
        hass,
        _heartbeat(SERIAL),
        _heartbeat(SERIAL_2),
        _profile(SERIAL, CAT_A),
        _profile(SERIAL_2, CAT_A),
        # Entering (light), inside, and a detection long before: only the
        # ones during the visit count, below 100 g is ignored.
        _detection(SERIAL, start - 600_000, 9999),
        _detection(SERIAL, start - 1000, 6),
        _detection(SERIAL, start + 4000, 4520),
        _detection(SERIAL, start + 12000, 4530),
        _detection(SERIAL, start + 20000, 4540),
        _visit(SERIAL, 1000001, start, 15),
    )
    assert hass.states.get("sensor.cat_a_last_visit_luma").state == (
        "2026-12-15T18:00:00+00:00"
    )
    assert hass.states.get("sensor.cat_a_visits_today_luma").state == "1"
    assert hass.states.get("sensor.cat_a_last_visit_duration_luma").state == "15"
    assert hass.states.get("sensor.cat_a_weight_luma").state == "4.53"
    assert hass.states.get("sensor.cat_a_last_visit_luma_f00d").state == "unknown"
    assert hass.states.get("sensor.cat_a_visits_today_luma_f00d").state == "0"

    # The same event again (resent) does not count twice; a later visit on
    # the other Luma adds to the summary.
    await _fire(
        hass,
        _visit(SERIAL, 1000001, start, 15),
        _visit(SERIAL_2, 1000001, start + 3_600_000, 40),
    )
    assert hass.states.get("sensor.cat_a_visits_today_luma").state == "1"
    assert hass.states.get("sensor.cat_a_visits_today").state == "2"
    assert hass.states.get("sensor.cat_a_last_visit").state == (
        "2026-12-15T19:00:00+00:00"
    )
    # No detection during that visit: no weight from it.
    assert hass.states.get("sensor.cat_a_weight_luma_f00d").state == "unknown"

    # Daily counts can go down within a day (late findings): state class
    # total with the start of the local day as last_reset, so a drop is a
    # negative change in the statistics, not a new cycle.
    for entity_id in ("sensor.cat_a_visits_today", "sensor.cat_a_visits_today_luma"):
        attributes = hass.states.get(entity_id).attributes
        assert attributes["state_class"] == "total"
        assert attributes["last_reset"] == "2026-12-15T00:00:00+01:00"

    # Midnight (local time): today starts at 0, the last visit stays.
    freezer.move_to("2026-12-15 23:59:30+01:00")
    await _fire(hass, _heartbeat(SERIAL), _heartbeat(SERIAL_2))
    assert hass.states.get("sensor.cat_a_visits_today").state == "2"
    freezer.move_to("2026-12-16 00:00:02+01:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.cat_a_visits_today").state == "0"
    assert hass.states.get("sensor.cat_a_visits_today_luma").state == "0"
    # A new day: a new cycle for the statistics.
    attributes = hass.states.get("sensor.cat_a_visits_today").attributes
    assert attributes["last_reset"] == "2026-12-16T00:00:00+01:00"
    assert hass.states.get("sensor.cat_a_weight_luma").state == "4.53"

    # Kept over a restart of the entry.
    await hass.config_entries.async_reload(luma_1.entry_id)
    await hass.async_block_till_done()
    await _fire(hass, _heartbeat(SERIAL))
    assert hass.states.get("sensor.cat_a_last_visit_duration_luma").state == "15"
    freezer.move_to("2026-12-16 08:00:00+01:00")
    await _fire(
        hass, _heartbeat(SERIAL), _visit(SERIAL, 1000001, start + 86_400_000, 9)
    )
    assert hass.states.get("sensor.cat_a_visits_today_luma").state == "1"


async def test_pets_kept_while_a_device_is_not_loaded(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    luma_1: MockConfigEntry,
    luma_2: MockConfigEntry,
    device_registry: dr.DeviceRegistry,
) -> None:
    pets_entry = _pets_entry(hass)
    await _setup_all(hass, luma_1)
    await _fire(hass, _profile(SERIAL, CAT_A), _profile(SERIAL_2, CAT_B))
    assert await hass.config_entries.async_unload(luma_2.entry_id)
    await hass.async_block_till_done()

    # The first Luma drops Cat A; the second is not loaded and may still know
    # Cat B, so nothing about Cat B goes, and Cat A waits too.
    await _fire(hass, _profile(SERIAL))
    names = sorted(
        device.name
        for device in dr.async_entries_for_config_entry(
            device_registry, pets_entry.entry_id
        )
    )
    assert names == ["Cat A", "Cat B"]
    assert hass.states.get("sensor.cat_b_last_visit").state == "unavailable"


async def test_deleted_device_leaves_the_pets(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    luma_1: MockConfigEntry,
    luma_2: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    _pets_entry(hass)
    await _setup_all(hass, luma_1)
    await _fire(
        hass,
        _heartbeat(SERIAL),
        _profile(SERIAL, CAT_A),
        _profile(SERIAL_2, CAT_A),
    )
    assert entity_registry.async_get("sensor.cat_a_last_visit_luma_f00d")

    assert await hass.config_entries.async_remove(luma_2.entry_id)
    await hass.async_block_till_done()
    assert entity_registry.async_get("sensor.cat_a_last_visit_luma_f00d") is None
    assert hass.states.get("sensor.cat_a_last_visit_luma").state == "unknown"


class _FakeConnection:
    instances: list["_FakeConnection"] = []

    def __init__(self, **kwargs: Any) -> None:
        self.on_message: Callable[[str, bytes], None] = kwargs["on_message"]
        self.on_status: Callable[[CloudStatus], None] = kwargs["on_status"]
        self.client_id: str = kwargs["client_id"]
        self.address = None
        self.last_error = None
        _FakeConnection.instances.append(self)

    def start(self) -> None:
        self.on_status(CloudStatus.CONNECTED)

    def stop(self) -> None:
        pass

    def publish(self, topic: str, payload: bytes) -> bool:
        return True


async def test_broadcast_reaches_the_broker_once(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient
) -> None:
    """Every relay gets the cloud's broadcast; it is passed on only once."""
    options = {
        CONF_CLOUD_RELAY: True,
        CONF_DEVICE_USERNAME: "u",
        CONF_DEVICE_PASSWORD: "p",
    }
    first = _device_entry(hass, SERIAL, **options)
    _device_entry(hass, SERIAL_2, **options)
    _FakeConnection.instances.clear()
    with patch(
        "custom_components.petlibro_mqtt.relay.CloudConnection", _FakeConnection
    ):
        await _setup_all(hass, first)
        # The entries start concurrently: find each relay by its serial.
        relays = {relay.client_id: relay for relay in _FakeConnection.instances}
        relay_1, relay_2 = relays[SERIAL], relays[SERIAL_2]
        mqtt_mock.async_publish.reset_mock()
        broadcast = f"dl/{MODEL}/device/broadcast/sub"
        payload = b'{"cmd":"BROADCAST_TEST","msgId":"b1"}'
        for relay in (relay_1, relay_2):
            await hass.async_add_executor_job(relay.on_message, broadcast, payload)
        # Each relay's own messages still go through.
        for relay, serial in ((relay_1, SERIAL), (relay_2, SERIAL_2)):
            await hass.async_add_executor_job(
                relay.on_message, f"dl/{MODEL}/{serial}/device/ntp/sub", b"{}"
            )
        await hass.async_block_till_done()
        topics = [call.args[0] for call in mqtt_mock.async_publish.call_args_list]
        assert topics.count(broadcast) == 1
        assert f"dl/{MODEL}/{SERIAL}/device/ntp/sub" in topics
        assert f"dl/{MODEL}/{SERIAL_2}/device/ntp/sub" in topics
        for entry in hass.config_entries.async_entries(DOMAIN):
            assert await hass.config_entries.async_unload(entry.entry_id)


async def test_stale_pet_sensors_are_removed_on_start(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    luma_1: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    device_registry: dr.DeviceRegistry,
) -> None:
    """A pet unbound while the Pets entry was not loaded is cleaned up."""
    pets_entry = _pets_entry(hass)
    await _setup_all(hass, luma_1)
    await _fire(hass, _heartbeat(SERIAL), _profile(SERIAL, CAT_A))
    assert entity_registry.async_get("sensor.cat_a_last_visit_luma")

    assert await hass.config_entries.async_unload(pets_entry.entry_id)
    await _fire(hass, _profile(SERIAL))
    assert await hass.config_entries.async_setup(pets_entry.entry_id)
    await hass.async_block_till_done()
    assert entity_registry.async_get("sensor.cat_a_last_visit_luma") is None
    assert not dr.async_entries_for_config_entry(device_registry, pets_entry.entry_id)


async def test_pet_sensors_follow_device_rename(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    luma_1: MockConfigEntry,
    device_registry: dr.DeviceRegistry,
) -> None:
    _pets_entry(hass)
    await _setup_all(hass, luma_1)
    await _fire(hass, _heartbeat(SERIAL), _profile(SERIAL, CAT_A))
    state = hass.states.get("sensor.cat_a_last_visit_luma")
    assert state.attributes["friendly_name"] == "Cat A Last visit (Luma)"

    luma = device_registry.async_get_device_by_identifier(
        (DOMAIN, SERIAL), luma_1.entry_id
    )
    device_registry.async_update_device(luma.id, name_by_user="Luma Bath")
    await hass.async_block_till_done()
    state = hass.states.get("sensor.cat_a_last_visit_luma")
    assert state.attributes["friendly_name"] == "Cat A Last visit (Luma Bath)"
