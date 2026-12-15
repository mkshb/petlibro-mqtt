"""Recordings for the frontend: a WebSocket list and the files over HTTP.

The files are served only to signed-in users (signed URLs for the card's
<video> and <img>). Paths are built from checked parts, never taken from the
request as they are.
"""

from __future__ import annotations

from datetime import timedelta
from http import HTTPStatus
from pathlib import Path
from typing import Any

from aiohttp import web
import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.components.http import HomeAssistantView
from homeassistant.components.http.auth import async_sign_path
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.http import KEY_HASS

from .const import DOMAIN
from .recordings import MIME_TYPES, Clip

URL_BASE = f"/api/{DOMAIN}/recordings"
SIGN_FOR = timedelta(hours=12)
_REGISTERED = f"{DOMAIN}_recordings_api"


@callback
def async_setup_recordings_api(hass: HomeAssistant) -> None:
    """Register the WebSocket commands and the file view once."""
    if hass.data.get(_REGISTERED):
        return
    hass.data[_REGISTERED] = True
    websocket_api.async_register_command(hass, ws_list)
    websocket_api.async_register_command(hass, ws_delete)
    if hass.http is not None:
        hass.http.register_view(RecordingFileView())


def recorders(hass: HomeAssistant) -> dict[str, Any]:
    """Loaded device entries with a recorder, by entry ID."""
    result: dict[str, Any] = {}
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is not ConfigEntryState.LOADED:
            continue
        coordinator = getattr(entry, "runtime_data", None)
        if getattr(coordinator, "recorder", None) is not None:
            result[entry.entry_id] = coordinator
    return result


def file_url(entry_id: str, clip: Clip, ext: str) -> str:
    """Unsigned path of a clip's file."""
    return f"{URL_BASE}/{entry_id}/{clip.day}/{clip.stem}.{ext}"


def clip_json(
    hass: HomeAssistant,
    entry_id: str,
    coordinator: Any,
    clip: Clip,
    refresh_token_id: str | None,
    has_thumbnail: bool,
) -> dict[str, Any]:
    """A clip as the card gets it, with signed URLs."""

    def sign(path: str) -> str:
        return async_sign_path(hass, path, SIGN_FOR, refresh_token_id=refresh_token_id)

    meta = clip.meta
    return {
        "id": f"{entry_id}/{clip.key}",
        "device_id": coordinator.device_id,
        "device": coordinator.display_name,
        "day": clip.day,
        "start": meta.get("start"),
        "duration": meta.get("duration"),
        "trigger": meta.get("trigger"),
        "lead_in": meta.get("lead_in"),
        "detections": meta.get("detections") or [],
        "pets": meta.get("pets") or [],
        "weight": meta.get("weight"),
        "size": clip.size,
        "video": sign(file_url(entry_id, clip, "mp4")),
        "thumbnail": sign(file_url(entry_id, clip, "jpg")) if has_thumbnail else None,
    }


def _list(coordinator: Any) -> tuple[list[tuple[Clip, bool]], int]:
    """Clips with a flag for their thumbnail, and the bytes used (executor)."""
    store = coordinator.recorder.store
    clips = [
        (clip, bool((path := store.path(clip.day, clip.stem, "jpg")) and path.exists()))
        for clip in store.clips()
    ]
    return clips, store.usage()


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/recordings",
        vol.Optional("device_id"): str,
        vol.Optional("limit", default=500): vol.All(int, vol.Range(min=1, max=5000)),
    }
)
@websocket_api.async_response
async def ws_list(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict
) -> None:
    """Recordings of all devices (or one), newest first."""
    items: list[dict[str, Any]] = []
    devices: list[dict[str, Any]] = []
    for entry_id, coordinator in recorders(hass).items():
        if msg.get("device_id") and coordinator.device_id != msg["device_id"]:
            continue
        recorder = coordinator.recorder
        clips, usage = await hass.async_add_executor_job(_list, coordinator)
        devices.append(
            {
                "device_id": coordinator.device_id,
                "device": coordinator.display_name,
                "enabled": recorder.enabled,
                "recording": recorder.recording is not None,
                "keep_days": recorder.keep_days,
                "usage": usage,
                "count": len(clips),
            }
        )
        items.extend(
            clip_json(
                hass,
                entry_id,
                coordinator,
                clip,
                connection.refresh_token_id,
                thumb,
            )
            for clip, thumb in clips
        )
    items.sort(key=lambda item: item["start"] or "", reverse=True)
    connection.send_result(
        msg["id"], {"recordings": items[: msg["limit"]], "devices": devices}
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/recordings/delete",
        vol.Required("recording"): str,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_delete(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict
) -> None:
    """Delete one recording (admins only)."""
    parts = msg["recording"].split("/")
    coordinator = recorders(hass).get(parts[0]) if len(parts) == 3 else None
    store = coordinator.recorder.store if coordinator else None
    if store is None or store.path(parts[1], parts[2], "mp4") is None:
        connection.send_error(msg["id"], "not_found", "No such recording")
        return
    if not await hass.async_add_executor_job(store.delete, parts[1], parts[2]):
        connection.send_error(msg["id"], "not_found", "No such recording")
        return
    await coordinator.recorder.async_refresh_last_clip()
    connection.send_result(msg["id"])


class RecordingFileView(HomeAssistantView):
    """A recording's video or thumbnail."""

    url = URL_BASE + "/{entry_id}/{day}/{name}"
    name = f"api:{DOMAIN}:recording"
    requires_auth = True

    async def get(
        self, request: web.Request, entry_id: str, day: str, name: str
    ) -> web.StreamResponse:
        """Serve the file (with range requests, so videos can be seeked)."""
        hass = request.app[KEY_HASS]
        stem, _, ext = name.rpartition(".")
        coordinator = recorders(hass).get(entry_id)
        if coordinator is None or ext not in MIME_TYPES:
            return web.Response(status=HTTPStatus.NOT_FOUND)
        path: Path | None = coordinator.recorder.store.path(day, stem, ext)
        if path is None or not await hass.async_add_executor_job(path.is_file):
            return web.Response(status=HTTPStatus.NOT_FOUND)
        return web.FileResponse(
            path,
            headers={
                "Content-Type": MIME_TYPES[ext],
                "Cache-Control": "private, max-age=86400",
            },
        )
