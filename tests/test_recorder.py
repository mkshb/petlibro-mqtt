"""Recording visits: lead-in, clip files, retention, frontend API."""

from __future__ import annotations

import asyncio
from datetime import date, datetime
from fractions import Fraction
import json
import os
from pathlib import Path
import shutil
import threading
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_mqtt_message,
)
from pytest_homeassistant_custom_component.typing import MqttMockHAClient

from homeassistant.components.media_source import (
    async_browse_media,
    async_resolve_media,
)
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.petlibro_mqtt import recorder as recorder_module
from custom_components.petlibro_mqtt.const import (
    CONF_CAMERA_HOST,
    CONF_MODEL,
    CONF_RECORD_ALL,
    CONF_RECORD_VISITS,
    CONF_RECORDING,
    CONF_RECORDING_FOLDER,
    CONF_SERIAL,
    DOMAIN,
)
from custom_components.petlibro_mqtt.kalay.assembler import VideoFrame
from custom_components.petlibro_mqtt.kalay.mpegts import MpegTsMuxer
from custom_components.petlibro_mqtt.protocol.pets import Pet
from custom_components.petlibro_mqtt.recordings import ClipStore, without_visit
from tests.replay import MODEL, SERIAL, device_messages

av = pytest.importorskip("av")

EVENT_POST = f"dl/{MODEL}/{SERIAL}/device/event/post"
RECORDING = "binary_sensor.luma_recording"
LAST = "sensor.luma_last_recording"
BUTTON = "button.luma_record_video"
FPS = 25


def _encode(seconds: float) -> list[tuple[bytes, bool]]:
    import numpy as np  # noqa: PLC0415

    codec = av.CodecContext.create("libx264", "w")
    codec.width, codec.height, codec.pix_fmt = 64, 48, "yuv420p"
    codec.time_base = Fraction(1, FPS)
    codec.framerate = FPS
    codec.options = {
        "preset": "ultrafast",
        "tune": "zerolatency",
        "x264-params": "keyint=25:min-keyint=25:scenecut=0:bframes=0:repeat-headers=1",
    }
    packets: list[tuple[bytes, bool]] = []
    for index in range(int(seconds * FPS)):
        picture = np.full((48, 64, 3), index * 3 % 255, np.uint8)
        frame = av.VideoFrame.from_ndarray(picture, format="rgb24").reformat(
            format="yuv420p"
        )
        frame.pts = index
        packets += [(bytes(p), p.is_keyframe) for p in codec.encode(frame)]
    packets += [(bytes(p), p.is_keyframe) for p in codec.encode(None)]
    return packets


PACKETS = _encode(20)


class FakeStream:
    """Stands in for CameraStream; the test feeds frames to its listeners."""

    instances: list[FakeStream] = []

    def __init__(self, name, host, uid) -> None:
        self.host, self.uid = host, uid
        self.listeners: list = []
        self.active = False
        self.last_keyframe = None
        self.last_keyframe_at = 0.0
        self.clock_ms = 100_000
        self.index = 0
        FakeStream.instances.append(self)

    def add_listener(self, on_frame):
        self.listeners.append(on_frame)

        def remove():
            self.listeners.remove(on_frame)

        return remove

    async def async_url(self) -> str:
        return "http://127.0.0.1:1/token.ts"

    async def async_stop(self) -> None:
        self.listeners.clear()

    def play(self, seconds: float) -> None:
        """Send `seconds` of video to the listeners."""
        for _ in range(int(seconds * FPS)):
            data, key = PACKETS[self.index % len(PACKETS)]
            self.index += 1
            self.clock_ms += 1000 // FPS
            for listener in list(self.listeners):
                listener(VideoFrame(data, key, self.clock_ms))


class Clock:
    """Monotonic clock the test moves."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock():
    value = Clock()
    with patch.object(recorder_module, "_monotonic", value):
        yield value


@pytest.fixture(autouse=True)
def fake_stream():
    FakeStream.instances = []
    with patch("custom_components.petlibro_mqtt.CameraStream", FakeStream):
        yield


async def _setup(
    hass: HomeAssistant,
    folder: Path,
    record: bool = True,
    host: bool = True,
    record_all: bool = False,
) -> MockConfigEntry:
    options: dict = {
        CONF_RECORDING: {
            CONF_RECORD_VISITS: record,
            CONF_RECORD_ALL: record_all,
            CONF_RECORDING_FOLDER: str(folder),
        }
    }
    if host:
        options[CONF_CAMERA_HOST] = "192.0.2.10"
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
    # The capture without presence: the tests set it themselves.
    for _, topic, payload in device_messages():
        if "PetState" not in payload and "petCloseState" not in payload:
            async_fire_mqtt_message(hass, topic, payload)
    await hass.async_block_till_done()
    return entry


_MSG_IDS = iter(range(10**6))


def shutil_usage(free: int) -> shutil._ntuple_diskusage:
    return shutil._ntuple_diskusage(total=free * 2, used=free, free=free)


def _push(hass: HomeAssistant, **fields) -> None:
    payload = {"cmd": "ATTR_PUSH_EVENT", "msgId": f"t{next(_MSG_IDS)}", **fields}
    async_fire_mqtt_message(hass, EVENT_POST, json.dumps(payload))


def _series(offset_ms: int, tare: float, value: int, msg_id: str) -> str:
    """An empty-drum weight series that ends `offset_ms` from now."""
    end = int(dt_util.utcnow().timestamp() * 1000) + offset_ms
    return json.dumps(
        {
            "cmd": "DEVICE_WEIGHT_EVENT",
            "msgId": msg_id,
            "execTime": end - 18_000,
            "ts": end,
            "tareValue": tare,
            "content": [{"weight": value}] * 15,
        }
    )


async def _tick(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Run the recorder's timer once and wait for clips it finished."""
    recorder = entry.runtime_data.recorder
    recorder._tick(None)
    await hass.async_block_till_done()
    if recorder._finishing:
        await asyncio.gather(*list(recorder._finishing))


async def test_visit_with_lead_in(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, tmp_path: Path, clock: Clock
) -> None:
    entry = await _setup(hass, tmp_path)
    stream = FakeStream.instances[0]
    recorder = entry.runtime_data.recorder
    assert hass.states.get(RECORDING).state == STATE_OFF
    assert hass.states.get(LAST).state == STATE_UNKNOWN

    # The empty drum before the visit (tare 50.4 g).
    async_fire_mqtt_message(hass, EVENT_POST, _series(-60_000, 50.4, 50, "w0"))
    # Something comes near: the camera starts, nothing is recorded yet.
    _push(hass, petCloseState=True, weightPottyPetState=False)
    await hass.async_block_till_done()
    assert recorder.armed and len(stream.listeners) == 1
    stream.play(4)
    assert hass.states.get(RECORDING).state == STATE_OFF

    # The cat steps in: the clip starts with the lead-in.
    _push(hass, weightPottyPetState=True)
    await hass.async_block_till_done()
    assert hass.states.get(RECORDING).state == STATE_ON
    stream.play(3)
    now_ms = int(dt_util.utcnow().timestamp() * 1000)
    async_fire_mqtt_message(
        hass,
        EVENT_POST,
        json.dumps(
            {
                "cmd": "AI_DETECTION_EVENTS",
                "msgId": "d1",
                "results": [
                    {"type": "urination", "petId": 7},
                    {"type": "cat", "detScore": 91, "coordinate": [8, 4, 40, 40]},
                ],
            }
        ),
    )
    async_fire_mqtt_message(
        hass,
        EVENT_POST,
        json.dumps(
            {
                "cmd": "DEVICE_WEIGHT_EVENT",
                "msgId": "w1",
                "execTime": now_ms - 3000,
                "ts": now_ms,
                "tareValue": 50.4,
                "content": [{"weight": 52}, {"weight": 4100}, {"weight": 4090}],
            }
        ),
    )
    await hass.async_block_till_done()

    # The cat leaves; the clip ends TAIL seconds later.
    clock.now += 3
    _push(hass, weightPottyPetState=False, petCloseState=False)
    await hass.async_block_till_done()
    stream.play(2)
    clock.now += recorder_module.TAIL - 1
    await _tick(hass, entry)
    assert hass.states.get(RECORDING).state == STATE_ON
    clock.now += 2
    await _tick(hass, entry)
    await hass.async_block_till_done()
    assert hass.states.get(RECORDING).state == STATE_OFF
    # Still armed until nobody was near for ARM_TIMEOUT.
    assert recorder.armed
    clock.now += recorder_module.ARM_TIMEOUT
    await _tick(hass, entry)
    assert not recorder.armed and stream.listeners == []

    clips = await hass.async_add_executor_job(recorder.store.clips)
    assert len(clips) == 1
    assert clips[0].meta["waste"] is None
    # The empty drum after the visit: 32 g more tare, added to the clip.
    async_fire_mqtt_message(hass, EVENT_POST, _series(20_000, 82.4, 82, "w9"))
    await hass.async_block_till_done(wait_background_tasks=True)
    clips = await hass.async_add_executor_job(recorder.store.clips)
    clip = clips[0]
    meta = clip.meta
    assert meta["waste"] == 32.0
    assert meta["trigger"] == "visit"
    assert 2.5 <= meta["lead_in"] <= 4
    assert 7 <= meta["duration"] <= 9.5
    assert meta["detections"] == ["cat", "urination"]
    # The camera matched pet 7, the device gave the visit to no pet.
    assert meta["pets"] == []
    assert meta["camera_pets"] == [{"id": 7, "name": "7"}]
    # The scale's values during the clip, net of the tare: their median.
    assert meta["weight"] == 4045
    folder = tmp_path / "luma-beef" / clip.day
    assert sorted(p.name.split(".", 1)[1] for p in folder.iterdir()) == [
        "after.jpg",
        "before.jpg",
        "jpg",
        "json",
        "mp4",
        "pet.jpg",
    ]
    assert (folder / f"{clip.stem}.after.jpg").read_bytes()[:2] == b"\xff\xd8"
    # The cat, cut out where the AI saw it: square.
    with Image.open(folder / f"{clip.stem}.pet.jpg") as portrait:
        assert portrait.size == (320, 320)
    assert (folder / f"{clip.stem}.jpg").read_bytes()[:2] == b"\xff\xd8"
    with av.open(str(folder / f"{clip.stem}.mp4")) as video:
        assert video.streams.video[0].codec_context.name == "h264"
        assert video.format.name.startswith("mov,mp4")
    state = hass.states.get(LAST)
    assert state.state != STATE_UNKNOWN
    assert state.attributes["detections"] == ["cat", "urination"]


async def test_camera_ai_starts_a_visit(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, tmp_path: Path, clock: Clock
) -> None:
    """A light cat below the scale's threshold: the AI's presence counts."""
    entry = await _setup(hass, tmp_path, record_all=True)
    stream = FakeStream.instances[0]
    _push(hass, petCloseState=True)
    await hass.async_block_till_done()
    stream.play(2)
    _push(hass, aiPetState=True, petCloseState=False)
    await hass.async_block_till_done()
    assert hass.states.get(RECORDING).state == STATE_ON
    assert (
        hass.states.get("binary_sensor.luma_cat_seen_by_the_camera").state == STATE_ON
    )
    stream.play(4)
    async_fire_mqtt_message(
        hass,
        EVENT_POST,
        json.dumps(
            {
                "cmd": "AI_DETECTION_EVENTS",
                "msgId": "d2",
                "results": [{"type": "cat", "obsWeight": 552.31, "petId": 0}],
            }
        ),
    )
    _push(hass, aiPetState=False)
    await hass.async_block_till_done()
    clock.now += recorder_module.TAIL + 1
    await _tick(hass, entry)
    recorder = entry.runtime_data.recorder
    clips = await hass.async_add_executor_job(recorder.store.clips)
    assert clips[0].meta["detections"] == ["cat"]
    assert clips[0].meta["weight"] == 552
    assert clips[0].meta["pets"] == []

    # The device names the cat after the clip ended (PET_POTTY_EVENT).
    start_ms = int(clips[0].start.timestamp() * 1000)
    for msg_id, pet_id, when in (
        ("p0", 1000003, start_ms - 600_000),
        ("p1", 1000003, start_ms),
    ):
        async_fire_mqtt_message(
            hass,
            EVENT_POST,
            json.dumps(
                {
                    "cmd": "PET_POTTY_EVENT",
                    "msgId": msg_id,
                    "startTime": when,
                    "duration": 11,
                    "petId": pet_id,
                    "videoState": 6,
                }
            ),
        )
        await hass.async_block_till_done(wait_background_tasks=True)
    clips = await hass.async_add_executor_job(recorder.store.clips)
    # Only the visit inside the clip counts; the one 10 minutes earlier not.
    assert clips[0].meta["pets"] == [{"id": 1000003, "name": "1000003"}]
    assert hass.states.get(LAST).attributes["pets"] == ["1000003"]


async def test_nobody_steps_in(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, tmp_path: Path, clock: Clock
) -> None:
    entry = await _setup(hass, tmp_path)
    recorder = entry.runtime_data.recorder
    _push(hass, petCloseState=True, weightPottyPetState=False)
    await hass.async_block_till_done()
    FakeStream.instances[0].play(5)
    _push(hass, petCloseState=False, weightPottyPetState=False)
    await hass.async_block_till_done()
    clock.now += recorder_module.ARM_TIMEOUT + 1
    await _tick(hass, entry)
    assert not recorder.armed
    assert not tmp_path.joinpath("luma-beef").exists()


async def test_recording_off_only_button(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, tmp_path: Path, clock: Clock
) -> None:
    entry = await _setup(hass, tmp_path, record=False)
    recorder = entry.runtime_data.recorder
    stream = FakeStream.instances[0]
    _push(hass, petCloseState=True, weightPottyPetState=True)
    await hass.async_block_till_done()
    assert not recorder.armed

    await hass.services.async_call(
        "button", "press", {"entity_id": BUTTON}, blocking=True
    )
    assert hass.states.get(RECORDING).state == STATE_ON
    stream.play(5)
    clock.now += recorder_module.MANUAL_CLIP - 1
    await _tick(hass, entry)
    assert hass.states.get(RECORDING).state == STATE_ON
    clock.now += 2
    await _tick(hass, entry)
    assert hass.states.get(RECORDING).state == STATE_OFF
    assert not recorder.armed
    clips = await hass.async_add_executor_job(recorder.store.clips)
    assert [clip.meta["trigger"] for clip in clips] == ["manual"]
    assert clips[0].meta["lead_in"] == 0


async def test_button_needs_the_camera(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, tmp_path: Path
) -> None:
    entry = await _setup(hass, tmp_path, host=False)
    assert hass.states.get(BUTTON).state == "unavailable"
    assert not entry.runtime_data.recorder.async_record_clip()
    button = hass.data["button"].get_entity(BUTTON)
    with pytest.raises(HomeAssistantError):
        await button.async_press()


async def test_short_clip_dropped(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, tmp_path: Path, clock: Clock
) -> None:
    entry = await _setup(hass, tmp_path, record=False)
    recorder = entry.runtime_data.recorder
    recorder.async_record_clip(1)
    FakeStream.instances[0].play(1)
    clock.now += 2
    await _tick(hass, entry)
    assert await hass.async_add_executor_job(recorder.store.clips) == []
    assert list(tmp_path.rglob("*.ts")) == []


async def test_unload_finishes_the_clip(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, tmp_path: Path, clock: Clock
) -> None:
    entry = await _setup(hass, tmp_path, record=False)
    recorder = entry.runtime_data.recorder
    recorder.async_record_clip()
    FakeStream.instances[0].play(4)
    assert await hass.config_entries.async_unload(entry.entry_id)
    clips = await hass.async_add_executor_job(ClipStore(tmp_path, "luma-beef").clips)
    assert len(clips) == 1


def _make_clip(
    root: Path, day: str, stem: str, size: int, pets: list[int] | None = None
) -> None:
    folder = root / "luma-beef" / day
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{stem}.mp4").write_bytes(b"x" * size)
    (folder / f"{stem}.jpg").write_bytes(b"\xff\xd8")
    (folder / f"{stem}.after.jpg").write_bytes(b"\xff\xd8after")
    meta = {"start": f"{day}T{stem[:2]}:{stem[2:4]}:{stem[4:]}+01:00"}
    if pets:
        meta["pets"] = [{"id": pet, "name": str(pet)} for pet in pets]
    (folder / f"{stem}.json").write_text(json.dumps(meta))


def test_cleanup(tmp_path: Path) -> None:
    store = ClipStore(tmp_path, "luma-beef")
    _make_clip(tmp_path, "2026-11-01", "080000", 10)
    _make_clip(tmp_path, "2026-12-09", "080000", 10)
    _make_clip(tmp_path, "2026-12-14", "080000", 100)
    _make_clip(tmp_path, "2026-12-15", "080000", 100)
    _make_clip(tmp_path, "2026-12-15", "090000", 100)
    stale = tmp_path / "luma-beef" / "2026-12-15" / "070000.part.ts"
    stale.write_bytes(b"ts")
    # Keep 7 days: everything before 2026-12-09 goes.
    assert store.cleanup(7, 0, date(2026, 12, 15)) == 1
    assert [c.key for c in store.clips()] == [
        "2026-12-15/090000",
        "2026-12-15/080000",
        "2026-12-14/080000",
        "2026-12-09/080000",
    ]
    # Fresh part files stay (a recording may be running).
    assert stale.exists()
    # At most 250 bytes: the oldest go first.
    store.cleanup(7, 300, date(2026, 12, 15))
    assert [c.key for c in store.clips()] == ["2026-12-15/090000", "2026-12-15/080000"]
    assert not (tmp_path / "luma-beef" / "2026-12-09").exists()


def test_paths_are_checked(tmp_path: Path) -> None:
    store = ClipStore(tmp_path, "luma-beef")
    assert store.path("../x", "080000", "mp4") is None
    assert store.path("2026-12-15", "../../etc", "mp4") is None
    assert store.path("2026-12-15", "080000", "py") is None
    assert store.path("2026-12-15", "080000-2", "jpg") is not None


async def test_frontend_api(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    tmp_path: Path,
    hass_ws_client,
    hass_client,
    hass_client_no_auth,
) -> None:
    await async_setup_component(hass, "http", {})
    _make_clip(tmp_path, "2026-12-15", "080000", 10)
    _make_clip(tmp_path, "2026-12-15", "090000", 20)
    entry = await _setup(hass, tmp_path, record=False)
    device_id = entry.runtime_data.device_id

    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": f"{DOMAIN}/recordings"})
    result = (await ws.receive_json())["result"]
    assert [item["id"].split("/", 1)[1] for item in result["recordings"]] == [
        "2026-12-15/090000",
        "2026-12-15/080000",
    ]
    assert result["devices"][0]["device_id"] == device_id
    assert result["devices"][0]["count"] == 2
    assert result["days"] == [{"day": "2026-12-15", "count": 2}]
    item = result["recordings"][0]
    assert item["device_id"] == device_id
    assert "authSig=" in item["video"] and "authSig=" in item["thumbnail"]
    assert item["before"] is None
    response = await (await hass_client_no_auth()).get(item["after"])
    assert response.status == 200
    assert response.headers["Content-Type"] == "image/jpeg"
    assert await response.read() == b"\xff\xd8after"

    # The signed URL works without a login, the plain one does not.
    client = await hass_client_no_auth()
    response = await client.get(item["video"])
    assert response.status == 200
    assert response.headers["Content-Type"] == "video/mp4"
    assert await response.read() == b"x" * 20
    response = await client.get(item["video"].split("?")[0])
    assert response.status == 401
    # Unknown names give 404.
    authed = await hass_client()
    plain = item["video"].split("?")[0]
    assert (await authed.get(plain.replace("090000", "100000"))).status == 404
    assert (
        await authed.get(plain.replace("090000.mp4", "..%2F..%2Fx.mp4"))
    ).status in (
        400,
        404,
    )
    assert (await authed.get(plain.replace(".mp4", ".json"))).status == 404


async def test_list_by_day_and_pet(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, tmp_path: Path, hass_ws_client
) -> None:
    await async_setup_component(hass, "http", {})
    _make_clip(tmp_path, "2026-12-14", "080000", 10, pets=[7])
    _make_clip(tmp_path, "2026-12-15", "080000", 10)
    _make_clip(tmp_path, "2026-12-15", "090000", 10, pets=[7])
    _make_clip(tmp_path, "2026-12-16", "070000", 10, pets=[8])
    await _setup(hass, tmp_path, record=False)
    ws = await hass_ws_client(hass)

    async def ask(msg_id: int, **fields) -> dict:
        await ws.send_json({"id": msg_id, "type": f"{DOMAIN}/recordings", **fields})
        response = await ws.receive_json()
        assert response["success"], response
        return response["result"]

    def keys(result: dict) -> list[str]:
        return [item["id"].split("/", 1)[1] for item in result["recordings"]]

    days = [
        {"day": "2026-12-16", "count": 1},
        {"day": "2026-12-15", "count": 2},
        {"day": "2026-12-14", "count": 1},
    ]
    # The newest day, with the list of all days.
    result = await ask(1, day="latest")
    assert result["day"] == "2026-12-16"
    assert result["days"] == days
    assert keys(result) == ["2026-12-16/070000"]
    assert result["devices"][0]["count"] == 4
    # One day.
    result = await ask(2, day="2026-12-15")
    assert keys(result) == ["2026-12-15/090000", "2026-12-15/080000"]
    # A day without recordings: none, the days still listed.
    result = await ask(3, day="2026-12-01")
    assert keys(result) == [] and result["days"] == days
    # One pet over all days, as the pet card asks.
    result = await ask(4, pet_id=7, limit=1)
    assert keys(result) == ["2026-12-15/090000"]
    # No such device: nothing at all.
    result = await ask(5, day="latest", device_id="nope")
    assert result == {"recordings": [], "devices": [], "day": None, "days": []}
    # Not a day.
    await ws.send_json({"id": 6, "type": f"{DOMAIN}/recordings", "day": "../x"})
    assert not (await ws.receive_json())["success"]


async def test_delete(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, tmp_path: Path, hass_ws_client
) -> None:
    _make_clip(tmp_path, "2026-12-15", "080000", 10)
    _make_clip(tmp_path, "2026-12-15", "090000", 10)
    entry = await _setup(hass, tmp_path, record=False)
    assert hass.states.get(LAST).state.startswith("2026-12-15T08:00:00")
    ws = await hass_ws_client(hass)
    clip_id = f"{entry.entry_id}/2026-12-15/090000"
    await ws.send_json(
        {"id": 1, "type": f"{DOMAIN}/recordings/delete", "recording": clip_id}
    )
    assert (await ws.receive_json())["success"]
    await hass.async_block_till_done()
    assert not (tmp_path / "luma-beef" / "2026-12-15" / "090000.mp4").exists()
    assert hass.states.get(LAST).state.startswith("2026-12-15T07:00:00")
    await ws.send_json(
        {"id": 2, "type": f"{DOMAIN}/recordings/delete", "recording": clip_id}
    )
    assert (await ws.receive_json())["error"]["code"] == "not_found"


async def test_media_source(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, tmp_path: Path
) -> None:
    assert await async_setup_component(hass, "media_source", {})
    _make_clip(tmp_path, "2026-12-14", "080000", 10)
    _make_clip(tmp_path, "2026-12-15", "093000", 10)
    entry = await _setup(hass, tmp_path, record=False)
    root = await async_browse_media(hass, f"media-source://{DOMAIN}")
    assert [child.title for child in root.children] == ["Luma"]
    device = await async_browse_media(hass, root.children[0].media_content_id)
    assert [child.title for child in device.children] == ["2026-12-15", "2026-12-14"]
    day = await async_browse_media(hass, device.children[0].media_content_id)
    assert [child.title for child in day.children] == ["09:30:00"]
    assert day.children[0].can_play
    media = await async_resolve_media(hass, day.children[0].media_content_id, None)
    assert media.mime_type == "video/mp4"
    assert media.url.startswith(f"/api/{DOMAIN}/recordings/{entry.entry_id}/")


async def test_clip_cut_off_by_a_restart(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, tmp_path: Path
) -> None:
    store = ClipStore(tmp_path, "luma-beef")
    part = store.part_path("2026-12-15", "201500")
    part.parent.mkdir(parents=True)
    muxer = MpegTsMuxer()
    with part.open("wb") as file:
        for index, (data, key) in enumerate(PACKETS[:100]):
            file.write(muxer.mux(data, key, 1000 + index * 40))
    entry = await _setup(hass, tmp_path, record=False)
    await hass.async_block_till_done(wait_background_tasks=True)
    clips = await hass.async_add_executor_job(store.clips)
    assert [clip.key for clip in clips] == ["2026-12-15/201500"]
    assert clips[0].meta["trigger"] == "interrupted"
    assert 3.5 <= clips[0].meta["duration"] <= 4.5
    assert not part.exists()
    assert (part.parent / "201500.jpg").exists()
    assert entry.runtime_data.recorder.last_clip is not None


class _BlockingFile:
    """A file on a storage that hangs until released (a stalled NAS)."""

    def __init__(self, path: Path, real_open) -> None:
        self._file = real_open(path, "wb")
        self.release = threading.Event()

    def write(self, data: bytes) -> int:
        self.release.wait(timeout=10)
        return self._file.write(data)

    def close(self) -> None:
        self._file.close()


async def test_stalled_storage_ends_the_clip_with_bounded_memory(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, tmp_path: Path, clock: Clock
) -> None:
    entry = await _setup(hass, tmp_path, record=False)
    recorder = entry.runtime_data.recorder
    files: list[_BlockingFile] = []
    real_open = Path.open

    def open_part(path: Path, mode: str = "r", *args, **kwargs):
        if path.name.endswith(".part.ts") and "w" in mode:
            files.append(_BlockingFile(path, real_open))
            return files[-1]
        return real_open(path, mode, *args, **kwargs)

    with (
        patch.object(recorder_module, "MAX_QUEUED_BYTES", 20_000),
        patch.object(Path, "open", open_part),
    ):
        recorder.async_record_clip()
        stream = FakeStream.instances[0]
        stream.play(1)
        # The writer opens its file in the background.
        async with asyncio.timeout(5):
            while not files:
                await asyncio.sleep(0.01)
        writer = recorder.recording.writer if recorder.recording else None
        stream.play(10)
        # The storage stalled: the clip ended instead of piling up video.
        assert recorder.recording is None
        assert writer is not None and writer.overflowed
        assert writer._queued <= 20_000
        files[0].release.set()
        await asyncio.gather(*list(recorder._finishing))
    clips = await hass.async_add_executor_job(recorder.store.clips)
    assert len(clips) == 1


async def test_lead_in_is_bounded_without_key_frames(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, tmp_path: Path
) -> None:
    entry = await _setup(hass, tmp_path)
    recorder = entry.runtime_data.recorder
    with patch.object(recorder_module, "LEAD_IN_MAX_BYTES", 5_000):
        recorder._buffer(VideoFrame(b"k" * 1000, True, 1))
        for index in range(20):
            recorder._buffer(VideoFrame(b"p" * 1000, False, 2 + index))
        # One key frame, then never another: nothing worth keeping.
        assert not recorder._gops and recorder._gop_bytes == 0
        for index in range(30):
            recorder._buffer(VideoFrame(b"x" * 1000, index % 3 == 0, 100 + index))
        assert recorder._gop_bytes <= 5_000
        assert recorder._gop_bytes == sum(
            len(frame.data) for gop in recorder._gops for frame in gop
        )


async def test_low_space_stops_recording_with_issue(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, tmp_path: Path, clock: Clock
) -> None:
    entry = await _setup(hass, tmp_path)
    recorder = entry.runtime_data.recorder
    issue_id = f"recording_low_space_{entry.entry_id}"
    full = shutil_usage(free=100_000_000)
    with patch.object(recorder_module.shutil, "disk_usage", return_value=full):
        recorder._tick(None)
        await hass.async_block_till_done(wait_background_tasks=True)
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None
    _push(hass, petCloseState=True, weightPottyPetState=True)
    await hass.async_block_till_done()
    assert hass.states.get(RECORDING).state == STATE_OFF
    # Space again: the notice goes, visits are recorded.
    _push(hass, petCloseState=False, weightPottyPetState=False)
    await hass.async_block_till_done()
    clock.now += recorder_module.SPACE_CHECK_EVERY + 1
    roomy = shutil_usage(free=50_000_000_000)
    with patch.object(recorder_module.shutil, "disk_usage", return_value=roomy):
        recorder._tick(None)
        await hass.async_block_till_done(wait_background_tasks=True)
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
    _push(hass, petCloseState=True, weightPottyPetState=True)
    await hass.async_block_till_done()
    assert hass.states.get(RECORDING).state == STATE_ON


async def test_write_failure_raises_issue_until_a_clip_is_saved(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, tmp_path: Path, clock: Clock
) -> None:
    entry = await _setup(hass, tmp_path, record=False)
    recorder = entry.runtime_data.recorder
    issue_id = f"recording_write_failed_{entry.entry_id}"
    real_open = Path.open

    def failing_open(path: Path, mode: str = "r", *args, **kwargs):
        if path.name.endswith(".part.ts") and "w" in mode:
            raise OSError(5, "Input/output error")
        return real_open(path, mode, *args, **kwargs)

    with patch.object(Path, "open", failing_open):
        recorder.async_record_clip(3)
        FakeStream.instances[0].play(3)
        clock.now += 4
        await _tick(hass, entry)
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert (
        issue is not None
        and "Input/output error" in issue.translation_placeholders["error"]
    )
    recorder.async_record_clip(3)
    FakeStream.instances[0].play(3)
    clock.now += 4
    await _tick(hass, entry)
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


async def test_verdict_on_an_earlier_visit_is_not_the_running_clips(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, tmp_path: Path, clock: Clock
) -> None:
    """The cat came back fast: the verdict on the first visit arrives while
    the second one is recorded."""
    entry = await _setup(hass, tmp_path, record=False)
    recorder = entry.runtime_data.recorder
    recorder.async_record_clip(4)
    FakeStream.instances[0].play(2)
    now_ms = int(dt_util.utcnow().timestamp() * 1000)
    for msg_id, pet_id, when in (
        ("earlier", 7, now_ms - 120_000),
        ("this", 8, now_ms),
    ):
        async_fire_mqtt_message(
            hass,
            EVENT_POST,
            json.dumps(
                {
                    "cmd": "PET_POTTY_EVENT",
                    "msgId": msg_id,
                    "startTime": when,
                    "duration": 20,
                    "petId": pet_id,
                }
            ),
        )
    await hass.async_block_till_done()
    assert recorder.recording is not None
    assert recorder.recording.pet_ids == {8}
    FakeStream.instances[0].play(3)
    clock.now += 5
    await _tick(hass, entry)
    clips = await hass.async_add_executor_job(recorder.store.clips)
    assert [p["id"] for p in clips[0].meta["pets"]] == [8]


def test_retention_deletes_only_own_files(tmp_path: Path) -> None:
    store = ClipStore(tmp_path, "luma-beef")
    _make_clip(tmp_path, "2026-11-01", "080000", 10)
    old = tmp_path / "luma-beef" / "2026-11-01"
    (old / "notes.txt").write_text("mine")
    (old / "080000.mp4.bak").write_bytes(b"mine too")
    today = tmp_path / "luma-beef" / "2026-12-15"
    today.mkdir(parents=True)
    stale_partial = today / "070000.partial.mp4"
    stale_meta = today / "070000.json.tmp"
    for path in (stale_partial, stale_meta):
        path.write_bytes(b"x")
        os.utime(path, (0, 0))
    assert store.cleanup(7, 0, date(2026, 12, 15)) == 1
    # The clip is gone, files the integration did not write stay, and so
    # does their folder.
    assert sorted(p.name for p in old.iterdir()) == ["080000.mp4.bak", "notes.txt"]
    assert not stale_partial.exists() and not stale_meta.exists()


def test_failed_remux_leaves_no_clip(tmp_path: Path) -> None:
    from custom_components.petlibro_mqtt.media import remux_to_mp4  # noqa: PLC0415

    source = tmp_path / "080000.part.ts"
    source.write_bytes(b"\x47" + b"\x00" * 1000)  # not a usable stream
    target = tmp_path / "080000.mp4"
    with pytest.raises(Exception):  # noqa: B017 - av raises its own errors
        remux_to_mp4(source, target)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["080000.part.ts"]


def test_metadata_written_atomically(tmp_path: Path) -> None:
    from custom_components.petlibro_mqtt.recordings import write_meta  # noqa: PLC0415

    path = tmp_path / "080000.json"
    write_meta(path, {"a": 1})
    write_meta(path, {"a": 2})
    assert json.loads(path.read_text()) == {"a": 2}
    assert [p.name for p in tmp_path.iterdir()] == ["080000.json"]


def test_symlinks_are_not_served(tmp_path: Path) -> None:
    store = ClipStore(tmp_path, "luma-beef")
    _make_clip(tmp_path, "2026-12-15", "080000", 10)
    outside = tmp_path / "secret.jpg"
    outside.write_bytes(b"\xff\xd8secret")
    link = tmp_path / "luma-beef" / "2026-12-15" / "090000.jpg"
    link.symlink_to(outside)
    assert store.readable("2026-12-15", "080000", "jpg") is not None
    assert store.readable("2026-12-15", "090000", "jpg") is None
    assert store.readable("2026-12-15", "100000", "jpg") is None


async def test_devices_with_the_same_serial_end_get_own_folders(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, tmp_path: Path
) -> None:
    other = MockConfigEntry(
        domain=DOMAIN,
        title="Luma other",
        unique_id="LB0102030000AAAABEEF",
        data={CONF_MODEL: MODEL, CONF_SERIAL: "LB0102030000AAAABEEF"},
    )
    other.add_to_hass(hass)
    entry = await _setup(hass, tmp_path, record=False)
    folder = entry.runtime_data.recorder.store.directory.name
    assert folder == f"luma-{SERIAL.lower()}"


async def test_metadata_patches_do_not_lose_changes(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, tmp_path: Path
) -> None:
    entry = await _setup(hass, tmp_path, record=False)
    recorder = entry.runtime_data.recorder
    _make_clip(tmp_path, "2026-12-15", "080000", 10)
    (clip,) = await hass.async_add_executor_job(recorder.store.clips)
    await asyncio.gather(
        recorder._async_patch(clip, {"pets": [{"id": 7, "name": "7"}]}),
        recorder._async_patch(clip, {"waste": 12.0}),
    )
    (clip,) = await hass.async_add_executor_job(recorder.store.clips)
    assert clip.meta["pets"] == [{"id": 7, "name": "7"}]
    assert clip.meta["waste"] == 12.0


async def test_recordings_follow_the_cameras_read_permission(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    tmp_path: Path,
    hass_ws_client,
    hass_client,
    hass_read_only_user,
    hass_read_only_access_token: str,
) -> None:
    await async_setup_component(hass, "http", {})
    _make_clip(tmp_path, "2026-12-15", "080000", 10)
    await _setup(hass, tmp_path, record=False)

    async def listed() -> list[str]:
        ws = await hass_ws_client(hass, access_token=hass_read_only_access_token)
        await ws.send_json({"id": 1, "type": f"{DOMAIN}/recordings"})
        result = (await ws.receive_json())["result"]
        return [item["id"].split("/", 1)[1] for item in result["recordings"]]

    # No read access to the device's camera: no clips, no files.
    hass_read_only_user.mock_policy({"entities": {"entity_ids": {}}})
    assert await listed() == []
    admin = await hass_ws_client(hass)
    await admin.send_json({"id": 1, "type": f"{DOMAIN}/recordings"})
    item = (await admin.receive_json())["result"]["recordings"][0]
    plain = item["video"].split("?")[0]
    user_client = await hass_client(hass_read_only_access_token)
    assert (await user_client.get(plain)).status == 403
    # Read access to the camera: the clips are there.
    hass_read_only_user.mock_policy(
        {"entities": {"entity_ids": {"camera.luma_camera": True}}}
    )
    assert await listed() == ["2026-12-15/080000"]
    assert (await user_client.get(plain)).status == 200


def test_folder_size_is_cached_until_something_changes(tmp_path: Path) -> None:
    store = ClipStore(tmp_path, "luma-beef")
    _make_clip(tmp_path, "2026-12-15", "080000", 1000)
    size = store.usage()
    # A file the store did not write: not seen while the count is fresh.
    (tmp_path / "luma-beef" / "2026-12-15" / "090000.mp4").write_bytes(b"x" * 500)
    assert store.usage() == size
    store.changed()
    assert store.usage() == size + 500
    store.delete("2026-12-15", "090000")
    assert store.usage() == size


async def _ai_visit(hass, entry, clock: Clock, scale: float, button=False) -> list:
    """A cat the AI sees for 8 s, `scale` seconds of them on the scale."""
    recorder = entry.runtime_data.recorder
    stream = FakeStream.instances[-1]
    _push(hass, aiPetState=True, weightPottyPetState=False)
    await hass.async_block_till_done()
    assert hass.states.get(RECORDING).state == STATE_ON
    stream.play(4)
    if button:
        recorder.async_record_clip(1)
    if scale:
        now = int(dt_util.utcnow().timestamp() * 1000)
        _push(hass, weightPottyPetState=True, ts=now)
        await hass.async_block_till_done()
        _push(hass, weightPottyPetState=False, ts=now + int(scale * 1000))
    clock.now += 8
    _push(hass, aiPetState=False)
    await hass.async_block_till_done()
    clock.now += recorder_module.TAIL + 1
    await _tick(hass, entry)
    return await hass.async_add_executor_job(recorder.store.clips)


@pytest.mark.parametrize(
    ("scale", "button", "record_all", "kept"),
    [
        (0, False, False, False),
        (2.9, False, False, False),
        (3, False, False, True),
        (0, True, False, True),
        (0, False, True, True),
    ],
)
async def test_only_visits_are_kept(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    tmp_path: Path,
    clock: Clock,
    scale: float,
    button: bool,
    record_all: bool,
    kept: bool,
) -> None:
    """A cat the camera saw walking past is no visit."""
    entry = await _setup(hass, tmp_path, record_all=record_all)
    clips = await _ai_visit(hass, entry, clock, scale, button)
    assert len(clips) == kept
    if kept:
        assert clips[0].meta["scale_seconds"] == scale
    else:
        # Nothing is left behind, not even the day's folder.
        assert list((tmp_path / "luma-beef").iterdir()) == []
        assert hass.states.get(LAST).state == STATE_UNKNOWN


async def test_devices_verdict_keeps_a_clip(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, tmp_path: Path, clock: Clock
) -> None:
    entry = await _setup(hass, tmp_path)
    _push(hass, aiPetState=True)
    await hass.async_block_till_done()
    FakeStream.instances[0].play(4)
    _potty_event(hass, "v1", 7, int(dt_util.utcnow().timestamp() * 1000))
    _push(hass, aiPetState=False)
    await hass.async_block_till_done()
    clock.now += recorder_module.TAIL + 1
    await _tick(hass, entry)
    clips = await hass.async_add_executor_job(entry.runtime_data.recorder.store.clips)
    assert [p["id"] for p in clips[0].meta["pets"]] == [7]


def _potty_event(hass: HomeAssistant, msg_id: str, pet_id: int, start: int) -> None:
    payload = {
        "cmd": "PET_POTTY_EVENT",
        "msgId": msg_id,
        "startTime": start,
        "duration": 9,
        "petId": pet_id,
    }
    async_fire_mqtt_message(hass, EVENT_POST, json.dumps(payload))


async def test_assign_a_recording(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    tmp_path: Path,
    clock: Clock,
    hass_ws_client,
    hass_read_only_access_token: str,
) -> None:
    await async_setup_component(hass, "http", {})
    entry = await _setup(hass, tmp_path)
    data = entry.runtime_data.data
    data.pets = (Pet(7, "Mia"), Pet(8, "Leo"))
    clips = await _ai_visit(hass, entry, clock, 9)
    key = f"{entry.entry_id}/{clips[0].key}"
    ws = await hass_ws_client(hass)
    ids = iter(range(1, 100))

    async def ask(client=ws, **fields) -> dict:
        await client.send_json({"id": next(ids), **fields})
        response = await client.receive_json()
        await hass.async_block_till_done(wait_background_tasks=True)
        return response

    assign = f"{DOMAIN}/recordings/assign"
    assert (await ask(type=assign, recording=key, pet_id=7))["success"]
    assert data.visits_today(7) == 1
    assert data.visits[7].last_duration == 9
    assert hass.states.get(LAST).attributes["pets"] == ["Mia"]
    result = (await ask(type=f"{DOMAIN}/recordings", pet_id=7))["result"]
    (item,) = result["recordings"]
    assert item["assigned"] and item["pets"] == [{"id": 7, "name": "Mia"}]
    assert result["devices"][0]["pets"] == [
        {"id": 7, "name": "Mia"},
        {"id": 8, "name": "Leo"},
    ]

    # The device's verdict comes late: the user's stays, for both.
    _potty_event(hass, "v2", 8, int(clips[0].start.timestamp() * 1000))
    await hass.async_block_till_done(wait_background_tasks=True)
    (clip,) = await hass.async_add_executor_job(entry.runtime_data.recorder.store.clips)
    assert [p["id"] for p in clip.meta["pets"]] == [7]
    assert [p["id"] for p in clip.meta["device_pets"]] == [8]
    assert data.visits_today(7) == 1 and data.visits_today(8) == 0

    # Corrected, then taken back.
    assert (await ask(type=assign, recording=key, pet_id=8))["success"]
    assert data.visits_today(7) == 0 and data.visits_today(8) == 1
    assert (await ask(type=assign, recording=key, pet_id=None))["success"]
    assert data.visits_today(8) == 0 and data.unassigned_today() == 1

    for fields, code in (
        ({"recording": key, "pet_id": 99}, "unknown_pet"),
        (
            {"recording": f"{entry.entry_id}/2026-01-01/000000", "pet_id": 7},
            "not_found",
        ),
        ({"recording": f"{entry.entry_id}/../000000", "pet_id": 7}, "not_found"),
        ({"recording": "nope/2026-01-01/000000", "pet_id": 7}, "not_found"),
    ):
        response = await ask(type=assign, **fields)
        assert response["error"]["code"] == code
    reader = await hass_ws_client(hass, hass_read_only_access_token)
    response = await ask(reader, type=assign, recording=key, pet_id=7)
    assert response["error"]["code"] == "unauthorized"


async def test_assign_a_recording_made_before_this_version(
    hass: HomeAssistant, mqtt_mock: MqttMockHAClient, tmp_path: Path
) -> None:
    _make_clip(tmp_path, "2026-12-15", "080000", 10)
    entry = await _setup(hass, tmp_path, record=False)
    coordinator = entry.runtime_data
    assert await coordinator.recorder.async_assign("2026-12-15", "080000", 7)
    start = int(datetime.fromisoformat("2026-12-15T08:00:00+01:00").timestamp() * 1000)
    assert coordinator.data.visits[7].last_start == start


@pytest.mark.parametrize(
    ("scale", "ai", "expected"),
    [
        ([258.0, 300.0, 1790.0, 1808.0, 1810.0], None, 1808),
        ([258.0], 1805.0, 1805),
        # Too light for a cat, but something was there.
        ([258.0], None, 258),
        ([258.0], 120.0, 258),
        ([], 30.0, None),
        ([], None, None),
    ],
)
def test_weight_of_a_recording(
    scale: list[float], ai: float | None, expected: int | None
) -> None:
    recording = SimpleNamespace(weight_scale=scale, weight_ai=ai)
    assert recorder_module._grams(recording) == expected


NO_VISIT = {"trigger": "visit", "weight": None, "pets": [], "detections": ["cat"]}


@pytest.mark.parametrize(
    ("changes", "empty"),
    [
        ({}, True),
        ({"detections": []}, True),
        ({"scale_seconds": 2.9}, True),
        ({"assigned": True}, True),
        ({"camera_pets": [{"id": 7, "name": "Mia"}]}, True),
        ({"scale_seconds": 3.0}, False),
        ({"weight": 1700}, False),
        ({"pets": [{"id": 7, "name": "Mia"}]}, False),
        ({"detections": ["cat", "urination"]}, False),
        ({"detections": ["soft_stool"]}, False),
        ({"trigger": "manual"}, False),
        ({"trigger": "interrupted"}, False),
        ({"trigger": None}, False),
    ],
)
def test_without_visit(changes: dict, empty: bool) -> None:
    assert without_visit({**NO_VISIT, **changes}, recorder_module.MIN_ON_SCALE) is empty


def test_clip_without_data_is_never_without_visit() -> None:
    assert not without_visit({}, recorder_module.MIN_ON_SCALE)


def _set_meta(root: Path, day: str, stem: str, **meta) -> None:
    path = root / "luma-beef" / day / f"{stem}.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), **meta}))


async def test_delete_recordings_without_visit(
    hass: HomeAssistant,
    mqtt_mock: MqttMockHAClient,
    tmp_path: Path,
    hass_ws_client,
    hass_read_only_access_token: str,
) -> None:
    await async_setup_component(hass, "http", {})
    for day, stem, changes in (
        ("2026-12-14", "080000", {}),
        ("2026-12-15", "080000", {}),
        ("2026-12-15", "090000", {"weight": 1700}),
        ("2026-12-15", "100000", {}),
    ):
        _make_clip(tmp_path, day, stem, 10)
        _set_meta(tmp_path, day, stem, **NO_VISIT | changes)
    # No readable data: never offered, never deleted.
    _make_clip(tmp_path, "2026-12-15", "110000", 10)
    (tmp_path / "luma-beef" / "2026-12-15" / "110000.json").write_text("{")
    entry = await _setup(hass, tmp_path, record=False)
    ws = await hass_ws_client(hass)
    ids = iter(range(1, 100))

    async def ask(what: str, client=ws, **fields) -> dict:
        await client.send_json(
            {"id": next(ids), "type": f"{DOMAIN}/recordings/{what}", **fields}
        )
        response = await client.receive_json()
        await hass.async_block_till_done(wait_background_tasks=True)
        return response

    def key(clip: str) -> str:
        return f"{entry.entry_id}/{clip}"

    found = (await ask("without_visit"))["result"]
    assert [item["id"] for item in found["recordings"]] == [
        key("2026-12-15/100000"),
        key("2026-12-15/080000"),
        key("2026-12-14/080000"),
    ]
    assert found["size"] > 3 * 10
    assert (await ask("without_visit", device_id="nope"))["result"] == {
        "recordings": [],
        "size": 0,
    }

    # Since the preview one was given to a pet. Visits, unknown ones and
    # paths that are none stay out of it, also when asked for.
    recorder = entry.runtime_data.recorder
    assert await recorder.async_assign("2026-12-15", "100000", 7)
    visits = entry.runtime_data.data.visits_today(7)
    asked = [item["id"] for item in found["recordings"]]
    asked += [key("2026-12-15/090000"), key("2026-12-15/110000")]
    asked += [key("2026-12-15/235959"), key("../080000"), "nope/2026-12-15/080000", "x"]
    result = (await ask("delete_without_visit", recordings=asked))["result"]
    assert result["deleted"] == 2
    clips = await hass.async_add_executor_job(recorder.store.clips)
    assert [clip.key for clip in clips] == [
        "2026-12-15/110000",
        "2026-12-15/100000",
        "2026-12-15/090000",
    ]
    # No picture is left behind, nor the empty day.
    assert not (tmp_path / "luma-beef" / "2026-12-14").exists()
    assert not list((tmp_path / "luma-beef" / "2026-12-15").glob("080000*"))
    assert entry.runtime_data.data.visits_today(7) == visits

    reader = await hass_ws_client(hass, hass_read_only_access_token)
    for what, fields in (
        ("without_visit", {}),
        ("delete_without_visit", {"recordings": asked}),
    ):
        response = await ask(what, reader, **fields)
        assert response["error"]["code"] == "unauthorized"
