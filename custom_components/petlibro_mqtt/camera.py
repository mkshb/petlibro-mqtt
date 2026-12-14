"""Camera: live view and still pictures from the device's camera on the LAN.

The integration talks to the camera itself (kalay/, a Python port of the
`petlibro://` go2rtc source): no PETLIBRO account, no vendor library, no
extra program.

- Live view: kalay/stream.py serves the camera as MPEG-TS on 127.0.0.1;
  `stream_source` points Home Assistant (stream integration or its go2rtc)
  there. The camera session runs only while someone watches.
- Still picture: the latest key frame of a running live view, otherwise one
  short session that ends after the first complete key frame.

Needs the device's IP address (option `camera_host`) and the camera UID the
device reports when it starts.
"""

from __future__ import annotations

import asyncio
import io
import logging
import time

from homeassistant.components.camera import Camera, CameraEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CONF_CAMERA_HOST
from .coordinator import PetlibroConfigEntry, PetlibroCoordinator
from .entity import PetlibroEntity
from .kalay.client import KalayClient, KalayError
from .kalay.stream import CameraStream

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 0

CAMERA = EntityDescription(key="camera", translation_key="camera")

# A picture is reused for this long: dashboards ask every 10 seconds, and
# each new picture is a session with the camera.
IMAGE_MAX_AGE = 30.0
# A key frame of a running live view this young serves as the picture.
LIVE_KEYFRAME_MAX_AGE = 5.0
SESSION_TIMEOUT = 20.0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PetlibroConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the camera for models that have one."""
    coordinator = entry.runtime_data
    if coordinator.model.has_camera:
        async_add_entities([PetlibroCamera(coordinator, CAMERA)])


class PetlibroCamera(PetlibroEntity, Camera):
    """Live view and still pictures from the device's camera."""

    _attr_supported_features = CameraEntityFeature.STREAM

    def __init__(
        self, coordinator: PetlibroCoordinator, description: EntityDescription
    ) -> None:
        """Set up the camera."""
        PetlibroEntity.__init__(self, coordinator, description)
        Camera.__init__(self)
        self._image: bytes | None = None
        self._image_at = 0.0
        self._lock = asyncio.Lock()
        self._stream = CameraStream(
            coordinator.display_name,
            lambda: self._host,
            lambda: self.coordinator.data.camera_uid,
        )

    async def async_will_remove_from_hass(self) -> None:
        """Stop the live view."""
        await self._stream.async_stop()
        await super().async_will_remove_from_hass()

    async def stream_source(self) -> str | None:
        """Local MPEG-TS URL of the live view."""
        if not self.available:
            return None
        return await self._stream.async_url()

    @property
    def _host(self) -> str | None:
        return self.coordinator.config_entry.options.get(CONF_CAMERA_HOST)

    @property
    def available(self) -> bool:
        """Available with an address, a known camera UID and the device online."""
        return (
            super().available
            and bool(self._host)
            and self.coordinator.data.camera_uid is not None
        )

    async def async_camera_image(
        self, width: int | None = None, height: int | None = None
    ) -> bytes | None:
        """Return a JPEG picture, at most IMAGE_MAX_AGE seconds old."""
        async with self._lock:
            now = time.monotonic()
            live = self._stream.last_keyframe
            if (
                live is not None
                and self._stream.active
                and now - self._stream.last_keyframe_at < LIVE_KEYFRAME_MAX_AGE
                and now - self._image_at >= LIVE_KEYFRAME_MAX_AGE
            ):
                try:
                    self._image = await self.hass.async_add_executor_job(
                        keyframe_to_jpeg, live
                    )
                    self._image_at = now
                except ValueError:
                    pass
            if self._image and now - self._image_at < IMAGE_MAX_AGE:
                return self._image
            host = self._host
            uid = self.coordinator.data.camera_uid
            if not host or uid is None:
                return None
            try:
                keyframe = await KalayClient(host, uid).async_fetch_keyframe(
                    SESSION_TIMEOUT
                )
                image = await self.hass.async_add_executor_job(
                    keyframe_to_jpeg, keyframe
                )
            except (KalayError, OSError, ValueError) as err:
                _LOGGER.debug(
                    "No picture from %s: %s", self.coordinator.display_name, err
                )
                return self._image
            self._image = image
            self._image_at = time.monotonic()
            return image


def keyframe_to_jpeg(data: bytes) -> bytes:
    """Decode an H.264 key frame (Annex-B) to JPEG.

    PyAV and Pillow come with Home Assistant (stream integration).
    """
    import av  # noqa: PLC0415

    with av.open(io.BytesIO(data), format="h264") as container:
        for frame in container.decode(video=0):
            buffer = io.BytesIO()
            frame.to_image().save(buffer, format="JPEG", quality=85)
            return buffer.getvalue()
    raise ValueError("The key frame holds no picture")
