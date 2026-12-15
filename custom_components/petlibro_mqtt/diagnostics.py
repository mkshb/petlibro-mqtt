"""Diagnostics, with serial number and network name removed."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .const import (
    CONF_CAMERA_HOST,
    CONF_DEVICE_PASSWORD,
    CONF_DEVICE_USERNAME,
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
    "wifiSsid",
}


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
        "state": async_redact_data(coordinator.data.as_dict(), TO_REDACT),
    }


def _recording(coordinator: Any) -> dict[str, Any] | None:
    """The recorder's settings and state (no folder, no file names)."""
    recorder = coordinator.recorder
    if recorder is None:
        return None
    return {
        "enabled": recorder.enabled,
        "keep_days": recorder.keep_days,
        "max_bytes": recorder.max_bytes,
        "armed": recorder.armed,
        "recording": recorder.recording is not None,
        "has_clips": recorder.last_clip is not None,
    }


def _broker(hass: HomeAssistant) -> dict[str, Any] | None:
    """Host and port of the MQTT broker Home Assistant uses (no login)."""
    entries = hass.config_entries.async_entries("mqtt")
    if not entries:
        return None
    data = entries[0].data
    return {"host": data.get("broker"), "port": data.get("port")}
