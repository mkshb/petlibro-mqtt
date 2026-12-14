"""Pets bound to a device.

The cloud sends the whole list to the device with PET_PROFILE_SERVICE on
service/sub whenever a pet is bound or unbound in the app. Pure Python, no
Home Assistant imports.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .messages import Direction, Message

CMD_PET_PROFILE = "PET_PROFILE_SERVICE"


@dataclass(frozen=True, slots=True)
class Pet:
    """A pet as the device knows it."""

    id: int
    name: str
    # Number of re-identification feature sets the device got for this pet.
    # They come from reference photos chosen from visit images in the app.
    # The features themselves are not kept.
    embeddings: int = 0

    def as_dict(self) -> dict[str, Any]:
        """Serialize for storage."""
        return {"id": self.id, "name": self.name, "embeddings": self.embeddings}

    @classmethod
    def from_dict(cls, data: Any) -> Pet | None:
        """Build from a payload or storage entry. None if it is not usable."""
        if not isinstance(data, dict):
            return None
        pet_id = data.get("id")
        if isinstance(pet_id, bool) or not isinstance(pet_id, int):
            return None
        name = data.get("name")
        embeddings = data.get("embeddings")
        if isinstance(embeddings, list):
            count = len(embeddings)
        elif isinstance(embeddings, int) and not isinstance(embeddings, bool):
            count = embeddings
        else:
            count = 0
        return cls(
            id=pet_id,
            name=name if isinstance(name, str) and name else str(pet_id),
            embeddings=count,
        )


def pets_from_profile(message: Message) -> tuple[Pet, ...] | None:
    """The pet list of a PET_PROFILE_SERVICE from the cloud, else None."""
    if (
        message.topic.direction is not Direction.CLOUD
        or message.topic.channel != "service"
        or message.cmd != CMD_PET_PROFILE
    ):
        return None
    raw = message.payload.get("pets")
    if not isinstance(raw, list):
        return None
    pets = (Pet.from_dict(item) for item in raw)
    return tuple(pet for pet in pets if pet is not None)
