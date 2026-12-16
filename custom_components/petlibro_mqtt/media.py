"""Pictures and video files from the camera's H.264 stream.

PyAV and Pillow come with Home Assistant (stream integration); they are
imported only when needed. Nothing here is re-encoded except the JPEG.
"""

from __future__ import annotations

import io
import os
from pathlib import Path

# A remux in progress; not a clip name (see recordings.STEM_RE).
PARTIAL_SUFFIX = ".partial.mp4"  # same as recordings.PARTIAL_SUFFIX


def keyframe_to_jpeg(data: bytes) -> bytes:
    """Decode an H.264 key frame (Annex-B) to JPEG."""
    import av  # noqa: PLC0415

    with av.open(io.BytesIO(data), format="h264") as container:
        for frame in container.decode(video=0):
            buffer = io.BytesIO()
            frame.to_image().save(buffer, format="JPEG", quality=85)
            return buffer.getvalue()
    raise ValueError("The key frame holds no picture")


def keyframe_crop_jpeg(
    data: bytes, box: tuple[int, int, int, int], size: int = 320
) -> bytes:
    """A square JPEG of `box` (x1, y1, x2, y2 in frame pixels) with a margin.

    For the pet portrait: the box comes from the device's AI detection.
    """
    import av  # noqa: PLC0415

    with av.open(io.BytesIO(data), format="h264") as container:
        for frame in container.decode(video=0):
            image = frame.to_image()
            break
        else:
            raise ValueError("The key frame holds no picture")
    x1, y1, x2, y2 = box
    side = max(x2 - x1, y2 - y1) * 1.3
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    side = min(side, image.width, image.height)
    left = min(max(cx - side / 2, 0), image.width - side)
    top = min(max(cy - side / 2, 0), image.height - side)
    crop = image.crop((int(left), int(top), int(left + side), int(top + side)))
    crop = crop.resize((size, size))
    buffer = io.BytesIO()
    crop.save(buffer, format="JPEG", quality=85)
    return buffer.getvalue()


def first_frame_jpeg(video: Path) -> bytes:
    """The first picture of a video file as JPEG."""
    import av  # noqa: PLC0415

    with av.open(str(video)) as container:
        for frame in container.decode(video=0):
            buffer = io.BytesIO()
            frame.to_image().save(buffer, format="JPEG", quality=85)
            return buffer.getvalue()
    raise ValueError("The video holds no picture")


def remux_to_mp4(source: Path, target: Path) -> float:
    """Copy the video of an MPEG-TS file into an MP4 that browsers play.

    The moov atom goes first (faststart), so playback starts before the
    whole file is loaded. Returns the duration in seconds. The MP4 is
    written under another name and renamed when complete: a crash or a full
    disk midway never leaves a broken MP4 that looks like a clip.
    """
    import av  # noqa: PLC0415

    partial = target.with_name(f"{target.stem}{PARTIAL_SUFFIX}")
    first: float | None = None
    last = 0.0
    try:
        with (
            av.open(str(source)) as src,
            av.open(
                str(partial), "w", format="mp4", options={"movflags": "+faststart"}
            ) as dst,
        ):
            video = src.streams.video[0]
            out = dst.add_stream_from_template(video)
            for packet in src.demux(video):
                if packet.dts is None:
                    continue  # the demuxer's flush packet
                if packet.pts is not None and packet.time_base is not None:
                    seconds = float(packet.pts * packet.time_base)
                    first = seconds if first is None else min(first, seconds)
                    last = max(last, seconds)
                packet.stream = out
                dst.mux(packet)
        if first is None:
            raise ValueError("The recording holds no video")
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    os.replace(partial, target)
    return last - first
