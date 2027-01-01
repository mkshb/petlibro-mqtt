"""Diagnostics without private data.

Two layers: known private keys are redacted (login, serial number, camera
UID and address, Wi-Fi name, recording folder, pets), and of the device's
own state only numbers, true/false and texts shaped like an enum, a time,
a version or a list of numbers are kept: any other text (a name, an
address, a token, a field not known yet) is redacted.
"""

from __future__ import annotations

import re
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .const import (
    CONF_CAMERA_HOST,
    CONF_DEVICE_PASSWORD,
    CONF_DEVICE_USERNAME,
    CONF_RECORDING_FOLDER,
    CONF_SERIAL,
)
from .coordinator import PetlibroConfigEntry
from .pet_entities import is_pets_entry

# discovery_keys holds the MQTT topic, which contains the serial number.
TO_REDACT = {
    CONF_DEVICE_PASSWORD,
    CONF_DEVICE_USERNAME,
    CONF_SERIAL,
    "discovery_keys",
    "mac",
    "pets",
    "title",
    "unique_id",
    "uuid",
    "camera_uid",
    CONF_CAMERA_HOST,
    CONF_RECORDING_FOLDER,
    "wifiSsid",
}

REDACTED = "**REDACTED**"
# Texts kept in the device state: ENUM_VALUES, 12:34, v5.4.1, 1,2,(3,4).
_SAFE_TEXT = re.compile(
    r"[A-Z0-9_]{1,40}|\d{1,2}:\d{2}(:\d{2})?|v?\d+(\.\d+)+|[0-9.,:()\- ]{1,200}"
)


def _safe(value: Any) -> Any:
    """The device state with free text redacted (see the module docstring)."""
    if isinstance(value, dict):
        return {
            key: REDACTED if key in TO_REDACT else _safe(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_safe(item) for item in value]
    if isinstance(value, str):
        return value if _SAFE_TEXT.fullmatch(value) else REDACTED
    return value


def _state(coordinator: Any) -> dict[str, Any]:
    """Saved state: free text redacted, pet IDs replaced by numbers."""
    state = coordinator.data.as_dict()
    visits = state.pop("visits", {}) or {}
    state["visits"] = {
        f"pet {index}": data for index, data in enumerate(visits.values(), start=1)
    }
    return _safe(state)


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: PetlibroConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    if is_pets_entry(entry):
        hub = entry.runtime_data
        return {
            "pets": len(hub.pets()),
            "devices": len(hub.coordinators),
            "sources_per_pet": [len(hub.sources(pet_id)) for pet_id in hub.pets()],
        }
    coordinator = entry.runtime_data
    return {
        "entry": async_redact_data(entry.as_dict(), TO_REDACT),
        "online": coordinator.online,
        "last_seen": coordinator.last_seen.isoformat()
        if coordinator.last_seen
        else None,
        "last_message": {
            channel: at.isoformat()
            for channel, at in sorted(coordinator.last_message.items())
        },
        "broker": _broker(hass),
        "activity": coordinator.data.activity,
        "rssi": coordinator.data.rssi,
        "pets": None
        if coordinator.data.pets is None
        else {
            "count": len(coordinator.data.pets),
            "with_reference_features": sum(
                1 for pet in coordinator.data.pets if pet.embeddings
            ),
        },
        "cloud_relay": coordinator.relay.as_diagnostics()
        if coordinator.relay
        else None,
        "recording": _recording(coordinator),
        "device_log": list(coordinator.device_log),
        "state": _state(coordinator),
    }


def _recording(coordinator: Any) -> dict[str, Any] | None:
    """The recorder's settings and state (no folder, no file names)."""
    recorder = coordinator.recorder
    if recorder is None:
        return None
    return {
        "enabled": recorder.enabled,
        "record_all": recorder.record_all,
        "keep_days": recorder.keep_days,
        "max_bytes": recorder.max_bytes,
        "armed": recorder.armed,
        "recording": recorder.recording is not None,
        "has_clips": recorder.last_clip is not None,
    }


def _broker(hass: HomeAssistant) -> dict[str, Any] | None:
    """Port of the MQTT broker Home Assistant uses (no host, no login)."""
    entries = hass.config_entries.async_entries("mqtt")
    if not entries:
        return None
    data = entries[0].data
    return {"host": REDACTED if data.get("broker") else None, "port": data.get("port")}
