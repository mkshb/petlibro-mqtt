"""Camera entity: live view and still pictures from the device's camera."""

import asyncio
import time
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_mqtt_message,
)
from pytest_homeassistant_custom_component.typing import MqttMockHAClient

from homeassistant.components.camera import CameraEntityFeature, async_get_image
from homeassistant.components.repairs import repairs_flow_manager
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component

from custom_components.petlibro_mqtt.const import (
    CONF_CAMERA_HOST,
    CONF_MODEL,
    CONF_SERIAL,
    DOMAIN,
)
from custom_components.petlibro_mqtt.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.petlibro_mqtt.kalay.assembler import VideoFrame
from custom_components.petlibro_mqtt.kalay.client import KalayError
from tests.replay import MODEL, SERIAL, device_messages

CAMERA = "camera.luma_camera"
HOST = "192.0.2.10"


class FakeClient:
    """Stands in for KalayClient."""

    calls: list[tuple[str, str]] = []
    error: Exception | None = None

    def __init__(self, host: str, uid: str) -> None:
        self.host, self.uid = host, uid

    async def async_fetch_keyframe(self, timeout: float) -> bytes:
        FakeClient.calls.append((self.host, self.uid))
        if FakeClient.error:
            raise FakeClient.error
        return b"\x00\x00\x00\x01\x65keyframe"


@pytest.fixture(autouse=True)
def fake_camera():
    FakeClient.calls = []
    FakeClient.error = None
    with (
        patch("custom_components.petlibro_mqtt.camera.KalayClient", FakeClient),
        patch(
            "custom_components.petlibro_mqtt.camera.keyframe_to_jpeg",
            lambda data: b"jpeg:" + data[-8:],
        ),
    ):
        yield


async def _setup(hass: HomeAssistant, options: dict) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Luma BEEF",
        unique_id=SERIAL,
        data={CONF_MODEL: MODEL, CONF_SERIAL: SERIAL},
        options=options,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    # The capture contains DEVICE_START_EVENT with the (sanitized) camera UID.
    for _, topic, payload in device_messages():
        async_fire_mqtt_message(hass, topic, payload)
    await hass.async_block_till_done()
    return entry


async def test_picture(hass: HomeAssistant, mqtt_mock: MqttMockHAClient) -> None:
    entry = await _setup(hass, {CONF_CAMERA_HOST: HOST})
    assert hass.states.get(CAMERA).state != STATE_UNAVAILABLE
    image = await async_get_image(hass, CAMERA)
    assert image.content == b"jpeg:keyframe"
    assert image.content_type == "image/jpeg"
    host, uid = FakeClient.calls[0]
    assert host == HOST
    assert len(uid) == 20
    # A second request within IMAGE_MAX_AGE reuses the picture.
    await async_get_image(hass, CAMERA)
    assert len(FakeClient.calls) == 1
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["state"]["camera_uid"] == "**REDACTED**"
    assert diagnostics["entry"]["options"][CONF_CAMERA_HOST] == "**REDACTED**"


async def test_camera_error_keeps_no_picture(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient
) -> None:
    await _setup(hass, {CONF_CAMERA_HOST: HOST})
    FakeClient.error = KalayError("no answer")
    with pytest.raises(HomeAssistantError):
        await async_get_image(hass, CAMERA)


async def test_unavailable_without_address(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient
) -> None:
    await _setup(hass, {})
    assert hass.states.get(CAMERA).state == STATE_UNAVAILABLE


class FakeStream:
    """Stands in for CameraStream: a running live view with a key frame."""

    def __init__(self, name, host, uid) -> None:
        self.host, self.uid = host, uid
        self.active = True
        self.last_keyframe = b"\x00\x00\x00\x01\x65livekey!"
        self.last_keyframe_at = time.monotonic()
        self.stopped = False

    async def async_url(self) -> str:
        return "http://127.0.0.1:1/token.ts"

    async def async_stop(self) -> None:
        self.stopped = True


async def test_live_view(hass: HomeAssistant, mqtt_mock: MqttMockHAClient) -> None:
    with patch("custom_components.petlibro_mqtt.CameraStream", FakeStream):
        entry = await _setup(hass, {CONF_CAMERA_HOST: HOST})
        camera = hass.data["camera"].get_entity(CAMERA)
        assert camera.supported_features & CameraEntityFeature.STREAM
        assert await camera.stream_source() == "http://127.0.0.1:1/token.ts"
        assert camera._stream.host() == HOST
        # The picture comes from the running live view, no extra session.
        image = await async_get_image(hass, CAMERA)
        assert image.content == b"jpeg:livekey!"
        assert FakeClient.calls == []
        stream = camera._stream
        assert await hass.config_entries.async_unload(entry.entry_id)
        assert stream.stopped


async def test_no_stream_without_address(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient
) -> None:
    await _setup(hass, {})
    camera = hass.data["camera"].get_entity(CAMERA)
    assert await camera.stream_source() is None


def _camera_entity(hass: HomeAssistant):
    return hass.data["camera"].get_entity(CAMERA)


async def test_old_picture_is_not_shown_for_ever(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient
) -> None:
    await _setup(hass, {CONF_CAMERA_HOST: HOST})
    assert (await async_get_image(hass, CAMERA)).content == b"jpeg:keyframe"
    camera = _camera_entity(hass)
    FakeClient.error = KalayError("no answer")
    # A failed new picture: the last one stands in while it is not too old.
    camera._image_at -= 120
    assert (await async_get_image(hass, CAMERA)).content == b"jpeg:keyframe"
    camera._image_at -= 600
    with pytest.raises(HomeAssistantError):
        await async_get_image(hass, CAMERA)


class RunningStream(FakeStream):
    """A session that runs (recording), its last key frame a bit old."""

    def __init__(self, name, host, uid) -> None:
        super().__init__(name, host, uid)
        self.last_keyframe_at = time.monotonic() - 60
        self.listeners = []

    def add_listener(self, on_frame):
        self.listeners.append(on_frame)
        asyncio.get_running_loop().call_soon(
            on_frame, VideoFrame(b"\x00\x00\x00\x01\x65nextkey!", True, 1)
        )
        return lambda: self.listeners.remove(on_frame)


async def test_picture_from_the_running_session(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient
) -> None:
    """No second camera session while one runs."""
    with patch("custom_components.petlibro_mqtt.CameraStream", RunningStream):
        await _setup(hass, {CONF_CAMERA_HOST: HOST})
        image = await async_get_image(hass, CAMERA)
    assert image.content == b"jpeg:nextkey!"
    assert FakeClient.calls == []


def _address_issue(hass: HomeAssistant, entry: MockConfigEntry) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(
        DOMAIN, f"camera_address_missing_{entry.entry_id}"
    )


async def test_no_address_issue_with_address(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient
) -> None:
    entry = await _setup(hass, {CONF_CAMERA_HOST: HOST})
    assert _address_issue(hass, entry) is None


async def test_address_entered_from_the_issue(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient
) -> None:
    """Without an address a repair notice asks for it; the fix saves it."""
    entry = await _setup(hass, {})
    issue = _address_issue(hass, entry)
    assert issue is not None
    assert issue.is_fixable
    assert issue.translation_placeholders == {"name": "Luma"}

    assert await async_setup_component(hass, "repairs", {})
    manager = repairs_flow_manager(hass)
    assert manager is not None
    flow = await manager.async_init(DOMAIN, data={"issue_id": issue.issue_id})
    assert flow["step_id"] == "init"
    flow = await manager.async_configure(flow["flow_id"], {CONF_CAMERA_HOST: "  "})
    assert flow["errors"] == {"base": "address_required"}
    flow = await manager.async_configure(flow["flow_id"], {CONF_CAMERA_HOST: HOST})
    assert flow["type"] == "create_entry"
    await hass.async_block_till_done()

    assert entry.options[CONF_CAMERA_HOST] == HOST
    assert _address_issue(hass, entry) is None


async def test_address_issue_goes_with_the_entry(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient
) -> None:
    entry = await _setup(hass, {})
    assert _address_issue(hass, entry) is not None
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert _address_issue(hass, entry) is None
