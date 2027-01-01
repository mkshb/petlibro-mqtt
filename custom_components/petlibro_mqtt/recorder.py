"""Records visits: one video per visit, kept on disk for a number of days.

A visit starts when a cat is inside: on the scale (`weightPottyPetState`) or
seen in the drum by the camera's AI (`aiPetState`; a light cat may not reach
the scale's threshold). It ends TAIL seconds after it left and nobody is
near any more. "Cat nearby"
(`petCloseState`, the proximity sensor) usually comes first: it opens the
camera session, so the video starts up to LEAD_IN seconds before the cat
stepped in. Without it the first seconds are missing (a session needs 2 to
9 s). A button records a clip of a fixed length, also with recording off.

The camera also sees cats that only walk past or look in (in six days of use:
272 of 305 clips without anything on the scale). So a clip is kept only if
the scale held a cat for MIN_ON_SCALE seconds, the device gave the visit to a
pet, or someone pressed the button; the option "record_all" keeps them all.

Per clip: an MP4 (the camera's H.264, not re-encoded), a JPEG thumbnail and a
JSON file with start, duration, detections and weight (see recordings.py).
"""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable
import contextlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta, tzinfo
import json
import logging
from pathlib import Path
import shutil
from statistics import median
import time
from typing import TYPE_CHECKING, Any, BinaryIO

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import (
    async_track_time_change,
    async_track_time_interval,
)
from homeassistant.util import dt as dt_util, slugify

from .const import (
    CONF_MODEL,
    CONF_RECORD_ALL,
    CONF_RECORD_VISITS,
    CONF_RECORDING,
    CONF_RECORDING_FOLDER,
    CONF_RECORDING_KEEP_DAYS,
    CONF_RECORDING_MAX_GB,
    CONF_SERIAL,
    DEFAULT_KEEP_DAYS,
    DOMAIN,
)
from .kalay.assembler import VideoFrame
from .kalay.mpegts import MpegTsMuxer
from .media import (
    first_frame_jpeg,
    keyframe_crop_jpeg,
    keyframe_to_jpeg,
    remux_to_mp4,
)
from .protocol import Message
from .protocol.visits import MIN_PET_G, VisitRecord, scale_samples
from .recordings import Clip, ClipStore, default_root, without_visit, write_meta

if TYPE_CHECKING:
    from .coordinator import PetlibroCoordinator

_LOGGER = logging.getLogger(__name__)

# Luma fields: cat on the scale or seen by the AI, something near the device.
SCALE_FIELD = "weightPottyPetState"
INSIDE_FIELDS = (SCALE_FIELD, "aiPetState")
NEARBY_FIELD = "petCloseState"

LEAD_IN = 10.0  # seconds of video kept before a visit starts
TAIL = 10.0  # seconds recorded after the cat left
ARM_TIMEOUT = 30.0  # the camera session ends when nobody is near this long
MAX_CLIP = 600.0  # a clip ends after this long in any case
MIN_CLIP = 2.0  # shorter clips are dropped
# A cat on the scale this long without a break makes a clip a visit; a paw or
# the drum returning after a clean is shorter.
MIN_ON_SCALE = 3.0
MANUAL_CLIP = 30.0  # length of a clip from the button
THUMBNAIL_AFTER = 3.0  # the thumbnail is a key frame this long after the start
# A picture of the drum before the visit needs at least this much lead-in;
# with less the first frame already shows the cat.
BEFORE_MIN_LEAD_IN = 2.0
TICK = timedelta(seconds=1)
# The device names the cat in PET_POTTY_EVENT when it leaves; that can come
# after the clip ended. The last clip takes it for this long.
LATE_PET = 120.0
# Memory limits (the camera sends about 10 MB a minute). Video waiting to be
# written: when the storage is this far behind (a hanging NAS), the clip
# stops taking frames and ends with what was written. Lead-in kept before a
# visit, also when key frames stop coming.
MAX_QUEUED_BYTES = 32 * 1024 * 1024
LEAD_IN_MAX_BYTES = 16 * 1024 * 1024
# No new clip while less is free in the recording folder; checked in the
# executor this often.
MIN_FREE_BYTES = 512 * 1024 * 1024
SPACE_CHECK_EVERY = 60.0
ISSUE_LOW_SPACE = "recording_low_space"
ISSUE_WRITE_FAILED = "recording_write_failed"


def _monotonic() -> float:
    """Seconds clock for the recorder's timeouts (tests replace it)."""
    return time.monotonic()


class ClipWriter:
    """Writes one clip as MPEG-TS; file access runs in the executor."""

    def __init__(self, hass: HomeAssistant, store: ClipStore, start: datetime) -> None:
        """Start writing a clip that starts at `start` (local time)."""
        self.day: str | None = None
        self.stem: str | None = None
        self.frames = 0
        # When the first frame arrived: the video starts there.
        self.first_frame_at: datetime | None = None
        self._muxer = MpegTsMuxer()
        self._waiting = True
        self._queue: asyncio.Queue[bytes | None] = asyncio.Queue()
        # Bytes in the queue; past MAX_QUEUED_BYTES the clip takes no more.
        self._queued = 0
        self.overflowed = False
        self._task = hass.async_create_background_task(
            self._async_run(hass, store, start), "petlibro_mqtt recording"
        )

    def add(self, frame: VideoFrame) -> None:
        """Add a frame; the clip starts at its first key frame."""
        if (
            self._task.done()
            or self.overflowed
            or (self._waiting and not frame.keyframe)
        ):
            return
        chunk = self._muxer.mux(frame.data, frame.keyframe, frame.timestamp_ms)
        if self._queued + len(chunk) > MAX_QUEUED_BYTES:
            # The storage does not keep up. Stop here rather than leave a gap
            # in the middle of the video.
            self.overflowed = True
            return
        if self._waiting:
            self.first_frame_at = dt_util.now()
        self._waiting = False
        self.frames += 1
        self._queued += len(chunk)
        self._queue.put_nowait(chunk)

    async def _async_run(
        self, hass: HomeAssistant, store: ClipStore, start: datetime
    ) -> None:
        self.day, self.stem = await hass.async_add_executor_job(store.new_clip, start)
        path = store.part_path(self.day, self.stem)
        file: BinaryIO = await hass.async_add_executor_job(path.open, "wb")
        try:
            while True:
                chunk = await self._queue.get()
                if chunk is None:
                    break
                chunks = [chunk]
                done = False
                while not self._queue.empty():
                    more = self._queue.get_nowait()
                    if more is None:
                        done = True
                        break
                    chunks.append(more)
                data = b"".join(chunks)
                await hass.async_add_executor_job(file.write, data)
                self._queued -= len(data)
                if done:
                    break
        finally:
            await hass.async_add_executor_job(file.close)

    async def async_close(self) -> None:
        """Write what is left and close the file. Raises OSError on failure."""
        self._queue.put_nowait(None)
        await self._task


@dataclass
class _Recording:
    """A clip while it records."""

    trigger: str
    start: datetime
    started: float  # monotonic
    writer: ClipWriter
    lead_in: float
    thumbnail_at: int | None  # camera ms of the wanted thumbnail
    thumbnail: bytes | None = None
    thumbnail_final: bool = False
    detections: set[str] = field(default_factory=set)
    # The device's verdict (PET_POTTY_EVENT); the camera's matches during the
    # visit apart from it: the device may give the visit to no pet.
    pet_ids: set[int] = field(default_factory=set)
    camera_pet_ids: set[int] = field(default_factory=set)
    # Grams: the scale's values during the clip (net of the tare), else the
    # AI's weight of what it saw.
    weight_ai: float | None = None
    weight_scale: list[float] = field(default_factory=list)
    # The drum before the cat (first key frame of the lead-in) and after it
    # left (last key frame of the clip).
    before: bytes | None = None
    after: bytes | None = None
    # The cat: the key frame at the surest AI detection and its box.
    portrait: tuple[bytes, tuple[int, int, int, int]] | None = None
    portrait_score: float = 0.0
    # When the visit itself started and ended (ms), for the waste.
    visit_start: int | None = None
    visit_end: int | None = None
    # Kept in any case: the button was pressed.
    keep: bool = False
    # Cat on the scale: since when (device time in ms if known, monotonic),
    # first contact (ms), seconds in all and the longest without a break.
    on_scale: tuple[int | None, float] | None = None
    scale_start: int | None = None
    scale_total: float = 0.0
    scale_longest: float = 0.0

    def set_on_scale(self, present: bool, sent: int | None) -> None:
        """Note that a cat stepped on or off the scale."""
        now = _monotonic()
        if present:
            if self.on_scale is None or self.on_scale[0] is None:
                since = self.on_scale[1] if self.on_scale else now
                self.on_scale = (sent, since)
            if self.scale_start is None:
                self.scale_start = sent if sent is not None else _now_ms()
            return
        if self.on_scale is None:
            return
        began, since = self.on_scale
        self.on_scale = None
        # The device's times if it sent them: messages can arrive in a bunch.
        seconds = (
            (sent - began) / 1000
            if sent is not None and began is not None
            else now - since
        )
        self.scale_total += max(0.0, seconds)
        self.scale_longest = max(self.scale_longest, seconds)

    @property
    def is_visit(self) -> bool:
        """A cat was in there, not just in front of the camera."""
        return bool(self.keep or self.pet_ids or self.scale_longest >= MIN_ON_SCALE)


@dataclass
class _Finished:
    """The last finished clip, for data that comes after it ended."""

    clip: Clip
    at: float  # monotonic
    visit_start: int | None
    visit_end: int | None


class Recorder:
    """Records the visits of one device with a camera."""

    def __init__(self, hass: HomeAssistant, coordinator: PetlibroCoordinator) -> None:
        """Read the options."""
        self.hass = hass
        self.coordinator = coordinator
        options: dict[str, Any] = coordinator.config_entry.options.get(
            CONF_RECORDING, {}
        )
        self.enabled = bool(options.get(CONF_RECORD_VISITS))
        self.record_all = bool(options.get(CONF_RECORD_ALL))
        folder = options.get(CONF_RECORDING_FOLDER)
        self.root = Path(folder) if folder else default_root(hass)
        self.keep_days = int(options.get(CONF_RECORDING_KEEP_DAYS, DEFAULT_KEEP_DAYS))
        self.max_bytes = int(float(options.get(CONF_RECORDING_MAX_GB) or 0) * 1e9)
        self.store = ClipStore(self.root, device_folder(coordinator))
        self.last_clip: Clip | None = None
        self.recording: _Recording | None = None
        self._remove_frames: Callable[[], None] | None = None
        self._gops: deque[list[VideoFrame]] = deque()
        self._quiet_since: float | None = None
        self._manual_until: float | None = None
        self._cancel_tick: CALLBACK_TYPE | None = None
        self._unsubscribe: list[CALLBACK_TYPE] = []
        self._listeners: list[CALLBACK_TYPE] = []
        self._finishing: set[asyncio.Task[None]] = set()
        # One clip is finished at a time: a slow storage must not pile up
        # remux jobs.
        self._finish_lock = asyncio.Lock()
        self._meta_lock = asyncio.Lock()
        self._gop_bytes = 0
        self._low_space = False
        self._space_checked: float | None = None
        self._checking_space = False
        # The last finished clip and when it ended (monotonic), for late pets.
        self._last_finished: _Finished | None = None

    @property
    def armed(self) -> bool:
        """The camera session is open for the recorder."""
        return self._remove_frames is not None

    async def async_start(self) -> None:
        """Find the last clip, clean up, follow the device's presence."""
        try:
            clips = await self.hass.async_add_executor_job(self.store.clips)
        except OSError as err:
            _LOGGER.warning(
                "Cannot read recordings in %s: %s", self.store.directory, err
            )
            clips = []
        self.last_clip = clips[0] if clips else None
        self._unsubscribe.append(
            async_track_time_change(
                self.hass, self._async_cleanup_daily, hour=3, minute=21, second=0
            )
        )
        self.coordinator.config_entry.async_create_background_task(
            self.hass, self._async_recover_and_clean(), "petlibro_mqtt recordings"
        )
        self._unsubscribe.append(
            self.coordinator.async_add_message_listener(self._on_message)
        )
        if self.enabled:
            self._unsubscribe.append(
                self.coordinator.async_add_listener(self._async_presence_changed)
            )

    async def async_stop(self) -> None:
        """Finish a running clip and release the camera."""
        for unsubscribe in self._unsubscribe:
            unsubscribe()
        self._unsubscribe.clear()
        if self.recording is not None:
            self._end()
        self._disarm()
        if self._finishing:
            await asyncio.gather(*self._finishing, return_exceptions=True)
        for issue in (ISSUE_LOW_SPACE, ISSUE_WRITE_FAILED):
            ir.async_delete_issue(self.hass, DOMAIN, self._issue_id(issue))

    # Storage

    def _issue_id(self, issue: str) -> str:
        return f"{issue}_{self.coordinator.config_entry.entry_id}"

    @callback
    def _async_set_issue(self, issue: str, active: bool, **placeholders: str) -> None:
        if not active:
            ir.async_delete_issue(self.hass, DOMAIN, self._issue_id(issue))
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            self._issue_id(issue),
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=issue,
            translation_placeholders={
                "name": self.coordinator.config_entry.title,
                "folder": str(self.store.directory),
                **placeholders,
            },
        )

    def _free_bytes(self) -> int:
        """Free bytes where the clips go (executor). The folder may not exist
        yet: then its nearest existing parent."""
        path = self.store.directory
        while not path.exists() and path.parent != path:
            path = path.parent
        return shutil.disk_usage(path).free

    async def _async_check_space(self) -> None:
        """Note whether there is room for clips; a repair issue if not."""
        self._checking_space = True
        try:
            free = await self.hass.async_add_executor_job(self._free_bytes)
        except OSError as err:
            # Unknown (e.g. the NAS is away): do not block on it, writing
            # will tell.
            _LOGGER.debug("Cannot read free space of %s: %s", self.store.directory, err)
            return
        finally:
            self._checking_space = False
            self._space_checked = _monotonic()
        low = free < MIN_FREE_BYTES
        if low and not self._low_space:
            _LOGGER.warning(
                "%s: only %d MB free in %s, not recording",
                self.coordinator.display_name,
                free // 1_000_000,
                self.store.directory,
            )
        self._low_space = low
        self._async_set_issue(
            ISSUE_LOW_SPACE,
            low,
            free=str(free // 1_000_000),
            minimum=str(MIN_FREE_BYTES // 1_000_000),
        )

    @callback
    def _async_maybe_check_space(self) -> None:
        if not self.enabled or self._checking_space:
            return
        if (
            self._space_checked is not None
            and _monotonic() - self._space_checked < SPACE_CHECK_EVERY
        ):
            return
        self._checking_space = True
        self.coordinator.config_entry.async_create_background_task(
            self.hass, self._async_check_space(), "petlibro_mqtt free space"
        )

    @callback
    def async_add_listener(self, listener: CALLBACK_TYPE) -> CALLBACK_TYPE:
        """Call `listener` when recording starts or ends."""
        self._listeners.append(listener)

        @callback
        def remove() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return remove

    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()

    async def async_cleanup(self) -> None:
        """Delete clips past the retention period or over the size limit."""
        try:
            await self.hass.async_add_executor_job(
                self.store.cleanup,
                self.keep_days,
                self.max_bytes,
                dt_util.now().date(),
            )
        except OSError as err:
            _LOGGER.warning("Cannot clean up %s: %s", self.store.directory, err)
            return
        await self.async_refresh_last_clip()

    async def async_refresh_last_clip(self) -> None:
        """Read the newest clip again (after deleting clips)."""
        try:
            clips = await self.hass.async_add_executor_job(self.store.clips)
        except OSError:
            return
        newest = clips[0] if clips else None
        if (newest and newest.key) != (self.last_clip and self.last_clip.key):
            self.last_clip = newest
            self._notify()

    async def _async_recover_and_clean(self) -> None:
        """Turn clips cut off by a restart into videos, then clean up."""
        try:
            recovered = await self.hass.async_add_executor_job(
                _recover_parts,
                self.store,
                self.coordinator.display_name,
                dt_util.get_default_time_zone(),
            )
        except OSError as err:
            _LOGGER.warning(
                "Cannot read recordings in %s: %s", self.store.directory, err
            )
            recovered = 0
        if recovered:
            _LOGGER.info(
                "%s: saved %s recording(s) cut off by a restart",
                self.coordinator.display_name,
                recovered,
            )
        await self.async_cleanup()

    async def _async_cleanup_daily(self, _now: datetime) -> None:
        await self.async_cleanup()

    @callback
    def async_record_clip(self, seconds: float = MANUAL_CLIP) -> bool:
        """Record now for `seconds` (a running clip is extended).

        False if the camera cannot be reached (no address or UID yet).
        """
        if not self._arm():
            return False
        self._manual_until = _monotonic() + seconds
        if self.recording is None:
            self._begin("manual")
        if self.recording is not None:
            self.recording.keep = True
        return True

    # Presence

    def _presence(self) -> tuple[bool, bool]:
        attributes = self.coordinator.data.attributes
        inside = any(attributes.get(name) for name in INSIDE_FIELDS)
        return inside, bool(attributes.get(NEARBY_FIELD))

    @callback
    def _async_presence_changed(self) -> None:
        inside, nearby = self._presence()
        if inside or nearby:
            self._quiet_since = None
            if self._arm() and inside and self.recording is None:
                self._begin("visit")
        elif self._quiet_since is None:
            self._quiet_since = _monotonic()

    # Camera session and lead-in

    def _arm(self) -> bool:
        if self._remove_frames is not None:
            return True
        stream = self.coordinator.camera_stream
        if (
            stream is None
            or not self.coordinator.camera_host
            or self.coordinator.data.camera_uid is None
        ):
            return False
        self._gops.clear()
        if not any(self._presence()) and self._quiet_since is None:
            self._quiet_since = _monotonic()
        self._remove_frames = stream.add_listener(self._on_frame)
        self._cancel_tick = async_track_time_interval(self.hass, self._tick, TICK)
        return True

    def _disarm(self) -> None:
        if self._remove_frames is not None:
            self._remove_frames()
            self._remove_frames = None
        if self._cancel_tick is not None:
            self._cancel_tick()
            self._cancel_tick = None
        self._gops.clear()

    def _on_frame(self, frame: VideoFrame) -> None:
        recording = self.recording
        if recording is None:
            self._buffer(frame)
            return
        recording.writer.add(frame)
        if recording.writer.overflowed:
            _LOGGER.warning(
                "%s: the recording folder %s does not keep up, the clip ends early",
                self.coordinator.display_name,
                self.store.directory,
            )
            self._end()
            return
        self._take_thumbnail(recording, frame)
        if frame.keyframe:
            recording.after = frame.data

    def _drop_oldest_gop(self) -> None:
        self._gop_bytes -= sum(len(f.data) for f in self._gops.popleft())

    def _buffer(self, frame: VideoFrame) -> None:
        """Keep about LEAD_IN seconds, starting at a key frame, at most
        LEAD_IN_MAX_BYTES."""
        if frame.keyframe:
            self._gops.append([frame])
        elif self._gops:
            self._gops[-1].append(frame)
        else:
            return
        self._gop_bytes += len(frame.data)
        if len(self._gops) == 1 and self._gop_bytes > LEAD_IN_MAX_BYTES:
            # No key frame for a long time: nothing usable to keep.
            self._gops.clear()
            self._gop_bytes = 0
            return
        while len(self._gops) > 1 and self._gop_bytes > LEAD_IN_MAX_BYTES:
            self._drop_oldest_gop()
        newest = frame.timestamp_ms
        if newest is None:
            while len(self._gops) > int(LEAD_IN) + 1:
                self._drop_oldest_gop()
            return
        while len(self._gops) > 1:
            second = self._gops[1][0].timestamp_ms
            if second is None or newest - second < LEAD_IN * 1000:
                break
            self._drop_oldest_gop()

    def _buffered_seconds(self) -> float:
        if not self._gops:
            return 0.0
        first = self._gops[0][0].timestamp_ms
        last = self._gops[-1][-1].timestamp_ms
        if first is None or last is None:
            return 0.0
        return max(0.0, (last - first) / 1000)

    @staticmethod
    def _take_thumbnail(recording: _Recording, frame: VideoFrame) -> None:
        """The key frame THUMBNAIL_AFTER seconds after the start (or before)."""
        if not frame.keyframe or recording.thumbnail_final:
            return
        recording.thumbnail = frame.data
        if frame.timestamp_ms is None:
            recording.thumbnail_final = True
        elif recording.thumbnail_at is None:
            recording.thumbnail_at = frame.timestamp_ms + int(THUMBNAIL_AFTER * 1000)
        elif frame.timestamp_ms >= recording.thumbnail_at:
            recording.thumbnail_final = True

    # Clips

    def _begin(self, trigger: str) -> None:
        if self._low_space:
            _LOGGER.debug("%s: no room for a clip", self.coordinator.display_name)
            return
        lead_in = self._buffered_seconds()
        start = dt_util.now() - timedelta(seconds=lead_in)
        newest = self._gops[-1][-1].timestamp_ms if self._gops else None
        recording = _Recording(
            trigger=trigger,
            start=start,
            started=_monotonic(),
            writer=ClipWriter(self.hass, self.store, start),
            lead_in=lead_in,
            thumbnail_at=(
                newest + int(THUMBNAIL_AFTER * 1000) if newest is not None else None
            ),
            visit_start=_now_ms() if trigger == "visit" else None,
        )
        if self.coordinator.data.attributes.get(SCALE_FIELD) is True:
            recording.set_on_scale(True, None)
        self.recording = recording
        if lead_in >= BEFORE_MIN_LEAD_IN:
            recording.before = self._gops[0][0].data
        for gop in self._gops:
            for frame in gop:
                recording.writer.add(frame)
                self._take_thumbnail(recording, frame)
                if frame.keyframe:
                    recording.after = frame.data
        self._gops.clear()
        self._gop_bytes = 0
        _LOGGER.debug(
            "%s: recording (%s, %.1f s lead-in)",
            self.coordinator.display_name,
            trigger,
            lead_in,
        )
        self._notify()

    def _should_end(self, now: float) -> bool:
        recording = self.recording
        assert recording is not None
        if now - recording.started >= MAX_CLIP:
            return True
        if self._manual_until is not None and now < self._manual_until:
            return False
        if self.enabled:
            return self._quiet_for(now) >= TAIL
        return True

    def _quiet_for(self, now: float) -> float:
        """Seconds since neither a cat was inside nor anything near."""
        if any(self._presence()):
            self._quiet_since = None
            return 0.0
        if self._quiet_since is None:
            self._quiet_since = now
        return now - self._quiet_since

    @callback
    def _tick(self, _now: datetime) -> None:
        self._async_maybe_check_space()
        now = _monotonic()
        if self.recording is not None:
            if not self._should_end(now):
                return
            self._end()
        if self.enabled and self._quiet_for(now) < ARM_TIMEOUT:
            return
        self._disarm()

    def _end(self) -> None:
        recording = self.recording
        assert recording is not None
        recording.set_on_scale(False, None)
        if recording.visit_start is not None:
            # The visit ended when the drum went quiet, TAIL seconds ago.
            quiet = self._quiet_for(_monotonic())
            recording.visit_end = _now_ms() - int(quiet * 1000)
        self.recording = None
        self._manual_until = None
        # Not bound to the config entry: an unload would cancel it before
        # async_stop can wait for it.
        task = self.hass.async_create_background_task(
            self._async_finish(recording), "petlibro_mqtt finish recording"
        )
        self._finishing.add(task)
        task.add_done_callback(self._finishing.discard)
        self._notify()

    async def _async_finish(self, recording: _Recording) -> None:
        async with self._finish_lock:
            await self._async_finish_clip(recording)

    async def _async_finish_clip(self, recording: _Recording) -> None:
        writer = recording.writer
        try:
            await writer.async_close()
        except OSError as err:
            _LOGGER.warning(
                "%s: cannot write the recording to %s: %s",
                self.coordinator.display_name,
                self.store.directory,
                err,
            )
            self._async_set_issue(ISSUE_WRITE_FAILED, True, error=str(err))
            return
        self._async_set_issue(ISSUE_WRITE_FAILED, False)
        assert writer.day is not None and writer.stem is not None
        if not (self.record_all or recording.is_visit):
            _LOGGER.debug(
                "%s: no visit (%.1f s on the scale), video dropped",
                self.coordinator.display_name,
                recording.scale_longest,
            )
            await self.hass.async_add_executor_job(
                self.store.drop_part, writer.day, writer.stem
            )
            return
        end = dt_util.now()
        start = recording.start
        if not recording.lead_in and writer.first_frame_at is not None:
            # No lead-in: the camera session started with the clip.
            start = writer.first_frame_at
        pets = {pet.id: pet.name for pet in self.coordinator.data.pets or ()}
        meta: dict[str, Any] = {
            "version": 1,
            "device": self.coordinator.display_name,
            "trigger": recording.trigger,
            "start": start.isoformat(timespec="seconds"),
            "end": end.isoformat(timespec="seconds"),
            "lead_in": round(recording.lead_in, 1),
            "detections": sorted(recording.detections),
            "pets": [
                {"id": pet_id, "name": pets.get(pet_id, str(pet_id))}
                for pet_id in sorted(recording.pet_ids)
            ],
            "camera_pets": [
                {"id": pet_id, "name": pets.get(pet_id, str(pet_id))}
                for pet_id in sorted(recording.camera_pet_ids)
            ],
            "weight": _grams(recording),
            "waste": self._waste(recording.visit_start, recording.visit_end),
            "scale_seconds": round(recording.scale_total, 1),
            **_visit_times(recording),
        }
        try:
            clip = await self.hass.async_add_executor_job(
                _finish_files,
                self.store,
                writer.day,
                writer.stem,
                writer.frames,
                {
                    "jpg": recording.thumbnail,
                    "before.jpg": recording.before,
                    "after.jpg": recording.after,
                    "pet.jpg": recording.portrait,
                },
                meta,
            )
        except (OSError, ValueError) as err:
            _LOGGER.warning(
                "%s: recording dropped: %s", self.coordinator.display_name, err
            )
            return
        if clip is None:
            return
        self.last_clip = clip
        self._last_finished = _Finished(
            clip, _monotonic(), recording.visit_start, recording.visit_end
        )
        _LOGGER.debug(
            "%s: recorded %s (%.0f s)",
            self.coordinator.display_name,
            clip.key,
            clip.meta.get("duration", 0),
        )
        self._notify()
        if self.max_bytes:
            await self.async_cleanup()

    def _waste(self, start: int | None, end: int | None) -> float | None:
        if start is None or end is None:
            return None
        return self.coordinator.data.waste_between(start, end)

    async def async_delete_without_visit(
        self, keys: list[tuple[str, str]]
    ) -> tuple[int, int]:
        """Delete those of the clips (day, stem) that show no visit.

        Checked again here: a clip given to a pet since the list was made
        stays. Returns the number of clips deleted and their bytes.
        """
        async with self._meta_lock:
            result = await self.hass.async_add_executor_job(
                _delete_without_visit, self.store, keys
            )
        await self.async_refresh_last_clip()
        return result

    def _patch_last(self, changes: dict[str, Any]) -> None:
        """Add data to the last finished clip (it came after the clip)."""
        assert self._last_finished is not None
        clip = self._last_finished.clip
        self.coordinator.config_entry.async_create_background_task(
            self.hass, self._async_patch(clip, changes), "petlibro_mqtt recording"
        )

    async def _async_patch(self, clip: Clip, changes: dict[str, Any]) -> None:
        try:
            # One at a time: two patches (pet, then waste) read and write the
            # same file; in parallel one change would be lost.
            async with self._meta_lock:
                updated = await self.hass.async_add_executor_job(
                    _patch_meta, self.store, clip, changes
                )
        except (OSError, ValueError) as err:
            _LOGGER.debug("Cannot update %s: %s", clip.key, err)
            return
        self._clip_updated(updated)

    def _clip_updated(self, clip: Clip) -> None:
        """Use the clip's new data where it is kept."""
        if self.last_clip is not None and self.last_clip.key == clip.key:
            self.last_clip = clip
        if self._last_finished and self._last_finished.clip.key == clip.key:
            self._last_finished.clip = clip
        self._notify()

    async def async_assign(self, day: str, stem: str, pet_id: int | None) -> bool:
        """Note which pet a clip shows (None: none), as the user says.

        The visit then counts for that pet and no longer for another one.
        False if there is no such clip.
        """
        pets = (
            [] if pet_id is None else [{"id": pet_id, "name": self._pet_name(pet_id)}]
        )
        async with self._meta_lock:
            clip = await self.hass.async_add_executor_job(
                _assign_meta, self.store, day, stem, pets
            )
        if clip is None or (start := clip.start) is None:
            return False
        first, last, visit = _visit_of(clip, start)
        self.coordinator.async_assign_visit(pet_id, first, last, visit)
        self._clip_updated(clip)
        return True

    @staticmethod
    def _take_portrait(recording: _Recording, result: dict[str, Any]) -> None:
        """Keep the latest key frame when the AI is surest it sees a cat.

        The detection arrives a moment after its picture; the key frame of
        that moment is at most a second older.
        """
        box = result.get("coordinate")
        score = _number(result.get("detScore")) or 0.0
        if (
            result.get("type") != "cat"
            or recording.after is None
            or score <= recording.portrait_score
            or not isinstance(box, list)
            or len(box) != 4
            or not all(isinstance(v, int) for v in box)
            or box[2] <= box[0]
            or box[3] <= box[1]
        ):
            return
        recording.portrait = (recording.after, (box[0], box[1], box[2], box[3]))
        recording.portrait_score = score

    def _recent(self) -> _Finished | None:
        """The last finished clip, if it ended less than LATE_PET ago."""
        last = self._last_finished
        if last is None or _monotonic() - last.at >= LATE_PET:
            return None
        return last

    def _pet_name(self, pet_id: int) -> str:
        for pet in self.coordinator.data.pets or ():
            if pet.id == pet_id:
                return pet.name
        return str(pet_id)

    # Detections and weight while recording

    @callback
    def _on_message(self, message: Message) -> None:
        recording = self.recording
        payload = message.payload
        if (
            recording is not None
            and message.cmd == "ATTR_PUSH_EVENT"
            and SCALE_FIELD in payload
        ):
            # The value the state kept: an older one may come late.
            sent = payload.get("ts")
            recording.set_on_scale(
                self.coordinator.data.attributes.get(SCALE_FIELD) is True,
                sent if _pet_id(sent) else None,
            )
        if message.cmd == "PET_POTTY_EVENT":
            # The device's own verdict on a visit: which cat it was.
            pet_id = payload.get("petId")
            if not _pet_id(pet_id):
                return
            start_ms = payload.get("startTime")
            if recording is not None and _visit_in_recording(start_ms, recording):
                recording.pet_ids.add(pet_id)
            elif (last := self._recent()) is not None and _visit_in_clip(
                start_ms, last.clip
            ):
                pet = {"id": pet_id, "name": self._pet_name(pet_id)}
                meta = last.clip.meta
                known = meta.get("device_pets" if meta.get("assigned") else "pets")
                pets = [p for p in known or () if p.get("id") != pet_id]
                self._patch_last({"pets": [*pets, pet]})
            return
        if recording is None:
            # The tare after the visit comes with a later weight series.
            if (
                message.cmd == "DEVICE_WEIGHT_EVENT"
                and (last := self._recent()) is not None
                and last.clip.meta.get("waste") is None
                and (waste := self._waste(last.visit_start, last.visit_end)) is not None
            ):
                self._patch_last({"waste": waste})
            return
        if message.cmd == "AI_DETECTION_EVENTS":
            for result in payload.get("results") or ():
                if not isinstance(result, dict):
                    continue
                if isinstance(kind := result.get("type"), str) and kind:
                    recording.detections.add(kind)
                if _pet_id(pet_id := result.get("petId")):
                    recording.camera_pet_ids.add(pet_id)
                weight = _number(result.get("obsWeight"))
                if weight and weight > (recording.weight_ai or 0):
                    recording.weight_ai = weight
                self._take_portrait(recording, result)
        elif message.cmd == "DEVICE_WEIGHT_EVENT":
            since = int(recording.start.timestamp() * 1000)
            recording.weight_scale.extend(
                grams for stamp, grams in scale_samples(payload) if stamp >= since
            )


def _visit_in_recording(start_ms: Any, recording: _Recording) -> bool:
    """True if a visit that started at `start_ms` belongs to the running clip.

    The verdict on an earlier visit can come while the next one is recorded
    (the cat came back quickly, or late messages after a reconnect).
    """
    if not isinstance(start_ms, int) or isinstance(start_ms, bool):
        return False
    started = datetime.fromtimestamp(start_ms / 1000, tz=recording.start.tzinfo)
    return started >= recording.start - timedelta(seconds=5)


def _visit_in_clip(start_ms: Any, clip: Clip) -> bool:
    """True if a visit that started at `start_ms` is in the clip."""
    begin = clip.start
    end = clip.meta.get("end")
    if not isinstance(start_ms, int) or begin is None or not isinstance(end, str):
        return False
    try:
        until = datetime.fromisoformat(end)
    except ValueError:
        return False
    started = datetime.fromtimestamp(start_ms / 1000, tz=begin.tzinfo)
    return begin - timedelta(seconds=5) <= started <= until


def _patch_meta(store: ClipStore, clip: Clip, changes: dict[str, Any]) -> Clip:
    """Update fields in a clip's JSON file."""
    path = store.path(clip.day, clip.stem, "json")
    assert path is not None
    meta = json.loads(path.read_text(encoding="utf-8"))
    if meta.get("assigned") and "pets" in changes:
        # The user already said who it was; keep the device's verdict apart.
        changes = {**changes, "device_pets": changes["pets"]}
        del changes["pets"]
    meta.update(changes)
    write_meta(path, meta)
    return Clip(clip.day, clip.stem, meta, clip.size)


def _assign_meta(
    store: ClipStore, day: str, stem: str, pets: list[dict[str, Any]]
) -> Clip | None:
    """Put the user's answer into a clip's JSON file (executor)."""
    video, info = (store.path(day, stem, ext) for ext in ("mp4", "json"))
    if video is None or info is None or not video.is_file():
        return None
    try:
        meta = json.loads(info.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return None
    if not isinstance(meta, dict):
        return None
    clip = Clip(day, stem, meta, video.stat().st_size)
    if clip.start is None:
        return None
    meta.setdefault("device_pets", meta.get("pets") or [])
    meta.update({"pets": pets, "assigned": True})
    write_meta(info, meta)
    return clip


def _delete_without_visit(
    store: ClipStore, keys: list[tuple[str, str]]
) -> tuple[int, int]:
    """Delete clips, each only if its data still shows no visit (executor)."""
    deleted = freed = 0
    for day, stem in keys:
        info = store.path(day, stem, "json")
        if info is None:
            continue
        try:
            meta = json.loads(info.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            continue
        if not isinstance(meta, dict) or not without_visit(meta, MIN_ON_SCALE):
            continue
        size = store.clip_size(day, stem)
        if store.delete(day, stem):
            deleted += 1
            freed += size
    return deleted, freed


def _visit_times(recording: _Recording) -> dict[str, int]:
    """When the visit in a clip started (ms) and how long it was (s): on the
    scale, else as the camera saw it."""
    if recording.scale_start is not None:
        return {
            "visit_start": recording.scale_start,
            "visit_duration": round(recording.scale_total),
        }
    start, end = recording.visit_start, recording.visit_end
    if start is None or end is None:
        return {}
    return {"visit_start": start, "visit_duration": max(0, round((end - start) / 1000))}


def _visit_of(clip: Clip, start: datetime) -> tuple[int, int, VisitRecord | None]:
    """First and last time (ms) a visit in the clip can have started, and the
    visit itself; None for a clip from the button with nothing on the scale."""
    meta = clip.meta
    length = _number(meta.get("duration")) or 0.0
    lead_in = _number(meta.get("lead_in")) or 0.0
    began = int(start.timestamp() * 1000)
    last = began + int(length * 1000)
    visit_start = meta.get("visit_start")
    duration = meta.get("visit_duration")
    if _pet_id(visit_start):
        first = min(began, visit_start) - 5000
    else:
        # An older clip. Without a lead-in the video starts some seconds
        # after the visit; the one before ended more than TAIL seconds ago.
        visit_start = began + int(lead_in * 1000)
        duration = None
        first = began - int(TAIL * 1000) + 500
    if not isinstance(duration, int):
        duration = max(1, round(length - lead_in - TAIL))
    if meta.get("trigger") == "manual" and not meta.get("scale_seconds"):
        return first, last, None
    weight = _number(meta.get("weight"))
    return (
        first,
        last,
        VisitRecord(
            visit_start,
            duration,
            weight if weight and weight >= MIN_PET_G else None,
            [d for d in meta.get("detections") or () if d != "cat"],
            _number(meta.get("waste")),
        ),
    )


def _now_ms() -> int:
    return int(dt_util.utcnow().timestamp() * 1000)


def _pet_id(value: Any) -> bool:
    """A pet ID of the cloud (positive integer)."""
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _grams(recording: _Recording) -> int | None:
    """Weight in grams of what was inside, if it was more than noise.

    Values of a whole cat come first; lower ones (a cat climbing in) still
    show that something was there.
    """
    weight = recording.weight_ai
    if whole := [grams for grams in recording.weight_scale if grams >= MIN_PET_G]:
        return round(median(whole))
    if recording.weight_scale and (weight is None or weight < MIN_PET_G):
        return round(median(recording.weight_scale))
    return round(weight) if weight and weight >= 50 else None


def device_folder(coordinator: PetlibroCoordinator) -> str:
    """The device's folder: model name and the end of the serial number.

    If another entry of the same model has the same end of the serial
    number, both use the whole serial number, so their clips never mix. It
    depends only on the configured entries, not on the order they load.
    """
    name = slugify(coordinator.model.default_name)
    short = coordinator.serial[-4:].lower()
    for entry in coordinator.hass.config_entries.async_entries(DOMAIN):
        serial = entry.data.get(CONF_SERIAL)
        if (
            entry.entry_id != coordinator.config_entry.entry_id
            and entry.data.get(CONF_MODEL) == coordinator.model.model
            and isinstance(serial, str)
            and serial.lower() != coordinator.serial.lower()
            and serial[-4:].lower() == short
        ):
            return f"{name}-{coordinator.serial.lower()}"
    return f"{name}-{short}"


def _recover_parts(store: ClipStore, device: str, tz: tzinfo) -> int:
    """Remux leftover MPEG-TS files of clips that never finished."""
    store.changed()
    recovered = 0
    for day, stem in store.parts():
        try:
            start = datetime.strptime(f"{day} {stem[:6]}", "%Y-%m-%d %H%M%S")
        except ValueError:
            continue
        part = store.part_path(day, stem)
        video = store.path(day, stem, "mp4")
        picture = store.path(day, stem, "jpg")
        info = store.path(day, stem, "json")
        assert video and picture and info
        try:
            duration = remux_to_mp4(part, video)
        except (OSError, ValueError) as err:
            _LOGGER.debug("Cannot save %s: %s", part, err)
            video.unlink(missing_ok=True)
            part.unlink(missing_ok=True)
            continue
        part.unlink(missing_ok=True)
        if duration < MIN_CLIP:
            video.unlink(missing_ok=True)
            continue
        with contextlib.suppress(OSError, ValueError):
            picture.write_bytes(first_frame_jpeg(video))
        start = start.replace(tzinfo=tz)
        write_meta(
            info,
            {
                "version": 1,
                "device": device,
                "trigger": "interrupted",
                "start": start.isoformat(timespec="seconds"),
                "end": (start + timedelta(seconds=duration)).isoformat(
                    timespec="seconds"
                ),
                "duration": round(duration, 1),
                "detections": [],
                "pets": [],
            },
        )
        recovered += 1
    return recovered


def _finish_files(
    store: ClipStore,
    day: str,
    stem: str,
    frames: int,
    pictures: dict[str, bytes | tuple[bytes, tuple[int, int, int, int]] | None],
    meta: dict[str, Any],
) -> Clip | None:
    """Turn the MPEG-TS into MP4, write the pictures and JSON.

    `pictures`: key frames by extension (thumbnail, before, after). None if
    the clip is too short.
    """
    store.changed()
    part = store.part_path(day, stem)
    video = store.path(day, stem, "mp4")
    info = store.path(day, stem, "json")
    assert video and info
    try:
        duration = remux_to_mp4(part, video) if frames else 0.0
        if duration < MIN_CLIP:
            video.unlink(missing_ok=True)
            return None
    finally:
        part.unlink(missing_ok=True)
    for ext, keyframe in pictures.items():
        if keyframe is None or (picture := store.path(day, stem, ext)) is None:
            continue
        with contextlib.suppress(ValueError):
            if isinstance(keyframe, tuple):
                picture.write_bytes(keyframe_crop_jpeg(*keyframe))
            else:
                picture.write_bytes(keyframe_to_jpeg(keyframe))
    meta["duration"] = round(duration, 1)
    write_meta(info, meta)
    return Clip(day, stem, meta, video.stat().st_size)
