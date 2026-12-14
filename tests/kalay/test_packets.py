"""Camera protocol: scrambling and packet layouts."""

import struct

from custom_components.petlibro_mqtt.kalay.crypto import reverse_transcode, transcode
from custom_components.petlibro_mqtt.kalay.packets import (
    APPLICATION_FAMILY,
    CHANNEL_KEY,
    CONTROL_RECEIVE_RESET_DONE,
    INTERNAL_FAMILY,
    ReceiveReport,
    build_login_pair,
    build_outer,
    decode_media,
    decode_reliable,
    inner_data,
    ioctl_body,
    session_inner,
    timing_feedback,
    timing_probe,
    xor_body,
)

# Camera packets captured in the go2rtc fork's tests (tannerln7/go2rtc,
# capture_bootstrap_test.go, MIT): session nonce and three scrambled
# datagrams. The first completes the receive reset, the last answers
# GETAUDIOOUTFORMAT.
CAPTURE_NONCE = bytes.fromhex("d2f1d00ffaa10ecf")
CAPTURE_RESET_DONE = bytes.fromhex(
    "4e6f4d1d40de60cb3d2c882d80efcada913e872c8e6080cacdbd280c61e536c46e2e8d9c"
    "40d040ca2d6d280c40e4cad86e2e8d8c40d040ca2d6d280c80e4cbd8666861726d699a1f"
    "968cdf8b"
)
CAPTURE_AUDIO_FORMAT = bytes.fromhex(
    "4e6f4d1d40de60cb3d24882d40eecadc913e872c8e6080cacdbd280c61e536c46e2e8d9c"
    "40e640ca2d0d880c40e4cbd86e2e8dac40d140ca2d6d280c40e5cbd8662e8ded40d130da"
    "2dcd3a2c40e4cbd8"
)


def test_scrambling_round_trip() -> None:
    data = bytes(range(256)) * 3
    for length in (0, 1, 2, 4, 7, 8, 15, 16, 17, 32, 100, 767):
        assert reverse_transcode(transcode(data[:length])) == data[:length]
        assert transcode(reverse_transcode(data[:length])) == data[:length]
    assert transcode(data[:32]) != data[:32]


def test_captured_reset_completion() -> None:
    packet = reverse_transcode(CAPTURE_RESET_DONE)
    assert transcode(packet) == CAPTURE_RESET_DONE
    assert packet[:4] == b"\x04\x02\x1b\x0a"
    inner = session_inner(packet, CAPTURE_NONCE)
    assert inner is not None
    fragment = decode_reliable(inner)
    assert fragment is not None
    assert (fragment.family, fragment.seq, fragment.total) == (INTERNAL_FAMILY, 0, 1)
    # Camera bodies are not XORed.
    assert struct.unpack("<IHHI", fragment.body) == (
        CONTROL_RECEIVE_RESET_DONE,
        1,
        0x3FFF,
        0xFFFFFFFF,
    )
    # Another session's nonce does not match.
    assert session_inner(packet, bytes(8)) is None


def test_captured_ioctl_answer() -> None:
    inner = session_inner(reverse_transcode(CAPTURE_AUDIO_FORMAT), CAPTURE_NONCE)
    fragment = decode_reliable(inner)
    assert fragment.family == APPLICATION_FAMILY
    assert fragment.seq == 3
    assert struct.unpack_from("<I", fragment.body)[0] == 0x032B


def test_outer_header() -> None:
    nonce = bytes(range(8))
    packet = build_outer(nonce, 0x1234, b"body")
    assert packet[:4] == b"\x04\x02\x1d\x0b"
    assert struct.unpack_from("<HHHH", packet, 4) == (16, 0x1234, 0x0407, 0x0021)
    assert packet[12:14] == nonce[:2]
    assert struct.unpack_from("<I", packet, 16)[0] == 12
    assert packet[20:28] == nonce
    assert packet[28:] == b"body"


def test_login_pair() -> None:
    login_a, login_b = build_login_pair(0x10)
    assert (len(login_a), len(login_b)) == (570, 572)
    assert struct.unpack_from("<I", login_a, 0x14)[0] == 0x10
    assert struct.unpack_from("<I", login_b, 0x14)[0] == 0x11
    assert login_a[0x18:0x24] == b"admin".ljust(12, b"\0")
    # The rest is scrambled with the receiving direction of the cipher.
    plain = transcode(login_b[0x24:])
    assert plain[245:251] == b"888888"
    assert struct.unpack_from("<II", plain, 502) == (1, 4)
    assert plain[502 + 0x1C] == 1


def test_reliable_message_layout() -> None:
    inner = inner_data(7, APPLICATION_FAMILY, 3, 9, ioctl_body(0x01FF))
    assert len(inner) == 36 + 12
    assert inner[:4] == b"\x0c\x00\x0c\x00"
    assert struct.unpack_from("<HHHHHH", inner, 4)[0] == 7
    assert struct.unpack_from("<HHHHH", inner, 16) == (APPLICATION_FAMILY, 3, 1, 0, 12)
    assert struct.unpack_from("<I", inner, 28)[0] == 9
    assert xor_body(inner[36:]) == ioctl_body(0x01FF)


def test_control_layouts() -> None:
    assert len(timing_feedback(1, 0x1F, 0xC000, 4)) == 20
    assert len(timing_probe(2, 0xC000)) == 16
    report = ReceiveReport(5, 0x3FFF, 0x4002, 0xFFFF, (2,), 1, 0xABCD).encode()
    assert len(report) == 24
    assert struct.unpack_from("<BBHHHHHHHHHHH", report) == (
        9,
        0,
        12,
        5,
        0,
        0x3FFF,
        0x4002,
        0xFFFF,
        1,
        0,
        1,
        0xABCD,
        2,
    )


def media_inner(
    seq: int,
    total: int,
    index: int,
    end: bool,
    frame: int,
    payload: bytes,
    channel: int = CHANNEL_KEY,
) -> bytes:
    """A camera media fragment (normal layout) with a valid checksum."""
    header = bytearray(20)
    header[0] = channel
    header[1] = 1 if end else 0
    struct.pack_into("<HHHH", header, 2, seq, total, index, len(payload))
    struct.pack_into("<II", header, 12, frame, frame)
    checksum = (sum(header) - header[10] - header[11] + sum(payload)) & 0xFFFF
    struct.pack_into("<H", header, 10, checksum)
    prefix = bytearray(16)
    prefix[0] = 0x0C
    prefix[1] = 1 if end else 0
    struct.pack_into("<H", prefix, 2, 12)
    return bytes(prefix) + bytes(header) + payload


def test_media_fragment() -> None:
    inner = media_inner(0x4000, 3, 1, False, 7, b"\x01\x02\x03")
    media = decode_media(inner)
    assert media is not None
    assert (media.channel, media.seq, media.total, media.index) == (
        CHANNEL_KEY,
        0x4000,
        3,
        1,
    )
    assert media.payload == b"\x01\x02\x03"
    assert not media.retransmit
    # A retransmission uses the next channel byte; the checksum uses the
    # canonical one.
    retransmitted = bytearray(inner)
    retransmitted[16] = 0x06
    media = decode_media(bytes(retransmitted))
    assert media is not None and media.retransmit and media.channel == CHANNEL_KEY
    broken = bytearray(inner)
    broken[-1] ^= 0xFF
    assert decode_media(bytes(broken)) is None


def test_end_fragment() -> None:
    trailer = bytes((0x4E, 0, 1, 0, 1)) + bytes(7) + struct.pack("<I", 1234)
    media = decode_media(media_inner(0x4002, 3, 16, True, 7, b"tail" + trailer))
    assert media is not None
    assert media.is_end
    assert media.metadata_len == 16
