"""Cloud relay inside the integration, with a fake cloud connection."""

from collections.abc import Callable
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

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util

from custom_components.petlibro_mqtt.cloud_mqtt import CloudStatus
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
from custom_components.petlibro_mqtt.diagnostics import (
    async_get_config_entry_diagnostics,
)
from tests.replay import MODEL, SERIAL

HEART_POST = f"dl/{MODEL}/{SERIAL}/device/heart/post"
SERVICE_SUB = f"dl/{MODEL}/{SERIAL}/device/service/sub"
NTP_SUB = f"dl/{MODEL}/{SERIAL}/device/ntp/sub"
OTA_SUB = f"dl/{MODEL}/{SERIAL}/device/ota/sub"
BROADCAST_SUB = f"dl/{MODEL}/device/broadcast/sub"
SENSOR = "sensor.luma_cloud_relay"


class FakeConnection:
    """Stands in for CloudConnection; the test drives it."""

    instances: list["FakeConnection"] = []

    def __init__(self, **kwargs: Any) -> None:
        self.kwargs = kwargs
        self.on_message: Callable[[str, bytes], None] = kwargs["on_message"]
        self.on_status: Callable[[CloudStatus], None] = kwargs["on_status"]
        self.status = CloudStatus.DISCONNECTED
        self.published: list[tuple[str, bytes]] = []
        self.started = False
        self.stopped = False
        self.address = "192.0.2.1"
        self.last_error = None
        FakeConnection.instances.append(self)

    def start(self) -> None:
        self.started = True
        self.set_status(CloudStatus.CONNECTING)

    def stop(self) -> None:
        self.stopped = True

    def publish(self, topic: str, payload: bytes) -> bool:
        if self.status is not CloudStatus.CONNECTED:
            return False
        self.published.append((topic, payload))
        return True

    def set_status(self, status: CloudStatus) -> None:
        self.status = status
        self.on_status(status)


@pytest.fixture(autouse=True)
def fake_connection() -> Any:
    FakeConnection.instances.clear()
    with patch("custom_components.petlibro_mqtt.relay.CloudConnection", FakeConnection):
        yield


@pytest.fixture
def relay_entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Luma BEEF",
        unique_id=SERIAL,
        data={CONF_MODEL: MODEL, CONF_SERIAL: SERIAL},
        options={
            CONF_CLOUD_RELAY: True,
            CONF_DEVICE_USERNAME: "device-user",
            CONF_DEVICE_PASSWORD: "device-pass",
        },
    )
    entry.add_to_hass(hass)
    return entry


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> FakeConnection:
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    return FakeConnection.instances[-1]


async def test_no_relay_without_option(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert FakeConnection.instances == []
    assert hass.states.get(SENSOR).state == "off"


async def test_relay_logs_in_as_device(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, relay_entry: MockConfigEntry
) -> None:
    connection = await _setup(hass, relay_entry)
    assert connection.started
    kwargs = connection.kwargs
    assert kwargs["client_id"] == SERIAL
    assert kwargs["username"] == "device-user"
    assert kwargs["password"] == "device-pass"
    assert sorted(kwargs["subscriptions"]) == sorted(
        [
            f"dl/{MODEL}/{SERIAL}/device/{channel}/sub"
            for channel in ("service", "event", "ntp", "config", "system")
        ]
        + [BROADCAST_SUB]
    )
    assert OTA_SUB not in kwargs["subscriptions"]
    base = f"dl/{MODEL}/{SERIAL}"
    assert kwargs["unsubscriptions"] == [
        OTA_SUB,
        # Wildcards the device may have left in the shared cloud session.
        f"{base}/device/+/sub",
        f"{base}/device/#",
        f"{base}/#",
    ]
    assert kwargs["host"] == "mqtt.us.petlibro.com"
    assert hass.states.get(SENSOR).state == "connecting"


async def test_advanced_options(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, relay_entry: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        relay_entry,
        options={
            **relay_entry.options,
            CONF_ADVANCED: {
                CONF_CLOUD_HOST: "broker.example",
                CONF_CLOUD_KEY_PINS: "pinA, pinB",
            },
        },
    )
    connection = await _setup(hass, relay_entry)
    assert connection.kwargs["host"] == "broker.example"
    assert connection.kwargs["pins"] == ("pinA", "pinB")


async def test_uplink_to_cloud(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, relay_entry: MockConfigEntry
) -> None:
    connection = await _setup(hass, relay_entry)
    payload = json.dumps({"cmd": "HEARTBEAT", "msgId": "1", "ts": 1})

    # Not connected yet: dropped, not queued.
    async_fire_mqtt_message(hass, HEART_POST, payload)
    await hass.async_block_till_done()
    assert connection.published == []

    connection.set_status(CloudStatus.CONNECTED)
    await hass.async_block_till_done()
    assert hass.states.get(SENSOR).state == "connected"
    async_fire_mqtt_message(hass, HEART_POST, payload)
    await hass.async_block_till_done()
    assert connection.published == [(HEART_POST, payload.encode())]

    # A retained message is stored on the broker, not sent by the device now.
    async_fire_mqtt_message(hass, HEART_POST, payload, retain=True)
    await hass.async_block_till_done()
    assert connection.published == [(HEART_POST, payload.encode())]

    diagnostics = await async_get_config_entry_diagnostics(hass, relay_entry)
    relay = diagnostics["cloud_relay"]
    assert relay["status"] == "connected"
    assert relay["uplink_count"] == 1
    assert relay["dropped_count"] == 2
    assert "device-pass" not in json.dumps(diagnostics, default=str)
    assert "device-user" not in json.dumps(diagnostics, default=str)


async def test_downlink_to_device(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, relay_entry: MockConfigEntry
) -> None:
    connection = await _setup(hass, relay_entry)
    mqtt_mock.async_publish.reset_mock()
    payload = b'{"cmd":"NTP","msgId":"2"}'
    for topic in (NTP_SUB, BROADCAST_SUB, OTA_SUB, "dl/other/topic"):
        # Comes from paho's thread in real life.
        await hass.async_add_executor_job(connection.on_message, topic, payload)
    await hass.async_block_till_done()
    published = [call.args[:3] for call in mqtt_mock.async_publish.call_args_list]
    # QoS 0: nothing the broker could not take now is sent after a reconnect.
    assert published == [(NTP_SUB, payload, 0), (BROADCAST_SUB, payload, 0)]


NTP_POST = f"dl/{MODEL}/{SERIAL}/device/ntp/post"


def _time_request(msg_id: str) -> str:
    return json.dumps({"cmd": "NTP", "seq": 1, "ts": 1, "msgId": msg_id})


def _cloud_time_answer(msg_id: str) -> bytes:
    return json.dumps({"cmd": "NTP", "code": 0, "msgId": msg_id}).encode()


def _time_answers(mqtt_mock: MqttMockHAClient) -> list[str]:
    """msgIds of the time answers published to the device."""
    return [
        json.loads(call.args[1])["msgId"]
        for call in mqtt_mock.async_publish.call_args_list
        if call.args[0] == NTP_SUB
    ]


async def test_connected_cloud_answers_the_time_request(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    relay_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The cloud answers; the integration does not answer as well."""
    connection = await _setup(hass, relay_entry)
    await hass.async_add_executor_job(connection.set_status, CloudStatus.CONNECTED)
    await hass.async_block_till_done()
    mqtt_mock.async_publish.reset_mock()
    async_fire_mqtt_message(hass, NTP_POST, _time_request("req-1"))
    await hass.async_block_till_done()
    assert _time_answers(mqtt_mock) == []
    await hass.async_add_executor_job(
        connection.on_message, NTP_SUB, _cloud_time_answer("req-1")
    )
    await hass.async_block_till_done()
    assert _time_answers(mqtt_mock) == ["req-1"]
    # No second answer when the fallback time has passed.
    freezer.tick(timedelta(seconds=10))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert _time_answers(mqtt_mock) == ["req-1"]


@pytest.mark.parametrize(
    "status",
    [
        # Before the first connection, or DNS/network failure (ends as
        # disconnected), login refused, certificate mismatch.
        CloudStatus.CONNECTING,
        CloudStatus.DISCONNECTED,
        CloudStatus.AUTH_FAILED,
        CloudStatus.CERTIFICATE_MISMATCH,
    ],
)
async def test_time_request_answered_locally_without_cloud(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    relay_entry: MockConfigEntry,
    status: CloudStatus,
) -> None:
    """Without a working cloud the integration answers at once."""
    connection = await _setup(hass, relay_entry)
    await hass.async_add_executor_job(connection.set_status, status)
    await hass.async_block_till_done()
    mqtt_mock.async_publish.reset_mock()
    async_fire_mqtt_message(hass, NTP_POST, _time_request("req-1"))
    await hass.async_block_till_done()
    assert _time_answers(mqtt_mock) == ["req-1"]
    # A late answer of the cloud (it came back) is not passed on as well.
    await hass.async_add_executor_job(
        connection.on_message, NTP_SUB, _cloud_time_answer("req-1")
    )
    await hass.async_block_till_done()
    assert _time_answers(mqtt_mock) == ["req-1"]


async def test_silent_cloud_falls_back_to_local_answer(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    relay_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Connected, but the cloud does not answer: the integration does."""
    connection = await _setup(hass, relay_entry)
    await hass.async_add_executor_job(connection.set_status, CloudStatus.CONNECTED)
    await hass.async_block_till_done()
    mqtt_mock.async_publish.reset_mock()
    async_fire_mqtt_message(hass, NTP_POST, _time_request("req-1"))
    await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=4))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert _time_answers(mqtt_mock) == []
    freezer.tick(timedelta(seconds=2))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert _time_answers(mqtt_mock) == ["req-1"]
    # The cloud's late answer is dropped.
    await hass.async_add_executor_job(
        connection.on_message, NTP_SUB, _cloud_time_answer("req-1")
    )
    await hass.async_block_till_done()
    assert _time_answers(mqtt_mock) == ["req-1"]
    # After a reconnect the device asks again: a new request, answered again.
    async_fire_mqtt_message(hass, NTP_POST, _time_request("req-2"))
    await hass.async_block_till_done()
    await hass.async_add_executor_job(
        connection.on_message, NTP_SUB, _cloud_time_answer("req-2")
    )
    await hass.async_block_till_done()
    assert _time_answers(mqtt_mock) == ["req-1", "req-2"]


async def test_unload_cancels_the_time_fallback(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    relay_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    connection = await _setup(hass, relay_entry)
    await hass.async_add_executor_job(connection.set_status, CloudStatus.CONNECTED)
    await hass.async_block_till_done()
    async_fire_mqtt_message(hass, NTP_POST, _time_request("req-1"))
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(relay_entry.entry_id)
    await hass.async_block_till_done()
    mqtt_mock.async_publish.reset_mock()
    freezer.tick(timedelta(seconds=10))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert _time_answers(mqtt_mock) == []


async def test_late_actions_are_dropped(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, relay_entry: MockConfigEntry
) -> None:
    """Actions the cloud kept while the relay was off do not run hours late."""
    connection = await _setup(hass, relay_entry)
    mqtt_mock.async_publish.reset_mock()
    now = int(dt_util.utcnow().timestamp() * 1000)

    def command(cmd: str, age: int, msg_id: str) -> bytes:
        payload = {"cmd": cmd, "action": "CLEAN", "ts": now - age * 1000}
        return json.dumps({**payload, "msgId": msg_id}).encode()

    late_clean = command("DEVICE_EXECUTE_SERVICE", 1482, "1")
    fresh_clean = command("DEVICE_EXECUTE_SERVICE", 5, "2")
    late_setting = command("ATTR_SET_SERVICE", 1482, "3")
    for payload in (late_clean, fresh_clean, late_setting):
        await hass.async_add_executor_job(connection.on_message, SERVICE_SUB, payload)
    await hass.async_block_till_done()
    published = [call.args[1] for call in mqtt_mock.async_publish.call_args_list]
    assert published == [fresh_clean, late_setting]
    diagnostics = await async_get_config_entry_diagnostics(hass, relay_entry)
    assert diagnostics["cloud_relay"]["stale_action_count"] == 1


async def test_unverifiable_starts_are_dropped(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, relay_entry: MockConfigEntry
) -> None:
    """A start without a send time, or through the broadcast, is not passed on."""
    connection = await _setup(hass, relay_entry)
    mqtt_mock.async_publish.reset_mock()

    def command(action: str, msg_id: str) -> bytes:
        payload = {"cmd": "DEVICE_EXECUTE_SERVICE", "action": action}
        return json.dumps({**payload, "msgId": msg_id}).encode()

    no_time_clean = command("CLEAN", "1")
    no_time_stop = command("STOP_CLEAN", "2")
    await hass.async_add_executor_job(connection.on_message, SERVICE_SUB, no_time_clean)
    await hass.async_add_executor_job(connection.on_message, SERVICE_SUB, no_time_stop)
    await hass.async_add_executor_job(
        connection.on_message, BROADCAST_SUB, command("EMPTY", "3")
    )
    await hass.async_block_till_done()
    published = [call.args[1] for call in mqtt_mock.async_publish.call_args_list]
    assert published == [no_time_stop]
    diagnostics = await async_get_config_entry_diagnostics(hass, relay_entry)
    assert diagnostics["cloud_relay"]["stale_action_count"] == 2


async def test_cloud_commands_reach_the_coordinator(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, relay_entry: MockConfigEntry
) -> None:
    """Relayed commands go to the local broker; nothing is sent back up."""
    connection = await _setup(hass, relay_entry)
    connection.set_status(CloudStatus.CONNECTED)
    async_fire_mqtt_message(
        hass, SERVICE_SUB, json.dumps({"cmd": "ATTR_GET_SERVICE", "msgId": "3"})
    )
    await hass.async_block_till_done()
    assert connection.published == []


@pytest.mark.parametrize(
    ("status", "issue"),
    [
        (CloudStatus.AUTH_FAILED, "cloud_auth_failed"),
        (CloudStatus.CERTIFICATE_MISMATCH, "cloud_certificate_mismatch"),
    ],
)
async def test_problem_creates_repair_issue(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    relay_entry: MockConfigEntry,
    issue_registry: ir.IssueRegistry,
    status: CloudStatus,
    issue: str,
) -> None:
    connection = await _setup(hass, relay_entry)
    issue_id = f"{issue}_{relay_entry.entry_id}"
    connection.set_status(status)
    await hass.async_block_till_done()
    assert hass.states.get(SENSOR).state == status.value
    assert issue_registry.async_get_issue(DOMAIN, issue_id)

    connection.set_status(CloudStatus.CONNECTED)
    await hass.async_block_till_done()
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is None

    connection.set_status(status)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(relay_entry.entry_id)
    await hass.async_block_till_done()
    assert connection.stopped
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is None


async def test_session_conflict_raises_issue(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    relay_entry: MockConfigEntry,
    issue_registry: ir.IssueRegistry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The cloud keeps dropping the relay: something else uses the serial."""
    connection = await _setup(hass, relay_entry)
    issue_id = f"cloud_session_conflict_{relay_entry.entry_id}"
    for _ in range(2):
        connection.set_status(CloudStatus.CONNECTED)
        await hass.async_block_till_done()
        freezer.tick(timedelta(seconds=20))
        connection.set_status(CloudStatus.CONNECTING)
        await hass.async_block_till_done()
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is None

    connection.set_status(CloudStatus.CONNECTED)
    await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=20))
    connection.set_status(CloudStatus.CONNECTING)
    await hass.async_block_till_done()
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is not None

    # A connection that holds for ten minutes clears it.
    connection.set_status(CloudStatus.CONNECTED)
    await hass.async_block_till_done()
    freezer.tick(timedelta(minutes=11))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is None


async def test_long_connections_are_no_conflict(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    relay_entry: MockConfigEntry,
    issue_registry: ir.IssueRegistry,
    freezer: FrozenDateTimeFactory,
) -> None:
    connection = await _setup(hass, relay_entry)
    for _ in range(4):
        connection.set_status(CloudStatus.CONNECTED)
        await hass.async_block_till_done()
        freezer.tick(timedelta(minutes=2))
        connection.set_status(CloudStatus.CONNECTING)
        await hass.async_block_till_done()
    issue_id = f"cloud_session_conflict_{relay_entry.entry_id}"
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is None


async def test_nothing_from_the_cloud_after_unload(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, relay_entry: MockConfigEntry
) -> None:
    """Late callbacks from paho's thread create no issue and send nothing."""
    connection = await _setup(hass, relay_entry)
    assert await hass.config_entries.async_unload(relay_entry.entry_id)
    await hass.async_block_till_done()
    mqtt_mock.async_publish.reset_mock()
    connection.on_status(CloudStatus.AUTH_FAILED)
    await hass.async_add_executor_job(
        connection.on_message, NTP_SUB, b'{"cmd":"NTP","msgId":"late"}'
    )
    await hass.async_block_till_done()
    assert mqtt_mock.async_publish.call_count == 0
    assert not ir.async_get(hass).issues


async def test_refused_login_starts_reauth(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, relay_entry: MockConfigEntry
) -> None:
    connection = await _setup(hass, relay_entry)
    await hass.async_add_executor_job(connection.set_status, CloudStatus.AUTH_FAILED)
    await hass.async_block_till_done()
    flows = [
        flow
        for flow in hass.config_entries.flow.async_progress()
        if flow["context"].get("source") == "reauth"
    ]
    assert len(flows) == 1
    assert flows[0]["context"]["entry_id"] == relay_entry.entry_id


async def test_answer_to_own_state_request_stays_local(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, relay_entry: MockConfigEntry
) -> None:
    """The fountain answers ATTR_GET_SERVICE on event/post. The cloud never
    sent Home Assistant's request and would send it back to the device."""
    connection = await _setup(hass, relay_entry)
    connection.set_status(CloudStatus.CONNECTED)
    await hass.async_block_till_done()
    own = next(
        json.loads(call.args[1])["msgId"]
        for call in mqtt_mock.async_publish.call_args_list
        if '"ATTR_GET_SERVICE"' in call.args[1]
    )
    event_post = f"dl/{MODEL}/{SERIAL}/device/event/post"
    answer = {"cmd": "ATTR_GET_SERVICE", "code": 0, "ts": 1, "lightSwitch": True}

    async_fire_mqtt_message(hass, event_post, json.dumps(answer | {"msgId": own}))
    await hass.async_block_till_done()
    assert connection.published == []
    # The state still takes it.
    assert relay_entry.runtime_data.data.attributes["lightSwitch"] is True

    # An answer to the cloud's own request goes up as before.
    foreign = json.dumps(answer | {"msgId": "from-the-cloud"})
    async_fire_mqtt_message(hass, event_post, foreign)
    await hass.async_block_till_done()
    assert connection.published == [(event_post, foreign.encode())]
