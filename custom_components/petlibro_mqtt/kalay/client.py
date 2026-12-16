"""LAN client for the camera of PETLIBRO devices (Kalay/TUTK family).

Pure Python, no Home Assistant imports. Port of the session logic of
pkg/petlibro in the go2rtc fork tannerln7/go2rtc (MIT, see
LICENSE-go2rtc.txt): handshake, AV login, receive reset, IOCtrl bootstrap,
receive reports and media reassembly (assembler.py). A session runs until
the caller stops it (live view) or until the first complete key frame
(still picture).

Sequence:

1. LAN_SEARCH3 and KNOCK2 to the camera (answers are optional), then the AV
   login pair with the firmware's fixed viewer login.
2. A timing feedback/probe pair, a receive report, and a reliable "receive
   reset" (id 1, boundary 0x3fff). Its completion anchors the AV sequence.
3. IOCtrls in the app's order, ending with IPCAM_START.
4. Media fragments arrive on UDP; receive reports every 100 ms tell the
   camera what arrived (positive and missing positions), reliable messages
   are acknowledged in the same report.
5. IPCAM_STOP when done. A camera that stops sending ends the session with
   KalayError; the caller may reconnect.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import contextlib
import logging
import os
import socket
import struct
import time

from .assembler import ReorderBuffer, VideoAssembler, VideoFrame, nal_types
from .crypto import reverse_transcode, transcode
from .packets import (
    APPLICATION_FAMILY,
    CONTROL_RECEIVE_RESET,
    CONTROL_RECEIVE_RESET_DONE,
    CONTROL_SENDER_CLEAR,
    CONTROL_SENDER_CLEARED,
    INTERNAL_FAMILY,
    IOCTL_GET_AUDIOOUTFORMAT_REQ,
    IOCTL_GET_STREAMCTRL_REQ,
    IOCTL_GET_VIDEOMODE_REQ,
    IOCTL_INNER_SEND_DATA_DELAY,
    IOCTL_START,
    IOCTL_STOP,
    LAN_PORT,
    MSG_KNOCK_RR2,
    MSG_LAN_SEARCH_R,
    MSG_SESSION_D2C,
    MediaFragment,
    ReceiveReport,
    ReliableFragment,
    build_alive,
    build_knock2,
    build_lan_search3,
    build_login_pair,
    build_outer,
    control_body,
    decode_media,
    decode_reliable,
    inner_data,
    ioctl_body,
    message_type,
    session_inner,
    timing_feedback,
    timing_probe,
)

_LOGGER = logging.getLogger(__name__)

__all__ = ["KalayClient", "KalayError", "VideoFrame", "nal_types"]

REPORT_INTERVAL = 0.1  # native receive-report gate
MAINTENANCE_INTERVAL = 0.02
ALIVE_INTERVAL = 1.5
# Waits during the handshake; the search and knock answers are optional.
# The PLLB001 camera never answers the search but answers the knock within
# milliseconds, so a long search wait only delays every session.
LAN_SEARCH_WAIT = 0.05
KNOCK_WAIT = 1.5
LOGIN_WAIT = 3.0
RESET_WAIT = 3.0
RESET_ID = 1
RESET_BOUNDARY = 0x3FFF
MAX_NACKS = 256
# A session without any datagram for this long has ended.
SILENCE_TIMEOUT = 8.0
_RECEIVE_BUFFER = 4 * 1024 * 1024


class KalayError(Exception):
    """The camera did not answer as expected."""


class _Protocol(asyncio.DatagramProtocol):
    def __init__(self, on_datagram: Callable[[bytes, tuple], None]) -> None:
        self._on_datagram = on_datagram

    def datagram_received(self, data: bytes, addr: tuple) -> None:
        self._on_datagram(data, addr)

    def error_received(self, exc: Exception) -> None:
        _LOGGER.debug("Camera socket error: %s", exc)


class KalayClient:
    """One viewing session with a camera."""

    def __init__(self, host: str, uid: str, port: int = LAN_PORT) -> None:
        """Prepare a session; nothing is sent before a fetch."""
        if len(uid) != 20:
            raise ValueError("The camera UID has 20 characters")
        self._host = host
        self._port = port
        self._uid = uid
        self._nonce = os.urandom(8)
        self._transport: asyncio.DatagramTransport | None = None
        self._handshake_queue: asyncio.Queue[bytes] = asyncio.Queue()
        self._in_session = False
        self._kseq = 2  # 0 and 1 are the login pair
        self._icounter = 0
        self._reliable_tx = 0
        self._reliable_group = 0
        self._pending: dict[int, list] = {}  # seq -> [inner, last sent]
        self._reliable_recv_ack = 0xFFFF
        self._reliable_rx: dict[int, ReliableFragment] = {}
        self._reset_done = asyncio.Event()
        self._media_before_reset: list[MediaFragment] = []
        # AV sequence state, anchored by the reset completion.
        self._anchored = False
        self._wrap = 0
        self._floor = 0
        self._frame_floor: int | None = None
        self._reported = 0
        self._watermark = 0
        self._high = 0
        self._seen: set[int] = set()
        self._send_count = 0
        self._report_force = False
        self._last_report = 0.0
        self._last_alive = 0.0
        self._last_datagram = 0.0
        self._last_tick = 0.0
        self._on_frame: Callable[[VideoFrame], None] | None = None
        self._failed: asyncio.Future[KalayError] | None = None
        self._assembler = VideoAssembler(self._frame_ready)
        self._reorder = ReorderBuffer(self._assembler.push)
        self._media_started = False
        self.stats = {"datagrams": 0, "media": 0, "reports": 0, "retries": 0}

    async def async_run(
        self,
        on_frame: Callable[[VideoFrame], None],
        done: asyncio.Future | None = None,
        connect_timeout: float = 20.0,
    ) -> None:
        """Run a session: `on_frame` gets every access unit.

        Returns when `done` completes; raises KalayError when the camera does
        not answer or stops sending.
        """
        loop = asyncio.get_running_loop()
        self._on_frame = on_frame
        self._failed = loop.create_future()
        maintenance: asyncio.Task | None = None
        try:
            try:
                async with asyncio.timeout(connect_timeout):
                    await self._async_open()
                    await self._async_handshake()
                    maintenance = loop.create_task(self._async_maintain())
                    await self._async_bootstrap()
            except TimeoutError as err:
                raise KalayError("The camera did not answer in time") from err
            waiters: list[asyncio.Future] = [self._failed]
            if done is not None:
                waiters.append(done)
            await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
            if self._failed.done():
                raise self._failed.result()
        finally:
            if maintenance:
                maintenance.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await maintenance
            self._close()

    async def async_fetch_keyframe(self, timeout: float = 20.0) -> bytes:
        """Connect, wait for one complete key frame and stop the session."""
        result: asyncio.Future[bytes] = asyncio.get_running_loop().create_future()

        def on_frame(frame: VideoFrame) -> None:
            if frame.keyframe and not result.done():
                result.set_result(frame.data)

        try:
            async with asyncio.timeout(timeout):
                await self.async_run(on_frame, result, timeout)
        except TimeoutError as err:
            raise KalayError("The camera did not send a key frame in time") from err
        return result.result()

    def _fail(self, error: KalayError) -> None:
        if self._failed is not None and not self._failed.done():
            self._failed.set_result(error)

    def _frame_ready(self, frame: VideoFrame) -> None:
        if self._on_frame is None:
            return
        try:
            self._on_frame(frame)
        except Exception:
            _LOGGER.exception("Error handling a camera frame")

    # --- transport ---------------------------------------------------------

    async def _async_open(self) -> None:
        loop = asyncio.get_running_loop()
        self._transport, _ = await loop.create_datagram_endpoint(
            lambda: _Protocol(self._datagram_received),
            local_addr=("0.0.0.0", 0),
            family=socket.AF_INET,
        )
        sock = self._transport.get_extra_info("socket")
        if sock is not None:
            with contextlib.suppress(OSError):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, _RECEIVE_BUFFER)

    def _close(self) -> None:
        if self._transport is None:
            return
        if self._media_started:
            self._media_started = False
            body = inner_data(
                self._icounter,
                APPLICATION_FAMILY,
                self._reliable_tx,
                self._reliable_group,
                ioctl_body(IOCTL_STOP),
            )
            self._icounter += 1
            self._reliable_tx += 1
            self._reliable_group += 1
            self._send_inner(body)
        self._transport.close()
        self._transport = None

    def _send(self, packet: bytes) -> None:
        if self._transport is not None:
            self._transport.sendto(transcode(packet), (self._host, self._port))

    def _send_inner(self, body: bytes) -> None:
        self._send(build_outer(self._nonce, self._kseq, body))
        self._kseq = (self._kseq + 1) & 0xFFFF

    def _datagram_received(self, data: bytes, addr: tuple) -> None:
        if addr[0] != self._host:
            return
        if addr[1] != self._port:
            self._port = addr[1]  # the camera may answer from another port
        self.stats["datagrams"] += 1
        self._last_datagram = time.monotonic()
        packet = reverse_transcode(data)
        if self._in_session:
            self._handle_session_packet(packet)
        else:
            self._handshake_queue.put_nowait(packet)

    # --- handshake ---------------------------------------------------------

    async def _async_wait_for(
        self, check: Callable[[bytes], bool], seconds: float
    ) -> bool:
        deadline = time.monotonic() + seconds
        while (left := deadline - time.monotonic()) > 0:
            try:
                packet = await asyncio.wait_for(self._handshake_queue.get(), left)
            except TimeoutError:
                return False
            if check(packet):
                return True
        return False

    async def _async_handshake(self) -> None:
        self._send(build_lan_search3(self._uid, self._nonce, 1))
        await self._async_wait_for(
            lambda p: message_type(p) == MSG_LAN_SEARCH_R, LAN_SEARCH_WAIT
        )
        self._send(build_lan_search3(self._uid, self._nonce, 2))
        await asyncio.sleep(0.03)
        self._send(build_knock2(self._uid, self._nonce))
        await self._async_wait_for(
            lambda p: message_type(p) == MSG_KNOCK_RR2, KNOCK_WAIT
        )
        seed = struct.unpack("<I", os.urandom(4))[0] & ~1
        login_a, login_b = build_login_pair(seed)
        self._send(build_outer(self._nonce, 0, login_a))
        self._send(build_outer(self._nonce, 1, login_b))

        def login_accepted(packet: bytes) -> bool:
            return (
                message_type(packet) == MSG_SESSION_D2C
                and len(packet) >= 0x1C + 0x1A
                and packet[0x1C + 1] == 0x21
                and packet[0x1C + 0x18] == 0
            )

        if not await self._async_wait_for(login_accepted, LOGIN_WAIT):
            raise KalayError("The camera did not accept the login")
        self._in_session = True

    # --- bootstrap -----------------------------------------------------------

    async def _async_bootstrap(self) -> None:
        tick = 0xC000
        self._send_inner(timing_feedback(self._icounter, 0x1F, tick, 4))
        self._icounter += 1
        self._send_report()
        self._send_inner(timing_probe(self._icounter, tick))
        self._icounter += 1
        self._send_reliable(
            INTERNAL_FAMILY,
            control_body(CONTROL_RECEIVE_RESET, RESET_ID, RESET_BOUNDARY, 0),
        )
        try:
            await asyncio.wait_for(self._reset_done.wait(), RESET_WAIT)
        except TimeoutError as err:
            raise KalayError("The camera did not complete the receive reset") from err
        for payload in (
            ioctl_body(IOCTL_GET_VIDEOMODE_REQ),
            ioctl_body(IOCTL_GET_STREAMCTRL_REQ),
            ioctl_body(IOCTL_GET_AUDIOOUTFORMAT_REQ),
            ioctl_body(IOCTL_INNER_SEND_DATA_DELAY, b"\0\0"),
            ioctl_body(IOCTL_START),
        ):
            self._send_reliable(APPLICATION_FAMILY, payload)
            await asyncio.sleep(0.04)
        self._media_started = True
        self._send_report()

    # --- reliable messages -------------------------------------------------

    def _send_reliable(self, family: int, payload: bytes) -> None:
        seq = self._reliable_tx
        self._reliable_tx = (self._reliable_tx + 1) & 0xFFFF
        inner = inner_data(self._icounter, family, seq, self._reliable_group, payload)
        self._icounter = (self._icounter + 1) & 0xFFFF
        self._reliable_group = (self._reliable_group + 1) & 0xFFFFFFFF
        self._pending[seq] = [inner, time.monotonic()]
        self._send_inner(inner)

    def _retry_reliable(self, now: float) -> None:
        for entry in self._pending.values():
            if now - entry[1] >= REPORT_INTERVAL:
                self._send_inner(entry[0])
                entry[1] = now
                self.stats["retries"] += 1

    def _accept_reliable_ack(self, ack: int) -> None:
        if ((self._reliable_tx - 1 - ack) & 0xFFFF) >= 0x8000:
            return
        for seq in [s for s in self._pending if ((ack - s) & 0xFFFF) < 0x8000]:
            del self._pending[seq]

    def _receive_reliable(self, fragment: ReliableFragment) -> None:
        delta = (fragment.seq - self._reliable_recv_ack) & 0xFFFF
        if delta == 0 or delta >= 0x8000 or fragment.seq in self._reliable_rx:
            return
        if len(self._reliable_rx) >= 256:
            return
        self._reliable_rx[fragment.seq] = fragment
        while first := self._reliable_rx.get((self._reliable_recv_ack + 1) & 0xFFFF):
            if first.index != 0 or not self._complete_reliable(first):
                return

    def _complete_reliable(self, first: ReliableFragment) -> bool:
        parts = []
        for i in range(first.total):
            part = self._reliable_rx.get((first.seq + i) & 0xFFFF)
            if (
                part is None
                or part.index != i
                or part.total != first.total
                or part.frame != first.frame
                or part.family != first.family
            ):
                return False
            parts.append(part)
        for part in parts:
            del self._reliable_rx[part.seq]
        self._reliable_recv_ack = parts[-1].seq
        self._report_force = True
        self._handle_reliable_message(first.family, b"".join(p.body for p in parts))
        return True

    def _handle_reliable_message(self, family: int, body: bytes) -> None:
        if family != INTERNAL_FAMILY or len(body) != 12:
            return  # IOCtrl responses: not needed for a key frame
        op, op_id, boundary, frame = struct.unpack("<IHHI", body)
        if op == CONTROL_RECEIVE_RESET_DONE:
            if self._anchored or op_id != RESET_ID or boundary != RESET_BOUNDARY:
                return
            self._anchor(boundary, frame)
            self._reset_done.set()
            pending, self._media_before_reset = self._media_before_reset, []
            for media in pending:
                self._accept_media(media)
        elif op == CONTROL_SENDER_CLEAR:
            # The camera dropped queued media up to this point.
            if self._anchored and (position := self._extend(boundary)) is not None:
                self._discard_through(position)
            self._send_reliable(
                INTERNAL_FAMILY,
                control_body(CONTROL_SENDER_CLEARED, op_id, boundary, frame),
            )
        elif op == CONTROL_RECEIVE_RESET:
            # The camera resets its receive direction; we send no media.
            self._send_reliable(
                INTERNAL_FAMILY,
                control_body(CONTROL_RECEIVE_RESET_DONE, op_id, boundary, 0xFFFFFFFF),
            )

    # --- media ---------------------------------------------------------------

    def _anchor(self, boundary: int, frame: int) -> None:
        self._anchored = True
        self._floor = boundary
        self._frame_floor = frame
        self._wrap = boundary + 1
        self._reported = self._watermark = self._high = boundary
        self._seen.clear()
        self._report_force = True
        self._reorder.start(boundary + 1)

    def _discard_through(self, position: int) -> None:
        """The camera will not send anything up to `position`."""
        if position > self._watermark:
            self._watermark = position
            self._seen = {p for p in self._seen if p > position}
            while self._watermark + 1 in self._seen:
                self._seen.discard(self._watermark + 1)
                self._watermark += 1
        self._reported = max(self._reported, position)
        self._high = max(self._high, position)
        self._report_force = True
        self._assembler.reset()
        self._reorder.discard_through(position)

    def _extend(self, wire: int) -> int | None:
        last = self._wrap & 0xFFFF
        forward = (wire - last) & 0xFFFF
        if forward < 0x8000:
            return self._wrap + forward
        back = (last - wire) & 0xFFFF
        if back > self._wrap:
            return None
        return self._wrap - back

    def _accept_media(self, media: MediaFragment) -> None:
        if not self._anchored:
            if len(self._media_before_reset) < 256:
                self._media_before_reset.append(media)
            return
        position = self._extend(media.seq)
        if position is None or position <= self._floor:
            return
        if position > self._watermark and position - self._watermark >= 0x8000:
            return
        if (
            self._frame_floor is not None
            and _int32(media.frame - self._frame_floor) <= 0
        ):
            return
        if position > self._high:
            self._high = position
        if position > self._wrap:
            self._wrap = position
        self._mark_received(position)
        self.stats["media"] += 1
        self._reorder.add(position, media)

    def _mark_received(self, position: int) -> None:
        if position <= self._watermark or position in self._seen:
            return
        self._seen.add(position)
        while self._watermark + 1 in self._seen:
            self._seen.discard(self._watermark + 1)
            self._watermark += 1

    # --- session packets and reports -------------------------------------

    def _handle_session_packet(self, packet: bytes) -> None:
        inner = session_inner(packet, self._nonce)
        if inner is None:
            return
        kind = inner[0]
        if kind == 0x09:
            count = struct.unpack_from("<H", inner, 14)[0] if len(inner) >= 16 else 0
            if len(inner) >= 24 and len(inner) == max(24, 22 + 2 * count):
                self._accept_reliable_ack(struct.unpack_from("<H", inner, 12)[0])
            return
        if kind == 0x0A:
            if len(inner) >= 12 and inner[1] & 0x08:
                stamp = struct.unpack_from("<H", inner, 8)[0]
                self._send_inner(timing_feedback(0, 0, stamp, 0))
            return
        if kind != 0x0C:
            return
        if (fragment := decode_reliable(inner)) is not None:
            self._receive_reliable(fragment)
            return
        if (media := decode_media(inner)) is not None:
            self._accept_media(media)

    def _send_report(self) -> None:
        now = time.monotonic()
        if self._anchored:
            base = self._reported
            high = min(self._high, base + 0xFFFF)
            missing: list[int] = []
            for position in range(base + 1, high + 1):
                if position <= self._watermark or position in self._seen:
                    continue
                if len(missing) == MAX_NACKS:
                    high = position - 1
                    break
                missing.append(position - base)
            av_base, av_high = base & 0xFFFF, high & 0xFFFF
        else:
            av_base = av_high = 0xFFFF
            missing = []
            high = base = 0
        report = ReceiveReport(
            ordinal=self._icounter,
            av_base=av_base,
            av_high=av_high,
            reliable_recv_ack=self._reliable_recv_ack,
            missing=tuple(missing),
            send_count=self._send_count,
            tick=int(time.time() * 1000) & 0xFFFF,
        )
        self._icounter = (self._icounter + 1) & 0xFFFF
        self._send_count = (self._send_count + 1) & 0xFFFF
        self._send_inner(report.encode())
        if self._anchored:
            self._reported = max(self._reported, min(self._watermark, high))
        self._last_report = now
        self._report_force = False
        self.stats["reports"] += 1

    async def _async_maintain(self) -> None:
        while True:
            await asyncio.sleep(MAINTENANCE_INTERVAL)
            now = time.monotonic()
            if now - self._last_alive >= ALIVE_INTERVAL:
                self._send(build_alive(self._nonce))
                self._last_alive = now
            self._retry_reliable(now)
            if self._report_force or now - self._last_report >= REPORT_INTERVAL:
                self._send_report()
            if self._anchored and now - self._last_tick >= REPORT_INTERVAL:
                self._last_tick = now
                self._reorder.tick()
            if self._in_session and now - self._last_datagram > SILENCE_TIMEOUT:
                self._fail(KalayError("The camera stopped sending"))


def _int32(value: int) -> int:
    value &= 0xFFFFFFFF
    return value - 0x100000000 if value & 0x80000000 else value
