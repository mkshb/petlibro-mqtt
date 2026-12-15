"""Pictures and video files from the camera's H.264 stream.

PyAV and Pillow come with Home Assistant (stream integration); they are
imported only when needed. Nothing here is re-encoded except the JPEG.
"""

from __future__ import annotations

import io
from pathlib import Path


def keyframe_to_jpeg(data: bytes) -> bytes:
    """Decode an H.264 key frame (Annex-B) to JPEG."""
    import av  # noqa: PLC0415

    with av.open(io.BytesIO(data), format="h264") as container:
        for frame in container.decode(video=0):
            buffer = io.BytesIO()
            frame.to_image().save(buffer, format="JPEG", quality=85)
            return buffer.getvalue()
    raise ValueError("The key frame holds no picture")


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
    whole file is loaded. Returns the duration in seconds.
    """
    import av  # noqa: PLC0415

    first: float | None = None
    last = 0.0
    with (
        av.open(str(source)) as src,
        av.open(
            str(target), "w", format="mp4", options={"movflags": "+faststart"}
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
    return last - first
