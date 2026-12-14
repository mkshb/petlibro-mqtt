"""Minimal MPEG-TS muxer for one H.264 video stream.

Pure Python, no Home Assistant imports. Wraps H.264 access units (Annex-B)
into transport stream packets without re-encoding, so Home Assistant's
stream integration or go2rtc can read the camera like any MPEG-TS source.

One program, one video stream: PAT and PMT before every key frame, PES
packets with a PTS on the 90 kHz clock, PCR in the adaptation field of the
first packet of each frame.
"""

from __future__ import annotations

import struct

PACKET_SIZE = 188
PMT_PID = 0x1000
VIDEO_PID = 0x0100
STREAM_TYPE_H264 = 0x1B
CLOCK = 90_000
FRAME_TICKS = CLOCK // 25  # fallback frame duration: 25 fps
START_PTS = CLOCK  # one second, so the PCR before it stays positive
PCR_LEAD = CLOCK // 5  # PCR 200 ms ahead of presentation
_ACCESS_UNIT_DELIMITER = b"\x00\x00\x00\x01\x09\xf0"


def _crc32_mpeg(data: bytes) -> int:
    crc = 0xFFFFFFFF
    for byte in data:
        crc ^= byte << 24
        for _ in range(8):
            crc = (
                (crc << 1) ^ 0x04C11DB7 if crc & 0x80000000 else crc << 1
            ) & 0xFFFFFFFF
    return crc


def _section(table_id: int, table_ext: int, body: bytes) -> bytes:
    """A PSI section with CRC, preceded by the pointer field."""
    length = 5 + len(body) + 4
    header = struct.pack(">BHHBBB", table_id, 0xB000 | length, table_ext, 0xC1, 0, 0)
    section = header + body
    return b"\x00" + section + struct.pack(">I", _crc32_mpeg(section))


PAT = _section(0x00, 1, struct.pack(">HH", 1, 0xE000 | PMT_PID))
PMT = _section(
    0x02,
    1,
    struct.pack(">HH", 0xE000 | VIDEO_PID, 0xF000)
    + struct.pack(">BHH", STREAM_TYPE_H264, 0xE000 | VIDEO_PID, 0xF000),
)


def _timestamp(marker: int, value: int) -> bytes:
    """A 33-bit PES timestamp in its 5-byte form."""
    value &= (1 << 33) - 1
    return bytes(
        (
            marker << 4 | (value >> 29) & 0x0E | 1,
            (value >> 22) & 0xFF,
            (value >> 14) & 0xFE | 1,
            (value >> 7) & 0xFF,
            (value << 1) & 0xFE | 1,
        )
    )


def _pcr(value: int) -> bytes:
    base = value & ((1 << 33) - 1)
    return struct.pack(">IH", base >> 1, ((base & 1) << 15) | 0x7E00)


class MpegTsMuxer:
    """Turns access units into TS packets; one instance per output."""

    def __init__(self) -> None:
        """Start with fresh continuity counters and clock."""
        self._counters: dict[int, int] = {}
        self._first_ms: int | None = None
        self._last_pts: int | None = None

    def _packets(
        self,
        pid: int,
        payload: bytes,
        *,
        pcr: int | None = None,
        random_access: bool = False,
    ) -> bytes:
        out = bytearray()
        first = True
        while first or payload:
            flags = b""
            if first and (pcr is not None or random_access):
                flags = bytes(
                    ((0x40 if random_access else 0) | (0x10 if pcr is not None else 0),)
                ) + (_pcr(pcr) if pcr is not None else b"")
            space = PACKET_SIZE - 4 - (1 + len(flags) if flags else 0)
            if len(payload) >= space:
                chunk = payload[:space]
                field = bytes((len(flags),)) + flags if flags else b""
            else:
                # Fill the packet with an adaptation field.
                chunk = payload
                field_size = PACKET_SIZE - 4 - len(chunk)  # incl. its length byte
                if field_size == 1:
                    field = b"\x00"
                else:
                    body = flags or b"\x00"
                    body += b"\xff" * (field_size - 1 - len(body))
                    field = bytes((field_size - 1,)) + body
            payload = payload[len(chunk) :]
            counter = self._counters.get(pid, 0)
            self._counters[pid] = (counter + 1) & 0x0F
            control = 0x30 if field else 0x10
            header = struct.pack(
                ">BHB", 0x47, (0x4000 if first else 0) | pid, control | counter
            )
            packet = header + field + chunk
            if len(packet) != PACKET_SIZE:
                raise ValueError("TS packet size")
            out += packet
            first = False
        return bytes(out)

    def _pts(self, timestamp_ms: int | None) -> int:
        if timestamp_ms is not None:
            if self._first_ms is None:
                self._first_ms = timestamp_ms
            pts = START_PTS + ((timestamp_ms - self._first_ms) & 0xFFFFFFFF) * 90
        elif self._last_pts is not None:
            pts = self._last_pts + FRAME_TICKS
        else:
            pts = START_PTS
        if self._last_pts is not None and pts <= self._last_pts:
            pts = self._last_pts + 1
        self._last_pts = pts
        return pts

    def mux(
        self, access_unit: bytes, keyframe: bool, timestamp_ms: int | None
    ) -> bytes:
        """TS packets for one access unit (PAT/PMT first on key frames)."""
        pts = self._pts(timestamp_ms)
        pes = (
            struct.pack(">IHBBB", 0x000001E0, 0, 0x80, 0x80, 5)
            + _timestamp(0x2, pts)
            + _ACCESS_UNIT_DELIMITER
            + access_unit
        )
        out = b""
        if keyframe:
            out += self._packets(0x0000, PAT) + self._packets(PMT_PID, PMT)
        return out + self._packets(
            VIDEO_PID, pes, pcr=max(pts - PCR_LEAD, 0), random_access=keyframe
        )
