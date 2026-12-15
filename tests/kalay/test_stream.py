"""Live view server: on-demand session, MPEG-TS over local HTTP."""

import asyncio
from unittest.mock import patch

import aiohttp
import pytest

from custom_components.petlibro_mqtt.kalay import stream as kalay_stream
from custom_components.petlibro_mqtt.kalay.assembler import VideoFrame
from custom_components.petlibro_mqtt.kalay.client import KalayError
from custom_components.petlibro_mqtt.kalay.stream import CameraStream

pytestmark = [
    pytest.mark.enable_socket,
    pytest.mark.allow_hosts(["127.0.0.1"]),
    pytest.mark.usefixtures("socket_enabled"),
]

IDR = b"\x00\x00\x00\x01\x67SPS\x00\x00\x00\x01\x68PPS\x00\x00\x00\x01\x65" + b"I" * 400
P = b"\x00\x00\x00\x01\x41" + b"p" * 300


class FakeClient:
    """Sends a P-frame, then key frame and P-frames until stopped."""

    runs = 0
    stopped = 0
    fail_next = False

    def __init__(self, host: str, uid: str) -> None:
        self.host, self.uid = host, uid

    async def async_run(self, on_frame, done, connect_timeout=20.0) -> None:
        if FakeClient.fail_next:
            FakeClient.fail_next = False
            raise KalayError("no answer")
        FakeClient.runs += 1
        ts = 1000
        on_frame(VideoFrame(P, False, ts))
        while not done.done():
            on_frame(VideoFrame(IDR, True, ts))
            for _ in range(3):
                ts += 40
                on_frame(VideoFrame(P, False, ts))
            await asyncio.sleep(0.01)
        FakeClient.stopped += 1


@pytest.fixture(autouse=True)
def fast_timers():
    FakeClient.runs = FakeClient.stopped = 0
    FakeClient.fail_next = False
    with (
        patch.object(kalay_stream, "IDLE_STOP", 0.05),
        patch.object(kalay_stream, "RETRY_MIN", 0.01),
    ):
        yield


async def _read(url: str, size: int) -> bytes:
    data = b""
    async with aiohttp.ClientSession() as session, session.get(url) as response:
        assert response.status == 200
        assert response.headers["Content-Type"] == "video/mp2t"
        async for chunk in response.content.iter_any():
            data += chunk
            if len(data) >= size:
                break
    return data


async def test_live_view_on_demand() -> None:
    camera = CameraStream("Luma", lambda: "192.0.2.10", lambda: "A" * 20, FakeClient)
    url = await camera.async_url()
    assert url.startswith("http://127.0.0.1:")
    assert not camera.active
    data = await _read(url, 188 * 20)
    # Starts at a key frame: PAT first.
    assert data[0] == 0x47
    assert data[1:3] == b"\x40\x00"
    assert camera.last_keyframe == IDR
    # The session ends shortly after the last viewer left.
    for _ in range(50):
        if FakeClient.stopped:
            break
        await asyncio.sleep(0.02)
    assert FakeClient.stopped == 1
    assert not camera.active
    await camera.async_stop()


async def test_reconnects_after_error() -> None:
    FakeClient.fail_next = True
    camera = CameraStream("Luma", lambda: "192.0.2.10", lambda: "A" * 20, FakeClient)
    data = await _read(await camera.async_url(), 188 * 5)
    assert data[0] == 0x47
    assert FakeClient.runs == 1
    await camera.async_stop()


async def test_wrong_token() -> None:
    camera = CameraStream("Luma", lambda: "192.0.2.10", lambda: "A" * 20, FakeClient)
    url = await camera.async_url()
    other = url.rsplit("/", 1)[0] + "/other.ts"
    async with aiohttp.ClientSession() as session, session.get(other) as response:
        assert response.status == 404
    await camera.async_stop()
    assert FakeClient.runs == 0


async def test_stop_with_a_viewer_connected() -> None:
    """Unloading must not wait for a viewer (Home Assistant's stream) to leave."""
    camera = CameraStream("Luma", lambda: "192.0.2.10", lambda: "A" * 20, FakeClient)
    url = await camera.async_url()
    received = asyncio.Event()

    async def watch() -> None:
        async with aiohttp.ClientSession() as session, session.get(url) as response:
            async for _chunk in response.content.iter_any():
                received.set()

    viewer = asyncio.create_task(watch())
    await asyncio.wait_for(received.wait(), 2)
    start = asyncio.get_running_loop().time()
    await asyncio.wait_for(camera.async_stop(), 5)
    assert asyncio.get_running_loop().time() - start < 1
    assert not camera.active
    await asyncio.wait_for(viewer, 2)


async def test_listener_runs_the_session() -> None:
    """The recorder listens without an HTTP viewer."""
    camera = CameraStream("Luma", lambda: "192.0.2.10", lambda: "A" * 20, FakeClient)
    frames: list[VideoFrame] = []
    remove = camera.add_listener(frames.append)
    for _ in range(50):
        if len(frames) > 5:
            break
        await asyncio.sleep(0.01)
    assert FakeClient.runs == 1 and camera.active
    assert any(frame.keyframe for frame in frames)
    remove()
    for _ in range(50):
        if FakeClient.stopped:
            break
        await asyncio.sleep(0.02)
    assert FakeClient.stopped == 1
    assert not camera.active
    await camera.async_stop()
