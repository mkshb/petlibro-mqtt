"""Turn camera media fragments into H.264 access units.

Pure Python, no Home Assistant imports. Follows pkg/petlibro/assembler.go of
the go2rtc fork tannerln7/go2rtc (MIT, see LICENSE-go2rtc.txt):

- Fragments are handed on in AV sequence order (ReorderBuffer). A position
  that does not arrive is skipped when newer data is 8 positions ahead or
  nothing new came for five maintenance ticks.
- Key frames (channel 0x05) and P-frames (0x07) are assembled separately.
  The end fragment carries the last bytes plus 16 bytes of metadata with the
  camera's millisecond timestamp.
- A P-frame with a gap is dropped, and so is every following P-frame until
  the next key frame (they reference each other). A key frame with a gap is
  still emitted: artefacts for a moment are better than a frozen picture.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
import struct

from .packets import CHANNEL_INTER, CHANNEL_KEY, CODEC_H264, MediaFragment

FORCE_DRAIN_DISTANCE = 8
FORCE_DRAIN_STALL_TICKS = 5


def nal_types(data: bytes) -> list[int]:
    """NAL unit types in an Annex-B buffer, in order."""
    types: list[int] = []
    i = 0
    while (i := data.find(b"\x00\x00\x01", i)) != -1:
        if i + 3 < len(data):
            types.append(data[i + 3] & 0x1F)
        i += 3
    return types


@dataclass(frozen=True, slots=True)
class VideoFrame:
    """One H.264 access unit (Annex-B)."""

    data: bytes
    keyframe: bool
    timestamp_ms: int | None  # camera clock


def frame_metadata(payload: bytes) -> int | None:
    """Timestamp from the 16-byte metadata of an end fragment, if valid."""
    if len(payload) < 16 or payload[-16] != CODEC_H264:
        return None
    meta = payload[-15:]
    if meta[0] != 0 or meta[1] not in (0, 1) or meta[2] != 0 or any(meta[4:11]):
        return None
    return struct.unpack_from("<I", meta, 11)[0]


@dataclass
class _Channel:
    """Assembly state of one video channel."""

    frame: int = 0
    pending: bool = False
    total: int = 0
    expect: int = 0
    received: int = 0
    gapped: bool = False
    parts: list[bytes] = field(default_factory=list)

    def reset(self) -> None:
        self.pending = False
        self.total = self.expect = self.received = 0
        self.gapped = False
        self.parts = []


class VideoAssembler:
    """Fragments in AV order in, access units out."""

    def __init__(self, emit: Callable[[VideoFrame], None]) -> None:
        """Call `emit` for every usable access unit."""
        self._emit = emit
        self._channels = {CHANNEL_KEY: _Channel(), CHANNEL_INTER: _Channel()}
        self._poisoned = True  # wait for a key frame
        self.dropped = 0

    def reset(self) -> None:
        """Forget partial frames (after a discard by the camera)."""
        for channel in self._channels.values():
            channel.reset()
        self._poisoned = True

    def push(self, media: MediaFragment) -> None:
        """Take the next fragment in AV order."""
        asm = self._channels.get(media.channel)
        if asm is None:
            return  # audio
        timestamp = None
        tail = media.payload
        if media.is_end:
            tail = media.payload[: len(media.payload) - media.metadata_len]
            if media.metadata_len:
                timestamp = frame_metadata(media.payload)
                if timestamp is None:
                    # Unknown metadata: not a usable access unit.
                    self.reset()
                    return
        if asm.pending and media.frame != asm.frame:
            if media.channel == CHANNEL_KEY:
                self._flush_key(None)
            else:
                self._drop(asm)
        if not asm.pending or media.frame != asm.frame:
            asm.reset()
            asm.pending = True
            asm.frame = media.frame
            asm.total = media.total
        if asm.total != media.total:
            self._drop(asm)
            return
        key = self._channels[CHANNEL_KEY]
        if media.channel == CHANNEL_INTER and key.pending and key.parts:
            # The key frame's end never came; use what arrived.
            self._flush_key(timestamp - 40 if timestamp and timestamp >= 40 else None)
        if not media.is_end:
            if media.index != asm.expect:
                asm.gapped = True
            asm.expect = media.index + 1
            asm.received += 1
            asm.parts.append(media.payload)
            return
        asm.parts.append(tail)
        expected = asm.total - 1
        if asm.received < expected:
            asm.gapped = True
        if expected >= 1 and asm.received == 0:
            self._drop(asm)
            return
        data = b"".join(asm.parts)
        gapped = asm.gapped
        asm.reset()
        if gapped and media.channel == CHANNEL_INTER:
            self._poisoned = True
            self.dropped += 1
            return
        self._output(data, timestamp)

    def _drop(self, asm: _Channel) -> None:
        asm.reset()
        self._poisoned = True
        self.dropped += 1

    def _flush_key(self, timestamp: int | None) -> None:
        key = self._channels[CHANNEL_KEY]
        data = b"".join(key.parts)
        key.reset()
        if data:
            self._output(data, timestamp)

    def _output(self, data: bytes, timestamp: int | None) -> None:
        if len(data) < 5:
            return
        keyframe = 5 in nal_types(data)
        if keyframe:
            self._poisoned = False
        elif self._poisoned:
            self.dropped += 1
            return
        self._emit(VideoFrame(data, keyframe, timestamp))


class ReorderBuffer:
    """Hands fragments on in AV sequence order, skipping lost positions."""

    def __init__(self, deliver: Callable[[MediaFragment], None]) -> None:
        """Deliver in order to `deliver`."""
        self._deliver = deliver
        self._buffer: dict[int, MediaFragment] = {}
        self._next = 0
        self._high = 0
        self._last_high = 0
        self._stall = 0
        self.skipped = 0

    def start(self, first: int) -> None:
        """First position expected (after the receive reset)."""
        self._buffer.clear()
        self._next = first
        self._high = self._last_high = first - 1
        self._stall = 0

    def add(self, position: int, media: MediaFragment) -> None:
        """A fragment at its extended AV position."""
        if position < self._next or position in self._buffer:
            return
        self._buffer[position] = media
        self._high = max(self._high, position)
        self._drain()

    def discard_through(self, position: int) -> None:
        """The camera will not send anything up to `position`."""
        for stale in [p for p in self._buffer if p <= position]:
            del self._buffer[stale]
        if self._next <= position:
            self._next = position + 1
        self._high = max(self._high, position)
        self._drain()

    def _drain(self) -> None:
        while (media := self._buffer.pop(self._next, None)) is not None:
            self._next += 1
            self._deliver(media)

    def tick(self) -> None:
        """Skip positions that will not come any more (call every 100 ms)."""
        if not self._buffer:
            self._stall = 0
            self._last_high = self._high
            return
        if self._high == self._last_high:
            self._stall += 1
        else:
            self._stall = 0
            self._last_high = self._high
        stalled = self._stall >= FORCE_DRAIN_STALL_TICKS
        threshold = self._high if stalled else self._high - FORCE_DRAIN_DISTANCE
        for position in sorted(self._buffer):
            if position > threshold:
                break
            self.skipped += position - self._next
            media = self._buffer.pop(position)
            self._next = position + 1
            self._deliver(media)
        self._drain()
        if stalled:
            self._stall = 0
