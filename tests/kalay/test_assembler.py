"""Camera media: reordering, frame assembly, fast scrambling path."""

import os
import struct
from unittest.mock import patch

from custom_components.petlibro_mqtt.kalay import crypto
from custom_components.petlibro_mqtt.kalay.assembler import (
    ReorderBuffer,
    VideoAssembler,
    VideoFrame,
    frame_metadata,
)
from custom_components.petlibro_mqtt.kalay.packets import (
    CHANNEL_AUDIO,
    CHANNEL_INTER,
    CHANNEL_KEY,
    MediaFragment,
)

IDR = b"\x00\x00\x00\x01\x67SPS\x00\x00\x00\x01\x68PPS\x00\x00\x00\x01\x65" + b"I" * 50
P = b"\x00\x00\x00\x01\x41" + b"p" * 30


def _meta(ts: int, key: bool) -> bytes:
    return bytes((0x4E, 0, 1 if key else 0, 0, 1)) + bytes(7) + struct.pack("<I", ts)


def _fragments(channel: int, frame: int, data: bytes, ts: int, size: int = 20):
    """Data fragments plus end fragment, as the camera splits a frame."""
    chunks = [data[i : i + size] for i in range(0, len(data), size)]
    total = len(chunks)
    out = [
        MediaFragment(channel, False, 0, total, i, False, frame, chunk)
        for i, chunk in enumerate(chunks[:-1])
    ]
    out.append(
        MediaFragment(
            channel,
            False,
            0,
            total,
            16,
            True,
            frame,
            chunks[-1] + _meta(ts, channel == CHANNEL_KEY),
        )
    )
    return out


def _run(fragments) -> tuple[list[VideoFrame], VideoAssembler]:
    frames: list[VideoFrame] = []
    assembler = VideoAssembler(frames.append)
    for fragment in fragments:
        assembler.push(fragment)
    return frames, assembler


def test_frame_metadata() -> None:
    assert frame_metadata(b"x" + _meta(1234, True)) == 1234
    assert frame_metadata(b"x" * 20) is None


def test_gop() -> None:
    frames, _ = _run(
        _fragments(CHANNEL_INTER, 1, P, 960)  # before any key frame: dropped
        + _fragments(CHANNEL_KEY, 2, IDR, 1000)
        + [MediaFragment(CHANNEL_AUDIO, False, 0, 1, 0, False, 3, b"aac")]
        + _fragments(CHANNEL_INTER, 3, P, 1040)
        + _fragments(CHANNEL_INTER, 4, P, 1080)
    )
    assert [(f.keyframe, f.timestamp_ms) for f in frames] == [
        (True, 1000),
        (False, 1040),
        (False, 1080),
    ]
    assert frames[0].data == IDR
    assert frames[1].data == P


def test_gapped_p_frame_poisons_until_key_frame() -> None:
    broken = _fragments(CHANNEL_INTER, 3, P, 1040)
    del broken[0]
    frames, assembler = _run(
        _fragments(CHANNEL_KEY, 2, IDR, 1000)
        + broken
        + _fragments(CHANNEL_INTER, 4, P, 1080)  # references the lost one
        + _fragments(CHANNEL_KEY, 5, IDR, 2000)
        + _fragments(CHANNEL_INTER, 6, P, 2040)
    )
    assert [f.timestamp_ms for f in frames] == [1000, 2000, 2040]
    assert assembler.dropped == 2


def test_key_frame_without_end_is_flushed() -> None:
    key = _fragments(CHANNEL_KEY, 2, IDR, 1000)[:-1]
    frames, _ = _run(key + _fragments(CHANNEL_INTER, 3, P, 1040))
    assert frames[0].keyframe
    # Flushed at the first P-frame fragment, which has no timestamp yet.
    assert frames[0].timestamp_ms is None
    assert IDR.startswith(frames[0].data)


def test_reorder_buffer() -> None:
    delivered: list[int] = []
    buffer = ReorderBuffer(lambda media: delivered.append(media.index))
    buffer.start(100)

    def add(position: int) -> None:
        buffer.add(
            position, MediaFragment(CHANNEL_KEY, False, 0, 1, position, False, 0, b"")
        )

    add(101)
    add(100)
    assert delivered == [100, 101]
    add(100)  # old
    add(103)
    assert delivered == [100, 101]
    # Far enough ahead: the hole at 102 is skipped.
    for position in range(104, 112):
        add(position)
    buffer.tick()
    assert delivered == [100, 101, *range(103, 112)]
    assert buffer.skipped == 1
    # Stalled: nothing newer arrives, the hole is skipped after five ticks.
    add(113)
    for _ in range(4):
        buffer.tick()
    assert delivered[-1] == 111
    buffer.tick()
    buffer.tick()
    assert delivered[-1] == 113


def test_numpy_and_pure_python_agree() -> None:
    for length in (64, 100, 1100):
        data = os.urandom(length)
        fast = crypto.transcode(data), crypto.reverse_transcode(data)
        with patch.object(crypto, "np", None):
            slow = crypto.transcode(data), crypto.reverse_transcode(data)
        assert fast == slow
