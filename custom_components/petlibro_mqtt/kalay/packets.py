"""Packet layouts of the PETLIBRO Kalay/TUTK LAN protocol.

Pure Python, no Home Assistant imports. Port of pkg/petlibro/templates.go
and the envelope parsers of transport.go from the go2rtc fork
tannerln7/go2rtc (MIT, see LICENSE-go2rtc.txt), where the field meanings are
documented in detail.
"""

from __future__ import annotations

from dataclasses import dataclass
import struct

from .crypto import reverse_transcode

LAN_PORT = 32761

MAGIC_VERSION = 0x1D  # outer byte 2 from the client
DEVICE_MAGIC_VERSION = 0x1B  # also accepted from the camera
FLAGS_CONTROL = 0x02
FLAGS_SESSION = 0x0B
FLAGS_RECV = 0x0A
FLAGS_ALIVE = 0x0A

MSG_LAN_SEARCH3 = 0x0601
MSG_LAN_SEARCH_R = 0x0602
MSG_KNOCK2 = 0x0402
MSG_KNOCK_RR2 = 0x0404
MSG_SESSION_C2D = 0x0407
MSG_SESSION_D2C = 0x0408
MSG_ALIVE_C2D = 0x0427

SDK_VERSION = bytes((0x00, 0x08, 0x03, 0x04))

# IOCtrl types (TUTK AVIOCTRLDEFs names).
IOCTL_INNER_SEND_DATA_DELAY = 0x00FF
IOCTL_START = 0x01FF
IOCTL_STOP = 0x02FF
IOCTL_GET_STREAMCTRL_REQ = 0x0322
IOCTL_GET_AUDIOOUTFORMAT_REQ = 0x032A
IOCTL_GET_VIDEOMODE_REQ = 0x0372

# Reliable message families and internal control operations.
INTERNAL_FAMILY = 0x1000
APPLICATION_FAMILY = 0x7000
CONTROL_SENDER_CLEAR = 0x22
CONTROL_SENDER_CLEARED = 0x23
CONTROL_RECEIVE_RESET = 0x24
CONTROL_RECEIVE_RESET_DONE = 0x25

# Media channels (wire value -> canonical channel, retransmitted?).
CHANNEL_AUDIO = 0x03
CHANNEL_KEY = 0x05
CHANNEL_INTER = 0x07
_MEDIA_CHANNELS = {
    0x03: (CHANNEL_AUDIO, False),
    0x04: (CHANNEL_AUDIO, True),
    0x05: (CHANNEL_KEY, False),
    0x06: (CHANNEL_KEY, True),
    0x07: (CHANNEL_INTER, False),
    0x08: (CHANNEL_INTER, True),
}
MAX_MEDIA_FRAGMENTS = 257
CODEC_H264 = 0x4E

# The firmware's fixed viewer login (not a user secret: changing the camera
# password in the app does not change what the camera accepts here).
_VIEW_ACCOUNT = b"admin"
_VIEW_PASSWORD = b"888888"
_PADDED_LEN = 0x101
_ACCOUNT_HEAD_LEN = 12
_ACCOUNT_TAIL_LEN = _PADDED_LEN - _ACCOUNT_HEAD_LEN
_TRAILER_OFFSET = _ACCOUNT_TAIL_LEN + _PADDED_LEN
_OPCODE_SUPPORT = (0x001F07FB, 0, 0, 0x00030000)
_LOGIN_A_HEAD = bytes(
    (0x00, 0x00, 0x0C, 0x00) + (0,) * 12 + (0x22, 0x02, 0x01, 0x00) + (0,) * 4
)
_LOGIN_B_HEAD = bytes(
    (0x00, 0x20, 0x0C, 0x00) + (0,) * 12 + (0x24, 0x02, 0x00, 0x00) + (0,) * 4
)

# Second scrambling layer on IOCtrl bodies: a repeating XOR.
_XOR_KEY = b"Charlie is the d"


def xor_body(data: bytes) -> bytes:
    """XOR an IOCtrl body with the 16-byte key (its own inverse)."""
    return bytes(b ^ _XOR_KEY[i % 16] for i, b in enumerate(data))


def build_outer(
    nonce: bytes, seq: int, body: bytes, flags: int = FLAGS_SESSION
) -> bytes:
    """Outer 28-byte session header plus body (client to camera)."""
    return (
        struct.pack(
            "<4BHHHH2sBBI",
            0x04,
            0x02,
            MAGIC_VERSION,
            flags,
            len(body) + 12,
            seq & 0xFFFF,
            MSG_SESSION_C2D,
            0x0021,
            nonce[:2],
            0,  # channel id
            0,  # datatype
            0x0000000C,
        )
        + nonce
        + body
    )


def build_lan_search3(uid: str, nonce: bytes, w3: int) -> bytes:
    """LAN search for one camera UID."""
    packet = bytearray(88)
    packet[0:4] = bytes((0x04, 0x02, MAGIC_VERSION, FLAGS_CONTROL))
    struct.pack_into("<H", packet, 4, 72)
    struct.pack_into("<HH", packet, 8, MSG_LAN_SEARCH3, 0x0021)
    packet[0x10:0x24] = uid.encode()[:20].ljust(20, b"\0")
    packet[0x34:0x38] = SDK_VERSION
    packet[0x38:0x40] = nonce
    packet[0x40] = w3
    packet[0x4A:0x52] = b"00000000"
    return bytes(packet)


def build_knock2(uid: str, nonce: bytes) -> bytes:
    """Second leg of the LAN probe."""
    packet = bytearray(52)
    packet[0:4] = bytes((0x04, 0x02, MAGIC_VERSION, FLAGS_CONTROL))
    struct.pack_into("<H", packet, 4, 36)
    struct.pack_into("<HH", packet, 8, MSG_KNOCK2, 0x0033)
    packet[0x10:0x24] = uid.encode()[:20].ljust(20, b"\0")
    packet[0x24:0x2C] = nonce
    packet[0x30:0x34] = SDK_VERSION
    return bytes(packet)


def build_alive(nonce: bytes) -> bytes:
    """Session keepalive."""
    packet = bytearray(24)
    packet[0:4] = bytes((0x04, 0x02, MAGIC_VERSION, FLAGS_ALIVE))
    struct.pack_into("<H", packet, 4, 8)
    struct.pack_into("<HH", packet, 8, MSG_ALIVE_C2D, 0x0012)
    packet[0x10:0x18] = nonce
    return bytes(packet)


def _build_login(head: bytes, serial: int, login1: bool) -> bytes:
    wrapper = bytearray(head) + _VIEW_ACCOUNT.ljust(_ACCOUNT_HEAD_LEN, b"\0")
    struct.pack_into("<I", wrapper, 0x14, serial & 0xFFFFFFFF)
    plain = bytearray(_TRAILER_OFFSET + (34 if login1 else 32))
    plain[_ACCOUNT_TAIL_LEN : _ACCOUNT_TAIL_LEN + len(_VIEW_PASSWORD)] = _VIEW_PASSWORD
    struct.pack_into("<II4I", plain, _TRAILER_OFFSET, 1, 4, *_OPCODE_SUPPORT)
    plain[_TRAILER_OFFSET + 0x18] = 0  # auth type: password
    plain[_TRAILER_OFFSET + 0x1C] = 1  # video on connect
    # In the login the camera expects the receiving direction of the cipher.
    return bytes(wrapper) + reverse_transcode(bytes(plain))


def build_login_pair(seed: int) -> tuple[bytes, bytes]:
    """The two AV login bodies; the second serial is the first plus one."""
    return _build_login(_LOGIN_A_HEAD, seed, False), _build_login(
        _LOGIN_B_HEAD, seed + 1, True
    )


def inner_data(
    counter: int, family: int, seq: int, group: int, payload: bytes
) -> bytes:
    """A reliable message (IOCtrl or internal control), one fragment."""
    return struct.pack(
        "<BBHH10sHHIIII",
        0x0C,
        0x00,
        0x000C,
        counter & 0xFFFF,
        b"",
        family,
        seq & 0xFFFF,
        1,  # fragment total 1, index 0
        len(payload),
        group & 0xFFFFFFFF,
        0,
    ) + xor_body(payload)


def ioctl_body(ctrl: int, payload: bytes = b"\0" * 8) -> bytes:
    """IOCtrl type followed by its payload (default: 8 zero bytes)."""
    return struct.pack("<I", ctrl) + payload


def control_body(op: int, op_id: int, boundary: int, frame: int) -> bytes:
    """Internal control: reset/clear requests and their completions."""
    return struct.pack("<IHHI", op, op_id, boundary, frame & 0xFFFFFFFF)


def timing_feedback(ordinal: int, last_recv: int, stamp: int, metric: int) -> bytes:
    """Inner type 0x0b."""
    return struct.pack(
        "<BBHHHIII", 0x0B, 0, 0x0C, ordinal & 0xFFFF, last_recv, stamp, metric, 0
    )


def timing_probe(ordinal: int, stamp: int) -> bytes:
    """Inner type 0x0a, sent once during the bootstrap."""
    return struct.pack(
        "<BBHHHIHH", 0x0A, 0x08, 0x0C, ordinal & 0xFFFF, 0, stamp, 0x0032, 0
    )


@dataclass(frozen=True, slots=True)
class ReceiveReport:
    """Inner type 0x09: which AV sequence positions arrived."""

    ordinal: int
    av_base: int
    av_high: int
    reliable_recv_ack: int
    missing: tuple[int, ...]
    send_count: int
    tick: int

    def encode(self) -> bytes:
        """Wire form."""
        body = bytearray(max(24, 22 + 2 * len(self.missing)))
        struct.pack_into(
            "<BBHHHHHHHHHH",
            body,
            0,
            0x09,
            0,
            0x0C,
            self.ordinal & 0xFFFF,
            0,
            self.av_base & 0xFFFF,
            self.av_high & 0xFFFF,
            self.reliable_recv_ack & 0xFFFF,
            len(self.missing),
            0,  # state
            self.send_count & 0xFFFF,
            self.tick & 0xFFFF,
        )
        for i, offset in enumerate(self.missing):
            struct.pack_into("<H", body, 22 + 2 * i, offset)
        return bytes(body)


def session_inner(packet: bytes, nonce: bytes) -> bytes | None:
    """The inner body of a camera session packet for this session, else None."""
    if (
        len(packet) < 29
        or packet[0:2] != b"\x04\x02"
        or packet[2] not in (MAGIC_VERSION, DEVICE_MAGIC_VERSION)
        or packet[3] != FLAGS_RECV
        or struct.unpack_from("<H", packet, 8)[0] != MSG_SESSION_D2C
    ):
        return None
    length = struct.unpack_from("<H", packet, 4)[0] - 12
    if length < 1 or length != len(packet) - 28 or packet[20:28] != nonce:
        return None
    return packet[28:]


def message_type(packet: bytes) -> int | None:
    """Outer message type, None for a short packet."""
    if len(packet) < 12:
        return None
    return struct.unpack_from("<H", packet, 8)[0]


@dataclass(frozen=True, slots=True)
class ReliableFragment:
    """One fragment of a reliable message from the camera."""

    seq: int
    total: int
    index: int
    frame: int
    family: int
    body: bytes


def decode_reliable(inner: bytes) -> ReliableFragment | None:
    """Parse a reliable fragment, None if it is something else."""
    if len(inner) < 36 or inner[0] != 12 or inner[1] != 0:
        return None
    if struct.unpack_from("<H", inner, 2)[0] not in (11, 12):
        return None
    family, seq, total, index, length = struct.unpack_from("<HHHHH", inner, 16)
    frame = struct.unpack_from("<I", inner, 28)[0]
    if family not in (INTERNAL_FAMILY, APPLICATION_FAMILY):
        return None
    if not 0 < total <= 128 or index >= total or not 0 < length <= 1024:
        return None
    if len(inner) != 36 + length:
        return None
    return ReliableFragment(seq, total, index, frame, family, bytes(inner[36:]))


@dataclass(frozen=True, slots=True)
class MediaFragment:
    """One validated media fragment (audio or video source data)."""

    channel: int
    retransmit: bool
    seq: int  # AV sequence (u16 on the wire)
    total: int
    index: int  # data index; on the end fragment the metadata length
    is_end: bool
    frame: int
    payload: bytes

    @property
    def metadata_len(self) -> int:
        """Metadata length at the end of an end fragment."""
        return self.index if self.is_end else 0


def decode_media(inner: bytes) -> MediaFragment | None:
    """Parse and checksum a media fragment, None if invalid."""
    if len(inner) < 36 or inner[0] != 12 or inner[1] & ~13 & 0xFF:
        return None
    if struct.unpack_from("<H", inner, 2)[0] not in (11, 12):
        return None
    offset = 24 if inner[1] & 8 else 16
    if len(inner) < offset + 20:
        return None
    header = inner[offset : offset + 20]
    mapped = _MEDIA_CHANNELS.get(header[0])
    if mapped is None:
        return None
    channel, retransmit = mapped
    sub_flag = header[1]
    seq, total, index, length, checksum, frame, _media_no = struct.unpack_from(
        "<HHHHHII", header, 2
    )
    is_end = sub_flag == 1
    if (
        sub_flag > 1
        or bool(inner[1] & 1) != is_end
        or not 0 < total <= MAX_MEDIA_FRAGMENTS
        or not 0 < length <= 1024
        or len(inner) < offset + 20 + length
    ):
        return None
    if (not is_end and index >= total) or (is_end and index > length):
        return None
    payload = bytes(inner[offset + 20 : offset + 20 + length])
    total_sum = channel + sum(header[1:10]) + sum(header[12:20]) + sum(payload)
    if total_sum & 0xFFFF != checksum:
        return None
    return MediaFragment(channel, retransmit, seq, total, index, is_end, frame, payload)
