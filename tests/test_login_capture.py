"""Capture of a device's MQTT login: packets, listener and config flow."""

import asyncio
import contextlib
import socket
import struct
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.typing import MqttMockHAClient

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.petlibro_mqtt.const import (
    CONF_CAMERA_HOST,
    CONF_CLOUD_RELAY,
    CONF_DEVICE_PASSWORD,
    CONF_DEVICE_USERNAME,
    CONF_MODEL,
    CONF_SERIAL,
    DOMAIN,
)
from custom_components.petlibro_mqtt.login_capture import (
    MAX_CONNECTIONS,
    CapturedLogin,
    capture_login,
    device_address,
)
from custom_components.petlibro_mqtt.protocol.mqtt_packets import (
    PacketError,
    model_from_topics,
    parse_connect,
    parse_subscribe,
)
from tests.replay import MODEL, SERIAL

USER = "device-user"
PASSWORD = "0123456789abcdef0123456789abcdef"


def _text(value: str) -> bytes:
    data = value.encode()
    return struct.pack("!H", len(data)) + data


def _packet(kind: int, body: bytes, flags: int = 0) -> bytes:
    length = len(body)
    encoded = bytearray()
    while True:
        byte = length & 0x7F
        length >>= 7
        encoded.append(byte | (0x80 if length else 0))
        if not length:
            break
    return bytes([(kind << 4) | flags]) + bytes(encoded) + body


def connect_body(
    client_id: str = SERIAL,
    username: str | None = USER,
    password: str | None = PASSWORD,
    will: bool = False,
) -> bytes:
    flags = 0x00  # persistent session, like the device
    payload = _text(client_id)
    if will:
        flags |= 0x04
        payload += _text("will/topic") + _text("bye")
    if username is not None:
        flags |= 0x80
        payload += _text(username)
    if password is not None:
        flags |= 0x40
        payload += _text(password)
    return _text("MQTT") + bytes([4, flags]) + struct.pack("!H", 100) + payload


def subscribe_body(*topics: str) -> bytes:
    body = struct.pack("!H", 7)
    for topic in topics:
        body += _text(topic) + bytes([1])
    return body


def test_parse_connect() -> None:
    packet = parse_connect(connect_body(will=True))
    assert packet.client_id == SERIAL
    assert packet.username == USER
    assert packet.password == PASSWORD
    assert packet.keepalive == 100
    assert packet.protocol_level == 4


def test_parse_connect_without_login() -> None:
    packet = parse_connect(connect_body(username=None, password=None))
    assert packet.username is None
    assert packet.password is None


def test_parse_garbage() -> None:
    with pytest.raises(PacketError):
        parse_connect(b"\x00\x04HTTP\x04")
    with pytest.raises(PacketError):
        parse_connect(connect_body()[:-3])


def test_parse_subscribe_and_model() -> None:
    packet = parse_subscribe(
        subscribe_body(
            f"dl/{MODEL}/{SERIAL}/device/+/sub", f"dl/{MODEL}/device/broadcast/sub"
        )
    )
    assert packet.packet_id == 7
    assert model_from_topics(packet.topics, SERIAL) == MODEL
    assert model_from_topics(("other/topic",), SERIAL) is None


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def _device(port: int, client_id: str, subscribe: bool = True) -> bytes:
    """Connect like the device; return the CONNACK."""
    for _ in range(50):
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            break
        except OSError:
            await asyncio.sleep(0.02)
    writer.write(_packet(1, connect_body(client_id)))
    await writer.drain()
    answer = await reader.readexactly(4)
    if subscribe and answer[3] == 0:
        writer.write(
            _packet(8, subscribe_body(f"dl/{MODEL}/{client_id}/device/+/sub"), 2)
        )
        await writer.drain()
        await reader.read(64)
    writer.close()
    return answer


@pytest.mark.enable_socket
@pytest.mark.allow_hosts(["127.0.0.1"])
@pytest.mark.usefixtures("socket_enabled")
async def test_capture_login() -> None:
    port = _free_port()
    capture = asyncio.create_task(
        capture_login(
            port,
            timeout=5,
            accept=lambda packet: packet.client_id.startswith("LB"),
            host="127.0.0.1",
        )
    )
    # Something else first: refused, capture goes on.
    assert (await _device(port, "not-a-device"))[3] == 5
    assert (await _device(port, SERIAL))[3] == 0
    assert await capture == CapturedLogin(SERIAL, USER, PASSWORD, MODEL)


@pytest.mark.enable_socket
@pytest.mark.allow_hosts(["127.0.0.1"])
@pytest.mark.usefixtures("socket_enabled")
async def test_capture_times_out() -> None:
    with pytest.raises(TimeoutError):
        await capture_login(_free_port(), timeout=0.2, host="127.0.0.1")


LOGIN = CapturedLogin(SERIAL, USER, PASSWORD, MODEL, "192.0.2.50")


@pytest.mark.parametrize(
    ("peer", "address"),
    [
        (("192.0.2.50", 51234), "192.0.2.50"),
        (("::ffff:192.0.2.50", 51234, 0, 0), "192.0.2.50"),
        (("fe80::1%eth0", 51234, 0, 2), "fe80::1"),
        (("127.0.0.1", 51234), None),
        (("::1", 51234, 0, 0), None),
        (None, None),
        (("not an address", 1), None),
    ],
)
def test_device_address(peer, address) -> None:
    assert device_address(peer) == address


async def _capture_flow(hass: HomeAssistant, outcome) -> dict:
    """Run the flow up to the end of the waiting step."""

    async def fake_capture(port, timeout=600, accept=None, host=None):
        assert port == 18831
        if isinstance(outcome, BaseException):
            raise outcome
        assert accept is not None
        return outcome

    with (
        patch(
            "custom_components.petlibro_mqtt.config_flow.capture_login", fake_capture
        ),
        patch(
            "custom_components.petlibro_mqtt.config_flow.async_get_source_ip",
            return_value="192.0.2.10",
        ),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "capture"}
        )
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "capture"
        assert result["description_placeholders"]["ip"] == "192.0.2.10"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"port": 18831}
        )
        assert result["type"] is FlowResultType.SHOW_PROGRESS
        await hass.async_block_till_done()
        return await hass.config_entries.flow.async_configure(result["flow_id"])


async def test_capture_creates_device(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient
) -> None:
    with patch("custom_components.petlibro_mqtt.async_setup_entry", return_value=True):
        result = await _capture_flow(hass, LOGIN)
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "capture_done"
        assert result["description_placeholders"]["password"] == PASSWORD
        # The sender is suggested as the camera address, not saved by itself.
        (field,) = result["data_schema"].schema
        assert field == CONF_CAMERA_HOST
        assert field.description == {"suggested_value": "192.0.2.50"}
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_MODEL: MODEL, CONF_SERIAL: SERIAL}
    assert result["options"] == {
        CONF_CLOUD_RELAY: False,
        CONF_DEVICE_USERNAME: USER,
        CONF_DEVICE_PASSWORD: PASSWORD,
    }


async def test_capture_saves_the_camera_address(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient
) -> None:
    with patch("custom_components.petlibro_mqtt.async_setup_entry", return_value=True):
        result = await _capture_flow(hass, LOGIN)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_CAMERA_HOST: " 192.0.2.50 "}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["options"][CONF_CAMERA_HOST] == "192.0.2.50"


async def test_capture_updates_existing_device(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, config_entry: MockConfigEntry
) -> None:
    with patch("custom_components.petlibro_mqtt.async_setup_entry", return_value=True):
        result = await _capture_flow(hass, LOGIN)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_CAMERA_HOST: "192.0.2.50"}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "login_saved"
    assert config_entry.options[CONF_DEVICE_PASSWORD] == PASSWORD
    assert config_entry.options[CONF_CAMERA_HOST] == "192.0.2.50"


async def test_capture_of_a_device_without_camera(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient
) -> None:
    """The fountain has no camera: nothing to fill in, only to confirm."""
    fountain = CapturedLogin(
        "WF04" + SERIAL[4:], USER, PASSWORD, "PLWF116", "192.0.2.51"
    )
    with patch("custom_components.petlibro_mqtt.async_setup_entry", return_value=True):
        result = await _capture_flow(hass, fountain)
        assert result["step_id"] == "capture_done"
        assert not result["data_schema"].schema
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_CAMERA_HOST not in result["options"]


async def test_capture_unknown_model(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient
) -> None:
    result = await _capture_flow(hass, CapturedLogin(SERIAL, USER, PASSWORD, "PLXX9"))
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_supported"


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (TimeoutError(), "capture_timeout"),
        (OSError(98, "in use"), "capture_port_error"),
    ],
)
async def test_capture_fails(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, error, reason
) -> None:
    result = await _capture_flow(hass, error)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == reason


@pytest.mark.enable_socket
@pytest.mark.allow_hosts(["127.0.0.1"])
@pytest.mark.usefixtures("socket_enabled")
async def test_capture_takes_few_connections_at_once() -> None:
    """Idle connections (a scan) do not tie up the listener beyond a limit."""
    port = _free_port()
    capture = asyncio.create_task(capture_login(port, timeout=5, host="127.0.0.1"))
    idle = []
    for _ in range(50):
        try:
            idle.append(await asyncio.open_connection("127.0.0.1", port))
            break
        except OSError:
            await asyncio.sleep(0.02)
    for _ in range(MAX_CONNECTIONS - 1):
        idle.append(await asyncio.open_connection("127.0.0.1", port))
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    # One too many: closed at once, nothing read.
    assert await asyncio.wait_for(reader.read(1), 1) == b""
    writer.close()
    for _, idle_writer in idle:
        idle_writer.close()
    capture.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await capture
