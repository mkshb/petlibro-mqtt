"""Live view of one camera as MPEG-TS over HTTP on 127.0.0.1.

No Home Assistant imports (aiohttp only). Home Assistant's stream
integration or its go2rtc reads the URL like any MPEG-TS source. The camera
session runs only while someone watches: it starts with the first viewer and
ends IDLE_STOP seconds after the last one left. Listeners inside the
integration (the recorder) count as viewers. A camera that stops sending is
reconnected with a growing pause.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import contextlib
from dataclasses import dataclass, field
import logging
import secrets
import socket
import time

from aiohttp import web

from .assembler import VideoFrame
from .client import KalayClient, KalayError
from .mpegts import MpegTsMuxer

_LOGGER = logging.getLogger(__name__)

IDLE_STOP = 10.0
RETRY_MIN = 1.0
RETRY_MAX = 30.0
VIEWER_QUEUE = 250  # about ten seconds of video


@dataclass(eq=False)
class _Viewer:
    """One HTTP client: its own muxer, waits for a key frame to start."""

    queue: asyncio.Queue[bytes] = field(
        default_factory=lambda: asyncio.Queue(VIEWER_QUEUE)
    )
    muxer: MpegTsMuxer = field(default_factory=MpegTsMuxer)
    waiting: bool = True
    closed: bool = False

    def offer(self, frame: VideoFrame) -> None:
        if self.closed or (self.waiting and not frame.keyframe):
            return
        if self.queue.full():
            # Too slow: start again at the next key frame.
            while not self.queue.empty():
                self.queue.get_nowait()
            self.waiting = True
            return
        self.waiting = False
        self.queue.put_nowait(
            self.muxer.mux(frame.data, frame.keyframe, frame.timestamp_ms)
        )

    def close(self) -> None:
        """End the response: an empty chunk tells the handler to stop."""
        self.closed = True
        while not self.queue.empty():
            self.queue.get_nowait()
        self.queue.put_nowait(b"")


class CameraStream:
    """Serves one camera; created per device."""

    def __init__(
        self,
        name: str,
        host: Callable[[], str | None],
        uid: Callable[[], str | None],
        client_factory: Callable[[str, str], KalayClient] = KalayClient,
    ) -> None:
        """`host` and `uid` are read whenever a session starts."""
        self._name = name
        self._host = host
        self._uid = uid
        self._client_factory = client_factory
        self._token = secrets.token_urlsafe(16)
        self._runner: web.AppRunner | None = None
        self._port: int | None = None
        self._viewers: set[_Viewer] = set()
        self._listeners: list[Callable[[VideoFrame], None]] = []
        self._session: asyncio.Task | None = None
        self._stop_session: asyncio.Future | None = None
        self._idle: asyncio.TimerHandle | None = None
        self._stopped = False
        self._start_lock = asyncio.Lock()
        self.last_keyframe: bytes | None = None
        self.last_keyframe_at = 0.0

    def add_listener(
        self, on_frame: Callable[[VideoFrame], None]
    ) -> Callable[[], None]:
        """Receive every frame; the camera session runs while one listens."""
        self._listeners.append(on_frame)
        self._ensure_session()

        def remove() -> None:
            if on_frame in self._listeners:
                self._listeners.remove(on_frame)
            self._idle_later()

        return remove

    @property
    def _wanted(self) -> bool:
        return not self._stopped and bool(self._viewers or self._listeners)

    def _ensure_session(self) -> None:
        """Start the camera session if it does not run."""
        if self._idle:
            self._idle.cancel()
            self._idle = None
        if not self.active and self._wanted:
            self._session = asyncio.get_running_loop().create_task(
                self._async_session(), name=f"{self._name} camera"
            )

    def _idle_later(self) -> None:
        """End the session IDLE_STOP seconds after the last one left."""
        if not self._wanted and not self._stopped and self._idle is None:
            self._idle = asyncio.get_running_loop().call_later(
                IDLE_STOP, self._idle_stop
            )

    @property
    def active(self) -> bool:
        """A camera session is running."""
        return self._session is not None and not self._session.done()

    async def async_url(self) -> str:
        """URL of the stream; starts the local HTTP server on first use."""
        async with self._start_lock:
            if self._runner is None:
                app = web.Application()
                app.router.add_get("/{token}.ts", self._async_handle)
                runner = web.AppRunner(app, handle_signals=False, access_log=None)
                await runner.setup()
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sock.bind(("127.0.0.1", 0))
                self._port = sock.getsockname()[1]
                await web.SockSite(runner, sock).start()
                self._runner = runner
        return f"http://127.0.0.1:{self._port}/{self._token}.ts"

    async def async_stop(self) -> None:
        """End the session and the HTTP server.

        Viewers are sent away first: the HTTP server would otherwise wait
        for them, and Home Assistant's stream stays connected while the
        entry unloads.
        """
        self._stopped = True
        self._listeners.clear()
        for viewer in self._viewers:
            viewer.close()
        if self._idle:
            self._idle.cancel()
            self._idle = None
        self._end_session()
        if self._session:
            with contextlib.suppress(asyncio.CancelledError):
                await self._session
        if self._runner:
            await self._runner.cleanup()
            self._runner = None

    async def _async_handle(self, request: web.Request) -> web.StreamResponse:
        if request.match_info["token"] != self._token or self._stopped:
            raise web.HTTPNotFound
        response = web.StreamResponse(
            headers={"Content-Type": "video/mp2t", "Cache-Control": "no-store"}
        )
        await response.prepare(request)
        viewer = _Viewer()
        self._viewers.add(viewer)
        self._ensure_session()
        try:
            while True:
                try:
                    chunk = await asyncio.wait_for(viewer.queue.get(), 5)
                except TimeoutError:
                    # No video: end if the viewer is gone meanwhile.
                    if request.transport is None or request.transport.is_closing():
                        break
                    continue
                if not chunk:
                    break
                await response.write(chunk)
        except (ConnectionError, asyncio.CancelledError):
            pass
        finally:
            self._viewers.discard(viewer)
            self._idle_later()
        return response

    def _idle_stop(self) -> None:
        self._idle = None
        if not self._wanted:
            self._end_session()

    def _end_session(self) -> None:
        if self._stop_session and not self._stop_session.done():
            self._stop_session.set_result(None)

    def _on_frame(self, frame: VideoFrame) -> None:
        if frame.keyframe:
            self.last_keyframe = frame.data
            self.last_keyframe_at = time.monotonic()
        for viewer in self._viewers:
            viewer.offer(frame)
        for listener in list(self._listeners):
            try:
                listener(frame)
            except Exception:
                _LOGGER.exception("%s: frame listener failed", self._name)

    async def _async_session(self) -> None:
        retry = RETRY_MIN
        loop = asyncio.get_running_loop()
        while self._wanted:
            host, uid = self._host(), self._uid()
            if not host or not uid:
                _LOGGER.debug("%s: camera address or UID unknown", self._name)
                return
            self._stop_session = loop.create_future()
            try:
                await self._client_factory(host, uid).async_run(
                    self._on_frame, self._stop_session
                )
            except (KalayError, OSError) as err:
                _LOGGER.debug("%s: camera session ended: %s", self._name, err)
                await asyncio.sleep(retry)
                retry = min(retry * 2, RETRY_MAX)
                continue
            if self._stop_session.done():
                return
            retry = RETRY_MIN
