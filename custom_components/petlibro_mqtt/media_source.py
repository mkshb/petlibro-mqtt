"""Recorded visits in Home Assistant's media browser.

PETLIBRO → device → day → visit. Identifiers: `<entry_id>[/<day>[/<stem>]]`.
"""

from __future__ import annotations

from homeassistant.components.media_player import MediaClass, MediaType
from homeassistant.components.media_source import (
    BrowseMediaSource,
    MediaSource,
    MediaSourceItem,
    PlayMedia,
    Unresolvable,
)
from homeassistant.core import HomeAssistant

from .const import DOMAIN
from .recordings import DAY_RE, Clip
from .recordings_api import file_url, recorders


async def async_get_media_source(hass: HomeAssistant) -> PetlibroMediaSource:
    """The PETLIBRO media source."""
    return PetlibroMediaSource(hass)


def _title(clip: Clip) -> str:
    start = clip.start
    time = start.strftime("%H:%M:%S") if start else clip.stem
    duration = clip.meta.get("duration")
    if isinstance(duration, int | float):
        minutes, seconds = divmod(round(duration), 60)
        time += f" ({minutes}:{seconds:02d})"
    pets = ", ".join(
        pet["name"] for pet in clip.meta.get("pets") or () if isinstance(pet, dict)
    )
    return f"{time} {pets}".strip()


class PetlibroMediaSource(MediaSource):
    """Visits recorded by the integration."""

    name = "PETLIBRO"

    def __init__(self, hass: HomeAssistant) -> None:
        """Set up the source."""
        super().__init__(DOMAIN)
        self.hass = hass

    def _parts(self, item: MediaSourceItem) -> tuple[str, ...]:
        return tuple(part for part in (item.identifier or "").split("/") if part)

    async def async_resolve_media(self, item: MediaSourceItem) -> PlayMedia:
        """The MP4 of a visit."""
        parts = self._parts(item)
        coordinator = recorders(self.hass).get(parts[0]) if len(parts) == 3 else None
        if coordinator is None:
            raise Unresolvable("Unknown recording")
        path = coordinator.recorder.store.path(parts[1], parts[2], "mp4")
        if path is None or not await self.hass.async_add_executor_job(path.is_file):
            raise Unresolvable("Unknown recording")
        clip = Clip(parts[1], parts[2], {}, 0)
        return PlayMedia(file_url(parts[0], clip, "mp4"), "video/mp4", path=path)

    async def async_browse_media(self, item: MediaSourceItem) -> BrowseMediaSource:
        """Devices, their days, the visits of a day."""
        parts = self._parts(item)
        found = recorders(self.hass)
        if not parts:
            return self._folder(
                None,
                self.name or DOMAIN,
                [
                    self._folder(entry_id, coordinator.display_name, None)
                    for entry_id, coordinator in found.items()
                ],
            )
        coordinator = found.get(parts[0])
        if coordinator is None or len(parts) > 2:
            raise Unresolvable("Unknown folder")
        clips: list[Clip] = await self.hass.async_add_executor_job(
            coordinator.recorder.store.clips
        )
        if len(parts) == 1:
            days = sorted({clip.day for clip in clips}, reverse=True)
            return self._folder(
                parts[0],
                coordinator.display_name,
                [self._folder(f"{parts[0]}/{day}", day, None) for day in days],
            )
        day = parts[1]
        if not DAY_RE.match(day):
            raise Unresolvable("Unknown folder")
        children = [
            BrowseMediaSource(
                domain=DOMAIN,
                identifier=f"{parts[0]}/{clip.key}",
                media_class=MediaClass.VIDEO,
                media_content_type="video/mp4",
                title=_title(clip),
                can_play=True,
                can_expand=False,
                thumbnail=file_url(parts[0], clip, "jpg"),
            )
            for clip in clips
            if clip.day == day
        ]
        return self._folder(
            f"{parts[0]}/{day}",
            f"{coordinator.display_name} {day}",
            children,
            MediaClass.VIDEO,
        )

    @staticmethod
    def _folder(
        identifier: str | None,
        title: str,
        children: list[BrowseMediaSource] | None,
        children_class: MediaClass = MediaClass.DIRECTORY,
    ) -> BrowseMediaSource:
        return BrowseMediaSource(
            domain=DOMAIN,
            identifier=identifier,
            media_class=MediaClass.DIRECTORY,
            media_content_type=MediaType.VIDEO,
            title=title,
            can_play=False,
            can_expand=True,
            children=children,
            children_media_class=children_class,
        )
