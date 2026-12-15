"""Entities of the recorder: recording now, last recording, record a clip."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.exceptions import HomeAssistantError

from .const import DOMAIN
from .coordinator import PetlibroCoordinator
from .entity import PetlibroEntity
from .recorder import Recorder

RECORDING = BinarySensorEntityDescription(key="recording", translation_key="recording")
LAST_RECORDING = SensorEntityDescription(
    key="last_recording",
    translation_key="last_recording",
    device_class=SensorDeviceClass.TIMESTAMP,
)
RECORD_CLIP = ButtonEntityDescription(key="record_clip", translation_key="record_clip")


class _RecorderEntity(PetlibroEntity):
    """Follows the recorder as well as the device."""

    def __init__(
        self, coordinator: PetlibroCoordinator, description: Any, recorder: Recorder
    ) -> None:
        super().__init__(coordinator, description)
        self.recorder = recorder

    async def async_added_to_hass(self) -> None:
        """Update when a recording starts or ends."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self.recorder.async_add_listener(self.async_write_ha_state)
        )


class RecordingSensor(_RecorderEntity, BinarySensorEntity):
    """On while a clip is recorded."""

    @property
    def available(self) -> bool:
        """The recorder's own state."""
        return True

    @property
    def is_on(self) -> bool:
        """A clip is being recorded."""
        return self.recorder.recording is not None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Whether visits are recorded automatically."""
        return {"record_visits": self.recorder.enabled}


class LastRecordingSensor(_RecorderEntity, SensorEntity):
    """Start of the newest recording; its details as attributes."""

    @property
    def available(self) -> bool:
        """Known from the files, also while the device is offline."""
        return True

    @property
    def native_value(self) -> datetime | None:
        """When the newest recording started."""
        clip = self.recorder.last_clip
        return clip.start if clip else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Duration, trigger and detections of the newest recording."""
        clip = self.recorder.last_clip
        if clip is None:
            return None
        return {
            "duration": clip.meta.get("duration"),
            "trigger": clip.meta.get("trigger"),
            "detections": clip.meta.get("detections") or [],
            "weight": clip.meta.get("weight"),
            "pets": [
                pet.get("name")
                for pet in clip.meta.get("pets") or ()
                if isinstance(pet, dict)
            ],
        }


class RecordClipButton(_RecorderEntity, ButtonEntity):
    """Records a short clip now."""

    @property
    def available(self) -> bool:
        """Needs the camera."""
        return (
            super().available
            and bool(self.coordinator.camera_host)
            and self.coordinator.data.camera_uid is not None
        )

    async def async_press(self) -> None:
        """Start (or extend) a clip."""
        if not self.recorder.async_record_clip():
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="camera_unknown"
            )


def recording_binary_sensors(coordinator: PetlibroCoordinator) -> list[Any]:
    """The recorder's binary sensors (none without a camera)."""
    recorder = coordinator.recorder
    return [RecordingSensor(coordinator, RECORDING, recorder)] if recorder else []


def recording_sensors(coordinator: PetlibroCoordinator) -> list[Any]:
    """The recorder's sensors."""
    if (recorder := coordinator.recorder) is None:
        return []
    return [LastRecordingSensor(coordinator, LAST_RECORDING, recorder)]


def recording_buttons(coordinator: PetlibroCoordinator) -> list[Any]:
    """The recorder's buttons."""
    recorder = coordinator.recorder
    return [RecordClipButton(coordinator, RECORD_CLIP, recorder)] if recorder else []
