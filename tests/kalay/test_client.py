"""Camera client against a simulated camera on localhost."""

import asyncio
import struct
from unittest.mock import patch

import pytest

from custom_components.petlibro_mqtt.kalay import client as kalay_client
from custom_components.petlibro_mqtt.kalay.client import (
    KalayClient,
    KalayError,
    nal_types,
)
from custom_components.petlibro_mqtt.kalay.crypto import reverse_transcode, transcode
from custom_components.petlibro_mqtt.kalay.packets import (
    APPLICATION_FAMILY,
    CHANNEL_INTER,
    CONTROL_RECEIVE_RESET,
    CONTROL_RECEIVE_RESET_DONE,
    INTERNAL_FAMILY,
    IOCTL_START,
    IOCTL_STOP,
    MSG_LAN_SEARCH3,
    MSG_LAN_SEARCH_R,
    MSG_SESSION_C2D,
    decode_reliable,
    xor_body,
)
from tests.kalay.test_packets import media_inner

UID = "A" * 20
KEYFRAME = (
    b"\x00\x00\x00\x01\x67"
    + b"S" * 20
    + b"\x00\x00\x00\x01\x68"
    + b"P" * 4
    + b"\x00\x00\x00\x01\x65"
    + bytes(range(256)) * 10
)
TRAILER = bytes((0x4E, 0, 1, 0, 1)) + bytes(7) + struct.pack("<I", 1000)
FIRST_SEQ = 0x4000  # receive reset boundary 0x3fff + 1

# socket_enabled runs after the plugins' setup hooks; the markers alone depend
# on the order in which pytest loads the plugins.
pytestmark = [
    pytest.mark.enable_socket,
    pytest.mark.allow_hosts(["127.0.0.1"]),
    pytest.mark.usefixtures("socket_enabled"),
]


def _d2c(nonce: bytes, seq: int, inner: bytes) -> bytes:
    """A camera session packet."""
    header = bytearray(28)
    header[0:4] = b"\x04\x02\x1b\x0a"
    struct.pack_into("<HHHH", header, 4, len(inner) + 12, seq, 0x0408, 0x0021)
    header[12:14] = nonce[:2]
    struct.pack_into("<I", header, 16, 12)
    header[20:28] = nonce
    return bytes(header) + inner


def _camera_reliable(seq: int, family: int, body: bytes) -> bytes:
    """A reliable message from the camera (its bodies are not XORed)."""
    head = bytearray(36)
    head[0], head[2] = 0x0C, 0x0C
    struct.pack_into("<HHHHH", head, 16, family, seq, 1, 0, len(body))
    return bytes(head) + body


class FakeCamera(asyncio.DatagramProtocol):
    """Answers like a PETLIBRO camera, with configurable misbehaviour."""

    def __init__(
        self, *, accept_login=True, reverse=False, drop_index=None, answer_search=True
    ) -> None:
        self.accept_login = accept_login
        self.answer_search = answer_search
        self.reverse = reverse
        self.drop_index = drop_index
        self.transport: asyncio.DatagramTransport | None = None
        self.ops: list[int] = []
        self.reports: list[bytes] = []
        self.media: dict[int, bytes] = {}
        self._out_seq = 0

    def connection_made(self, transport) -> None:
        self.transport = transport

    def _send(self, packet: bytes, addr) -> None:
        self.transport.sendto(transcode(packet), addr)

    def datagram_received(self, data: bytes, addr) -> None:
        packet = reverse_transcode(data)
        kind = struct.unpack_from("<H", packet, 8)[0]
        if kind == MSG_LAN_SEARCH3:
            if not self.answer_search:
                return
            reply = bytearray(24)
            reply[0:4] = b"\x04\x02\x1b\x02"
            struct.pack_into("<H", reply, 8, MSG_LAN_SEARCH_R)
            self._send(bytes(reply), addr)
            return
        if kind != MSG_SESSION_C2D:
            return
        nonce, seq, inner = (
            packet[20:28],
            struct.unpack_from("<H", packet, 6)[0],
            packet[28:],
        )
        if seq in (0, 1) and len(inner) >= 570:
            if inner[1] == 0x20 and self.accept_login:
                accepted = bytearray(0x1C)
                accepted[1] = 0x21
                self._send(_d2c(nonce, 0, bytes(accepted)), addr)
            return
        if inner[0] == 0x09:
            self.reports.append(inner)
            count = struct.unpack_from("<H", inner, 14)[0]
            base = struct.unpack_from("<H", inner, 8)[0]
            for i in range(count):
                offset = struct.unpack_from("<H", inner, 22 + 2 * i)[0]
                resend = self.media.get((base + offset) & 0xFFFF)
                if resend is not None:
                    again = bytearray(resend)
                    again[16] += 1  # retransmission channel
                    self._send(_d2c(nonce, 0, bytes(again)), addr)
            return
        fragment = decode_reliable(inner)
        if fragment is None:
            return
        op = struct.unpack_from("<I", xor_body(fragment.body))[0]
        self.ops.append(op)
        if fragment.family == INTERNAL_FAMILY and op == CONTROL_RECEIVE_RESET:
            body = struct.pack(
                "<IHHI", CONTROL_RECEIVE_RESET_DONE, 1, 0x3FFF, 0xFFFFFFFF
            )
            self._send(
                _d2c(nonce, 0, _camera_reliable(self._out_seq, INTERNAL_FAMILY, body)),
                addr,
            )
            self._out_seq += 1
        elif fragment.family == APPLICATION_FAMILY and op == IOCTL_START:
            self._send_keyframe(nonce, addr)

    def _send_keyframe(self, nonce: bytes, addr) -> None:
        chunks = [KEYFRAME[i : i + 1000] for i in range(0, len(KEYFRAME), 1000)]
        total = len(chunks)
        packets = [
            # A P-frame fragment first: not part of a key frame.
            (
                None,
                media_inner(FIRST_SEQ, 1, 16, True, 1, b"p" + TRAILER, CHANNEL_INTER),
            )
        ]
        for index, chunk in enumerate(chunks):
            seq = FIRST_SEQ + 1 + index
            end = index == total - 1
            inner = media_inner(
                seq,
                total,
                16 if end else index,
                end,
                2,
                chunk + (TRAILER if end else b""),
            )
            self.media[seq] = inner
            packets.append((index, inner))
        if self.reverse:
            packets.reverse()
        for index, inner in packets:
            if index is not None and index == self.drop_index:
                continue
            self._send(_d2c(nonce, 0, inner), addr)


async def _fetch(camera: FakeCamera, timeout: float = 5.0) -> bytes:
    loop = asyncio.get_running_loop()
    transport, _ = await loop.create_datagram_endpoint(
        lambda: camera, local_addr=("127.0.0.1", 0)
    )
    port = transport.get_extra_info("sockname")[1]
    try:
        with (
            patch.object(kalay_client, "LAN_SEARCH_WAIT", 0.05),
            patch.object(kalay_client, "KNOCK_WAIT", 0.05),
            patch.object(kalay_client, "LOGIN_WAIT", 0.3),
        ):
            return await KalayClient("127.0.0.1", UID, port).async_fetch_keyframe(
                timeout
            )
    finally:
        await asyncio.sleep(0.05)  # let the STOP arrive
        transport.close()


def test_nal_types() -> None:
    assert nal_types(KEYFRAME) == [7, 8, 5]


async def test_fetch_keyframe() -> None:
    camera = FakeCamera()
    assert await _fetch(camera) == KEYFRAME
    assert CONTROL_RECEIVE_RESET in camera.ops
    assert camera.ops[-1] == IOCTL_STOP
    assert camera.reports


async def test_silent_search_does_not_delay_the_session() -> None:
    # The real camera never answers the LAN search; the session must not
    # wait long for it (it waited a full second before).
    camera = FakeCamera(answer_search=False)
    loop = asyncio.get_running_loop()
    transport, _ = await loop.create_datagram_endpoint(
        lambda: camera, local_addr=("127.0.0.1", 0)
    )
    port = transport.get_extra_info("sockname")[1]
    try:
        with patch.object(kalay_client, "KNOCK_WAIT", 0.05):
            started = loop.time()
            keyframe = await KalayClient("127.0.0.1", UID, port).async_fetch_keyframe(
                5.0
            )
            elapsed = loop.time() - started
    finally:
        await asyncio.sleep(0.05)
        transport.close()
    assert keyframe == KEYFRAME
    assert elapsed < 0.5


async def test_fragments_out_of_order() -> None:
    assert await _fetch(FakeCamera(reverse=True)) == KEYFRAME


async def test_lost_fragment_is_requested_again() -> None:
    camera = FakeCamera(drop_index=1)
    assert await _fetch(camera) == KEYFRAME
    # A report named the missing position, the camera sent it again.
    assert any(struct.unpack_from("<H", report, 14)[0] for report in camera.reports)


async def test_login_refused() -> None:
    with pytest.raises(KalayError, match="login"):
        await _fetch(FakeCamera(accept_login=False))


async def test_no_camera() -> None:
    with pytest.raises(KalayError):
        await _fetch(FakeCamera(accept_login=False), timeout=0.1)


def test_uid_length() -> None:
    with pytest.raises(ValueError):
        KalayClient("127.0.0.1", "short")
