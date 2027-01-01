"""Recorded visits on disk.

    <root>/<device folder>/<YYYY-MM-DD>/<HHMMSS>.mp4   the video
                                       /<HHMMSS>.jpg   its thumbnail
                                       /<HHMMSS>.after.jpg   the drum after
                                       /<HHMMSS>.before.jpg  and before
                                       /<HHMMSS>.pet.jpg     the cat
                                       /<HHMMSS>.json  start, duration, ...

Day and time are local time. Everything here does file I/O: call it in the
executor.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
import json
import logging
import os
from pathlib import Path
import re
import time
from typing import TYPE_CHECKING, Any

from .const import DEFAULT_RECORDING_SUBFOLDER

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
STEM_RE = re.compile(r"^\d{6}(-\d{1,3})?$")
# Files served to the frontend; the JSON file is read by the integration.
MIME_TYPES = {
    "mp4": "video/mp4",
    "jpg": "image/jpeg",
    "after.jpg": "image/jpeg",
    "before.jpg": "image/jpeg",
    "pet.jpg": "image/jpeg",
}
EXTENSIONS = (*MIME_TYPES, "json")
PART_SUFFIX = ".part.ts"
# How long a counted folder size is reused (see ClipStore.usage).
USAGE_MAX_AGE = 300.0
# Files on their way: a JSON being written, an MP4 being remuxed.
TMP_SUFFIX = ".tmp"
PARTIAL_SUFFIX = ".partial.mp4"
# A leftover of a recording that was cut off (crash, power loss).
STALE_PART_AGE = 3600  # seconds


def default_root(hass: HomeAssistant) -> Path:
    """Default folder: "petlibro" in Home Assistant's first media folder."""
    dirs = hass.config.media_dirs
    base = dirs.get("local") or next(iter(dirs.values()), None)
    return Path(base or hass.config.path("media")) / DEFAULT_RECORDING_SUBFOLDER


@dataclass(frozen=True, slots=True)
class Clip:
    """One recorded visit."""

    day: str
    stem: str
    meta: dict[str, Any]
    size: int

    @property
    def key(self) -> str:
        """`day/stem`, unique within a device folder."""
        return f"{self.day}/{self.stem}"

    @property
    def start(self) -> datetime | None:
        """When the video starts (from the JSON file)."""
        value = self.meta.get("start")
        if isinstance(value, str):
            try:
                return datetime.fromisoformat(value)
            except ValueError:
                return None
        return None


def without_visit(meta: dict[str, Any], min_on_scale: float) -> bool:
    """True if nothing in a clip's data points to a visit.

    Only for clips the recorder started itself: one from the button, one cut
    off by a restart and one without readable data never count. Clips before
    0.1.0b6 have no `scale_seconds`; there the weight tells.
    """
    on_scale = meta.get("scale_seconds")
    return (
        meta.get("trigger") == "visit"
        and not meta.get("pets")
        and meta.get("weight") is None
        and not (isinstance(on_scale, int | float) and on_scale >= min_on_scale)
        and all(kind == "cat" for kind in meta.get("detections") or ())
    )


class ClipStore:
    """The recordings of one device."""

    def __init__(self, root: Path, folder: str) -> None:
        """`folder` is the device's folder below `root`."""
        self.root = root
        self.directory = root / folder
        # (time.monotonic(), bytes): usage() stats every file, slow on a NAS.
        self._usage: tuple[float, int] | None = None

    def changed(self) -> None:
        """Files were added or removed: the next usage() counts again."""
        self._usage = None

    def path(self, day: str, stem: str, ext: str) -> Path | None:
        """Path of a clip's file; None for anything that is not one."""
        if not DAY_RE.match(day) or not STEM_RE.match(stem) or ext not in EXTENSIONS:
            return None
        return self.directory / day / f"{stem}.{ext}"

    def new_clip(self, start: datetime) -> tuple[str, str]:
        """Day and stem for a clip starting at `start` (local time)."""
        day = start.strftime("%Y-%m-%d")
        folder = self.directory / day
        folder.mkdir(parents=True, exist_ok=True)
        stem = start.strftime("%H%M%S")
        candidate, number = stem, 1
        while (folder / f"{candidate}.mp4").exists() or (
            folder / f"{candidate}{PART_SUFFIX}"
        ).exists():
            number += 1
            candidate = f"{stem}-{number}"
        return day, candidate

    def part_path(self, day: str, stem: str) -> Path:
        """The MPEG-TS file a clip is written to while it records."""
        return self.directory / day / f"{stem}{PART_SUFFIX}"

    def drop_part(self, day: str, stem: str) -> None:
        """Remove the MPEG-TS file of a clip that is not kept."""
        self.changed()
        self.part_path(day, stem).unlink(missing_ok=True)
        self._remove_if_empty(self.directory / day)

    def parts(self) -> list[tuple[str, str]]:
        """Day and stem of every clip still being written (or cut off)."""
        result: list[tuple[str, str]] = []
        if not self.directory.is_dir():
            return result
        for day_dir in self.directory.iterdir():
            if day_dir.is_dir() and DAY_RE.match(day_dir.name):
                for part in day_dir.glob(f"*{PART_SUFFIX}"):
                    stem = part.name[: -len(PART_SUFFIX)]
                    if STEM_RE.match(stem):
                        result.append((day_dir.name, stem))
        return result

    def days(self) -> dict[str, int]:
        """Number of complete clips per day (without reading their files)."""
        result: dict[str, int] = {}
        if not self.directory.is_dir():
            return result
        for day_dir in self.directory.iterdir():
            if not day_dir.is_dir() or not DAY_RE.match(day_dir.name):
                continue
            count = sum(1 for v in day_dir.glob("*.mp4") if STEM_RE.match(v.stem))
            if count:
                result[day_dir.name] = count
        return result

    def clips(self, day: str | None = None) -> list[Clip]:
        """All complete clips (or those of one day), newest first."""
        result: list[Clip] = []
        if not self.directory.is_dir():
            return result
        if day is not None and not DAY_RE.match(day):
            return result
        folders = [self.directory / day] if day else self.directory.iterdir()
        for day_dir in folders:
            if not day_dir.is_dir() or not DAY_RE.match(day_dir.name):
                continue
            for video in day_dir.glob("*.mp4"):
                if not STEM_RE.match(video.stem):
                    continue
                meta: dict[str, Any] = {}
                meta_path = video.with_suffix(".json")
                try:
                    loaded = json.loads(meta_path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        meta = loaded
                except (OSError, ValueError):
                    pass
                try:
                    size = video.stat().st_size
                except OSError:
                    continue
                result.append(Clip(day_dir.name, video.stem, meta, size))
        result.sort(key=lambda clip: clip.key, reverse=True)
        return result

    def readable(self, day: str, stem: str, ext: str) -> Path | None:
        """The clip file to serve, if it is a regular file inside this
        device's folder (not a symlink out of it). Executor."""
        path = self.path(day, stem, ext)
        if path is None or path.is_symlink() or not path.is_file():
            return None
        if not path.resolve().is_relative_to(self.directory.resolve()):
            return None
        return path

    def delete(self, day: str, stem: str) -> bool:
        """Remove a clip's files. False if there was no such clip."""
        self.changed()
        found = False
        for ext in EXTENSIONS:
            if (path := self.path(day, stem, ext)) and path.exists():
                path.unlink()
                found = True
        self._remove_if_empty(self.directory / day)
        return found

    def clip_size(self, day: str, stem: str) -> int:
        """Bytes of all files of a clip."""
        total = 0
        for ext in EXTENSIONS:
            if (path := self.path(day, stem, ext)) and path.exists():
                total += path.stat().st_size
        return total

    def usage(self, max_age: float = USAGE_MAX_AGE) -> int:
        """Bytes used by this device's clips, counted at most `max_age`
        seconds ago (changed() starts over)."""
        if self._usage is not None and time.monotonic() - self._usage[0] < max_age:
            return self._usage[1]
        total = self._count_usage()
        self._usage = (time.monotonic(), total)
        return total

    def _count_usage(self) -> int:
        total = 0
        if self.directory.is_dir():
            for path in self.directory.rglob("*"):
                if path.is_file():
                    total += path.stat().st_size
        return total

    def cleanup(self, keep_days: int, max_bytes: int, today: date) -> int:
        """Delete clips older than `keep_days` days, then the oldest ones
        until at most `max_bytes` are used (0: no limit). Returns the number
        of clips deleted."""
        deleted = 0
        self.changed()
        if not self.directory.is_dir():
            return deleted
        oldest_kept = (today - timedelta(days=keep_days - 1)).isoformat()
        now = time.time()
        for day_dir in list(self.directory.iterdir()):
            if not day_dir.is_dir() or not DAY_RE.match(day_dir.name):
                continue
            old_day = day_dir.name < oldest_kept
            for path in list(day_dir.iterdir()):
                kind = _own_file(path.name)
                if kind is None or not path.is_file() or path.is_symlink():
                    continue  # not ours: never deleted
                if old_day:
                    if kind == "clip" and path.suffix == ".mp4":
                        deleted += 1
                elif kind != "temporary" or (
                    now - path.stat().st_mtime <= STALE_PART_AGE
                ):
                    continue
                path.unlink(missing_ok=True)
            self._remove_if_empty(day_dir)
        if max_bytes > 0:
            clips = self.clips()
            total = self.usage(max_age=0)
            for clip in reversed(clips):
                if total <= max_bytes:
                    break
                sizes = self.clip_size(clip.day, clip.stem)
                if self.delete(clip.day, clip.stem):
                    deleted += 1
                    total -= sizes
        if deleted:
            _LOGGER.debug("Deleted %s old recordings in %s", deleted, self.directory)
        return deleted

    @staticmethod
    def _remove_if_empty(folder: Path) -> None:
        try:
            if folder.is_dir() and not any(folder.iterdir()):
                folder.rmdir()
        except OSError:
            pass


def _own_file(name: str) -> str | None:
    """ "clip" or "temporary" for a file the integration writes, else None."""
    for suffix in (PART_SUFFIX, PARTIAL_SUFFIX):
        if name.endswith(suffix) and STEM_RE.match(name[: -len(suffix)]):
            return "temporary"
    if name.endswith(TMP_SUFFIX):
        return "temporary" if _own_file(name[: -len(TMP_SUFFIX)]) else None
    stem, _, ext = name.partition(".")
    return "clip" if STEM_RE.match(stem) and ext in EXTENSIONS else None


def split_name(name: str) -> tuple[str, str] | None:
    """Stem and extension of a file name ("214229.after.jpg")."""
    for ext in sorted(MIME_TYPES, key=len, reverse=True):
        if name.endswith(f".{ext}"):
            return name[: -len(ext) - 1], ext
    return None


def write_meta(path: Path, meta: dict[str, Any]) -> None:
    """Write a clip's JSON file, atomically: a reader sees the old or the new
    file, never half of one."""
    temporary = path.with_name(f"{path.name}{TMP_SUFFIX}")
    try:
        temporary.write_text(
            json.dumps(meta, indent=1, ensure_ascii=False), encoding="utf-8"
        )
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
