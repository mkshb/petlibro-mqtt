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

from homeassistant.auth.models import User
from homeassistant.auth.permissions.const import POLICY_READ
from homeassistant.components import websocket_api
from homeassistant.components.http import KEY_HASS_USER, HomeAssistantView
from homeassistant.components.http.auth import async_sign_path
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.http import KEY_HASS

from .const import DOMAIN
from .recorder import MIN_ON_SCALE
from .recordings import DAY_RE, MIME_TYPES, Clip, split_name, without_visit

URL_BASE = f"/api/{DOMAIN}/recordings"
SIGN_FOR = timedelta(hours=12)
PICTURES = ("jpg", "before.jpg", "after.jpg", "pet.jpg")
_REGISTERED = f"{DOMAIN}_recordings_api"


@callback
def async_setup_recordings_api(hass: HomeAssistant) -> None:
    """Register the WebSocket commands and the file view once."""
    if hass.data.get(_REGISTERED):
        return
    hass.data[_REGISTERED] = True
    websocket_api.async_register_command(hass, ws_list)
    websocket_api.async_register_command(hass, ws_delete)
    websocket_api.async_register_command(hass, ws_assign)
    websocket_api.async_register_command(hass, ws_without_visit)
    websocket_api.async_register_command(hass, ws_delete_without_visit)
    if hass.http is not None:
        hass.http.register_view(RecordingFileView())


def may_read(hass: HomeAssistant, user: User | None, coordinator: Any) -> bool:
    """True if `user` may see the device's recordings.

    Camera footage follows the device's camera entity: a user without read
    access to it (Home Assistant's entity permissions) sees no clips of the
    device. Administrators see all.
    """
    if user is None:
        return False
    if user.is_admin:
        return True
    entities = [
        entry
        for entry in er.async_entries_for_device(
            er.async_get(hass), coordinator.device_id
        )
        if entry.platform == DOMAIN
    ]
    cameras = [e.entity_id for e in entities if e.domain == "camera"]
    return any(
        user.permissions.check_entity(entity_id, POLICY_READ)
        for entity_id in cameras or [e.entity_id for e in entities]
    )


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
    pictures: set[str],
) -> dict[str, Any]:
    """A clip as the card gets it, with signed URLs."""

    def sign(path: str) -> str:
        return async_sign_path(hass, path, SIGN_FOR, refresh_token_id=refresh_token_id)

    def picture(ext: str) -> str | None:
        return sign(file_url(entry_id, clip, ext)) if ext in pictures else None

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
        "assigned": bool(meta.get("assigned")),
        "camera_pets": meta.get("camera_pets") or [],
        "weight": meta.get("weight"),
        "waste": meta.get("waste"),
        "size": clip.size,
        "video": sign(file_url(entry_id, clip, "mp4")),
        "thumbnail": picture("jpg"),
        "before": picture("before.jpg"),
        "after": picture("after.jpg"),
        "portrait": picture("pet.jpg"),
    }


def _list(
    coordinator: Any, day: str | None, pet_id: int | None, limit: int
) -> list[tuple[Clip, set[str]]]:
    """Clips (of one day, of one pet) with the pictures they have (executor).

    Without a day the days are read newest first, and reading stops once
    `limit` clips are found: the pet card wants its pet's last ones, and
    each clip's JSON is a file read (slow on a NAS).
    """
    store = coordinator.recorder.store
    clips: list[tuple[Clip, set[str]]] = []
    days = [day] if day is not None else sorted(store.days(), reverse=True)
    for clip in (c for d in days for c in store.clips(d)):
        if len(clips) >= limit:
            break
        if pet_id is not None and not any(
            isinstance(pet, dict) and pet.get("id") == pet_id
            for pet in clip.meta.get("pets") or ()
        ):
            continue
        clips.append((clip, _pictures(store, clip)))
    return clips


def _pictures(store: Any, clip: Clip) -> set[str]:
    """The pictures a clip has (executor)."""
    return {
        ext
        for ext in PICTURES
        if (path := store.path(clip.day, clip.stem, ext)) and path.exists()
    }


def _list_without_visit(coordinator: Any) -> tuple[list[tuple[Clip, set[str]]], int]:
    """Clips that show no visit, with their pictures, and their bytes
    (executor)."""
    store = coordinator.recorder.store
    clips = [c for c in store.clips() if without_visit(c.meta, MIN_ON_SCALE)]
    size = sum(store.clip_size(clip.day, clip.stem) for clip in clips)
    return [(clip, _pictures(store, clip)) for clip in clips], size


def _days(coordinator: Any) -> tuple[dict[str, int], int]:
    """Clips per day and the bytes used (executor)."""
    store = coordinator.recorder.store
    return store.days(), store.usage()


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/recordings",
        vol.Optional("device_id"): str,
        # A day (YYYY-MM-DD), or "latest": the newest day with recordings.
        # Without it: all days.
        vol.Optional("day"): vol.Any("latest", vol.Match(DAY_RE)),
        # Only recordings of this pet (the device's verdict or the user's).
        vol.Optional("pet_id"): int,
        vol.Optional("limit", default=500): vol.All(int, vol.Range(min=1, max=5000)),
    }
)
@websocket_api.async_response
async def ws_list(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict
) -> None:
    """Recordings of all devices (or one), newest first, and the days."""
    shown = {
        entry_id: coordinator
        for entry_id, coordinator in recorders(hass).items()
        if (not msg.get("device_id") or coordinator.device_id == msg["device_id"])
        and may_read(hass, connection.user, coordinator)
    }
    devices: list[dict[str, Any]] = []
    days: dict[str, int] = {}
    for coordinator in shown.values():
        per_day, usage = await hass.async_add_executor_job(_days, coordinator)
        for day, count in per_day.items():
            days[day] = days.get(day, 0) + count
        recorder = coordinator.recorder
        devices.append(
            {
                "device_id": coordinator.device_id,
                "device": coordinator.display_name,
                "enabled": recorder.enabled,
                "recording": recorder.recording is not None,
                "keep_days": recorder.keep_days,
                "usage": usage,
                "count": sum(per_day.values()),
                "pets": [
                    {"id": pet.id, "name": pet.name}
                    for pet in coordinator.data.pets or ()
                ],
            }
        )
    day: str | None = msg.get("day")
    if day == "latest":
        day = max(days, default=None)
    items: list[dict[str, Any]] = []
    if day is not None or "day" not in msg:
        for entry_id, coordinator in shown.items():
            clips = await hass.async_add_executor_job(
                _list, coordinator, day, msg.get("pet_id"), msg["limit"]
            )
            items.extend(
                clip_json(
                    hass,
                    entry_id,
                    coordinator,
                    clip,
                    connection.refresh_token_id,
                    pictures,
                )
                for clip, pictures in clips
            )
    items.sort(key=lambda item: item["start"] or "", reverse=True)
    connection.send_result(
        msg["id"],
        {
            "recordings": items[: msg["limit"]],
            "devices": devices,
            "day": day,
            "days": [{"day": d, "count": days[d]} for d in sorted(days, reverse=True)],
        },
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


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/recordings/assign",
        vol.Required("recording"): str,
        # The pet's ID; None: no pet.
        vol.Required("pet_id"): vol.Any(None, int),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_assign(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict
) -> None:
    """Say which pet a recording shows (admins only)."""
    parts = msg["recording"].split("/")
    coordinator = recorders(hass).get(parts[0]) if len(parts) == 3 else None
    if coordinator is None:
        connection.send_error(msg["id"], "not_found", "No such recording")
        return
    pet_id = msg["pet_id"]
    if pet_id is not None and all(
        pet.id != pet_id for pet in coordinator.data.pets or ()
    ):
        connection.send_error(msg["id"], "unknown_pet", "The device has no such pet")
        return
    try:
        found = await coordinator.recorder.async_assign(parts[1], parts[2], pet_id)
    except OSError as err:
        connection.send_error(msg["id"], "write_failed", str(err))
        return
    if not found:
        connection.send_error(msg["id"], "not_found", "No such recording")
        return
    connection.send_result(msg["id"])


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/recordings/without_visit",
        vol.Optional("device_id"): str,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_without_visit(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict
) -> None:
    """Recordings that show no visit, to look at before deleting them."""
    items: list[dict[str, Any]] = []
    total = 0
    for entry_id, coordinator in recorders(hass).items():
        if msg.get("device_id") and coordinator.device_id != msg["device_id"]:
            continue
        clips, size = await hass.async_add_executor_job(
            _list_without_visit, coordinator
        )
        total += size
        items.extend(
            clip_json(
                hass, entry_id, coordinator, clip, connection.refresh_token_id, pictures
            )
            for clip, pictures in clips
        )
    items.sort(key=lambda item: item["start"] or "", reverse=True)
    connection.send_result(msg["id"], {"recordings": items, "size": total})


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/recordings/delete_without_visit",
        # The recordings shown before; others are never deleted.
        vol.Required("recordings"): [str],
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_delete_without_visit(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict
) -> None:
    """Delete these recordings, except those that show a visit by now."""
    per_entry: dict[str, list[tuple[str, str]]] = {}
    for recording in msg["recordings"]:
        parts = recording.split("/")
        if len(parts) == 3:
            per_entry.setdefault(parts[0], []).append((parts[1], parts[2]))
    found = recorders(hass)
    deleted = size = 0
    try:
        for entry_id, keys in per_entry.items():
            if (coordinator := found.get(entry_id)) is None:
                continue
            count, freed = await coordinator.recorder.async_delete_without_visit(keys)
            deleted += count
            size += freed
    except OSError as err:
        connection.send_error(msg["id"], "delete_failed", str(err))
        return
    connection.send_result(msg["id"], {"deleted": deleted, "size": size})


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
        parts = split_name(name)
        coordinator = recorders(hass).get(entry_id)
        if coordinator is None or parts is None:
            return web.Response(status=HTTPStatus.NOT_FOUND)
        if not may_read(hass, request.get(KEY_HASS_USER), coordinator):
            return web.Response(status=HTTPStatus.FORBIDDEN)
        stem, ext = parts
        path: Path | None = await hass.async_add_executor_job(
            coordinator.recorder.store.readable, day, stem, ext
        )
        if path is None:
            return web.Response(status=HTTPStatus.NOT_FOUND)
        return web.FileResponse(
            path,
            headers={
                "Content-Type": MIME_TYPES[ext],
                "Cache-Control": "private, max-age=86400",
            },
        )
